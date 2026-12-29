"""An isolated, read-only browser pairing and status page for Ponder."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from flask import Blueprint, abort, make_response, redirect, render_template_string, request


ROUTE = '/dot-monitor'
COOKIE = '__Secure-ponder-dot'
ORIGIN = 'https://dashboard.ponderinvestai.com'
PAIR_SECONDS = 600
SESSION_SECONDS = 180 * 86400
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
STATE = Path('/home/ubuntu/.ponder-dot-monitor/pairing.sqlite3')
LIVE_HEALTH = Path('/home/ubuntu/ponder-live/data/health.json')
WATCHDOG = Path('/srv/ponder-operations/status.json')
LIVE_CONTROL = LIVE_HEALTH.with_name('control.json')
NOTIFICATIONS = LIVE_HEALTH.with_name('notifications.jsonl')
TEAM_NOTIFICATIONS = Path('/srv/ponder-research-notify/latest.json')

FORM = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Pair Ponder Monitor</title>
<main><h1>Pair Ponder Monitor</h1>
<p>Use the one-time code in this form. The code expires after ten minutes.</p>
{% if failed %}<p role="alert">The pairing code is invalid, expired, or already used.</p>{% endif %}
<form method="post" action="/dot-monitor/pair">
<label for="code">Pairing code</label>
<input id="code" name="code" type="password" autocomplete="off" required maxlength="43">
<button type="submit">Pair this browser</button></form></main></html>"""

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Ponder Monitor</title>
<main><h1>Ponder Monitor</h1><p>Read-only status</p><dl>
{% for label, value in rows %}<dt>{{ label }}</dt><dd>{{ value }}</dd>{% endfor %}
</dl></main></html>"""


def digest(token):
    return hashlib.sha256(token.encode('ascii')).hexdigest()


def database(path, mode):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=' + mode, uri=True, timeout=2)


def administer(path, action, now):
    if action not in ('issue', 'revoke'):
        raise ValueError('Unknown pairing action')
    os.umask(0o077)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError('Pairing state may not be symlinked')
    code = secrets.token_urlsafe(32) if action == 'issue' else None
    with closing(database(path, 'rwc')) as connection, connection:
        connection.execute('CREATE TABLE IF NOT EXISTS pair (id INTEGER PRIMARY KEY, hash TEXT, expires REAL)')
        connection.execute('CREATE TABLE IF NOT EXISTS browser (id INTEGER PRIMARY KEY, hash TEXT, expires REAL)')
        connection.execute('BEGIN IMMEDIATE')
        connection.execute('DELETE FROM pair')
        if code:
            connection.execute('INSERT INTO pair VALUES (1, ?, ?)', (digest(code), now + PAIR_SECONDS))
        else:
            connection.execute('DELETE FROM browser')
    return code


def authorize(path, token, now):
    if not TOKEN.fullmatch(token):
        return False
    with closing(database(path, 'ro')) as connection:
        row = connection.execute('SELECT hash, expires FROM browser WHERE id=1').fetchone()
        return bool(row and now < row[1] and secrets.compare_digest(row[0], digest(token)))


def pair(path, code, now):
    if not TOKEN.fullmatch(code):
        return None
    token = secrets.token_urlsafe(32)
    with closing(database(path, 'rw')) as connection, connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('SELECT hash, expires FROM pair WHERE id=1').fetchone()
        if not row or now >= row[1] or not secrets.compare_digest(row[0], digest(code)):
            return None
        connection.execute('DELETE FROM pair WHERE id=1')
        connection.execute('INSERT OR REPLACE INTO browser VALUES (1, ?, ?)',
                           (digest(token), now + SESSION_SECONDS))
    return token


def read_report(path, now, maximum_age):
    try:
        with path.open('rb') as handle:
            raw = handle.read(65537)
        report = json.loads(raw) if len(raw) <= 65536 else {}
        stamp = report.get('at', report.get('observed_at'))
        return report if type(stamp) in (int, float) and 0 <= now - stamp <= maximum_age else {}
    except (OSError, ValueError, AttributeError):
        return {}


def status_rows(now):
    engine = read_report(LIVE_HEALTH, now, 90)
    watchdog = read_report(WATCHDOG, now, 150)
    state, level = engine.get('state'), engine.get('level')
    checks = watchdog.get('checks')
    feed = checks.get('feed') if isinstance(checks, dict) else None
    feed_label = {'fresh': 'Fresh', 'stale': 'Stale', 'stale_market_closed': 'Market closed'}.get(
        feed if isinstance(feed, str) else None, 'Unavailable')
    return (
        ('Live engine', state if state in ('RUNNING', 'PAUSED', 'REVIEW', 'REVIEW_REQUIRED') else 'Unavailable'),
        ('Live engine health', level if level in ('GREEN', 'YELLOW', 'RED') else 'Unavailable'),
        ('Pause reason', pause_reason(state)),
        ('Paper operations watchdog', 'Fresh report' if watchdog else 'Unavailable or stale'),
        ('Paper market feed', feed_label),
        ('Last live alert delivery attempt', delivery_status()),
        *team_rows(now),
        ('Checked at (UTC)', time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(now))),
    )


def team_rows(now):
    notice = read_report(TEAM_NOTIFICATIONS, now, 300)
    if not notice:
        return (('Research team updates', 'Delivery monitor unavailable or stale'),)
    channels=notice.get('channels',{})
    delivery=' · '.join(f"{channel}: {'server accepted' if isinstance(channels.get(channel),dict) and channels[channel].get('status')=='server_accepted' else 'unconfirmed'}" for channel in ('ntfy','discord'))
    rows=[('Research team updates', str(notice.get('summary', 'No update yet'))[:1800]),
          ('Team message delivery', delivery + '; device receipt unconfirmed')]
    market=notice.get('market_notifications',{})
    if isinstance(market,dict) and 0<=now-market.get('at',0)<=300:
        receipts=market.get('channels',{})
        accepted=', '.join(channel for channel in ('ntfy','discord')
                           if isinstance(receipts.get(channel),dict) and receipts[channel].get('status')=='server_accepted')
        rows.extend([('Live fills and market alerts',str(market.get('summary','No update yet'))[:1800]),
                     ('Market alert delivery',(accepted+' server accepted' if accepted else 'Unconfirmed')+'; device receipt unconfirmed')])
    return tuple(rows)


def pause_reason(state):
    if state == 'RUNNING':
        return 'Running'
    if state not in ('PAUSED', 'REVIEW', 'REVIEW_REQUIRED'):
        return 'Unavailable'
    try:
        with LIVE_CONTROL.open('rb') as handle:
            control = json.loads(handle.read(65537))
        if control.get('state') != state:
            return 'Unavailable'
        reason = str(control.get('reason', '')).lower()
        if 'broker read' in reason:
            return 'Broker reads failed'
        if any(marker in reason for marker in ('loss limit', 'drawdown')):
            return 'Risk limit reached'
        if 'health' in reason:
            return 'Health check failed'
        return 'See signed-in dashboard'
    except (OSError, ValueError, AttributeError):
        return 'Unavailable'


def delivery_status():
    try:
        with NOTIFICATIONS.open('rb') as handle:
            handle.seek(max(0, os.fstat(handle.fileno()).st_size - 8192))
            lines = handle.read(8192).splitlines()
        row = json.loads(lines[-1])
        when = datetime.fromisoformat(row['t']).replace(tzinfo=timezone.utc)
        results = row['result']
        summaries = []
        for channel in ('ntfy', 'discord'):
            value = results.get(channel)
            label = 'server accepted' if value == 'ok' else 'unconfirmed'
            summaries.append(f'{channel}: {label}')
        return f"{when:%Y-%m-%d %H:%M:%S} UTC · " + ' · '.join(summaries)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return 'Unavailable'


def register(app, state=STATE, clock=time.time, status=status_rows):
    blueprint = Blueprint('ponder_dot', __name__)

    @blueprint.after_request
    def protect(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Robots-Tag'] = 'noindex, nofollow'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = "default-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        return response

    @blueprint.get(ROUTE)
    def home():
        try:
            now = clock()
            if authorize(state, request.cookies.get(COOKIE, ''), now):
                return render_template_string(PAGE, rows=status(now))
        except sqlite3.Error:
            pass
        return render_template_string(FORM, failed=False), 401

    @blueprint.post(ROUTE + '/pair')
    def enroll():
        if request.headers.get('Origin') != ORIGIN:
            abort(403)
        if request.content_length is None or not 0 < request.content_length <= 256:
            abort(400)
        if request.mimetype != 'application/x-www-form-urlencoded':
            abort(415)
        try:
            token = pair(state, request.form.get('code', ''), clock())
        except sqlite3.Error:
            return 'Pairing is unavailable', 503
        if not token:
            return render_template_string(FORM, failed=True), 401
        response = make_response(redirect(ROUTE, 303))
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, secure=True, httponly=True,
                            samesite='Strict', path=ROUTE)
        return response

    app.register_blueprint(blueprint)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Issue or revoke Ponder Monitor browser pairing')
    parser.add_argument('action', choices=('issue', 'revoke'))
    args = parser.parse_args()
    result = administer(STATE, args.action, time.time())
    print(result if result else 'Ponder Monitor pairing revoked.')
