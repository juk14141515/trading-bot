"""Staged login/session protections. No trading, remote-command or MFA bypass hooks."""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import stat
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlsplit

from flask import abort, jsonify, redirect, render_template, request, session
from werkzeug.security import check_password_hash


def load_signing_key(path):
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Invalid dashboard signing-key file')
        if os.name == 'posix' and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError('Unsafe dashboard signing-key permissions')
        value = os.read(descriptor, 129).decode().strip()
        if not re.fullmatch('[0-9a-f]{64}', value):
            raise ValueError('Invalid dashboard signing key')
        return value
    finally:
        os.close(descriptor)


def safe_next(value):
    if not isinstance(value, str) or len(value) > 1024:
        return '/'
    decoded = value
    for _ in range(3):
        decoded = unquote(decoded)
    if (not decoded.startswith('/') or decoded.startswith('//') or '\\' in decoded
            or any(ord(character) < 32 or ord(character) == 127 for character in decoded)):
        return '/'
    parsed = urlsplit(decoded)
    return value if not parsed.scheme and not parsed.netloc else '/'


class Attempts:
    def __init__(self, path, key, now=time.time, limit=10, window=600):
        self.path, self.key, self.now = Path(path), key, now
        self.limit, self.window = limit, window
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise ValueError('Unexpected authentication-store symlink')
        with closing(self.connect()) as connection, connection:
            connection.execute('CREATE TABLE IF NOT EXISTS attempts (scope TEXT, at REAL)')
            connection.execute('CREATE INDEX IF NOT EXISTS by_scope ON attempts(scope,at)')
        self.path.chmod(0o600)

    def connect(self):
        return sqlite3.connect(self.path, timeout=3)

    def consume(self, peer):
        scope = hmac.new(self.key, str(peer).encode(), hashlib.sha256).hexdigest()
        now = self.now()
        with closing(self.connect()) as connection, connection:
            connection.execute('BEGIN IMMEDIATE')
            connection.execute('DELETE FROM attempts WHERE at<?', (now-self.window,))
            count = connection.execute('SELECT count(*) FROM attempts WHERE scope=?', (scope,)).fetchone()[0]
            total = connection.execute('SELECT count(*) FROM attempts').fetchone()[0]
            if count >= self.limit or total >= 10000:
                return False
            connection.execute('INSERT INTO attempts VALUES (?,?)', (scope, now))
        return True


def install(app, username, password, directory, password_hash=None, now=time.time):
    if 'ponder_security_guard' in app.extensions:
        raise ValueError('Security guard already installed')
    if not app.secret_key or not username or (not password and not password_hash):
        raise ValueError('Existing signing key and login credentials required')
    key = app.secret_key if isinstance(app.secret_key, bytes) else app.secret_key.encode()
    attempts = Attempts(Path(directory) / 'login_attempts.sqlite', key, now=now)
    app.extensions['ponder_security_guard'] = {'attempts': attempts}
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE='Lax')

    def token():
        if not session.get('login_csrf'):
            session['login_csrf'] = secrets.token_urlsafe(32)
        return session['login_csrf']

    def protected_login():
        error = ''
        if request.method == 'POST':
            if request.content_length is None or request.content_length > 8192:
                abort(413)
            supplied = request.form.get('login_csrf', '')
            expected = session.get('login_csrf', '')
            if (not isinstance(expected, str) or not supplied
                    or not secrets.compare_digest(supplied.encode(), expected.encode())):
                # Reject the stale submission, but let a mobile browser recover
                # in place without replaying credentials or weakening CSRF.
                session.pop('login_csrf', None)
                return render_template('login.html',
                    error='Your sign-in page expired or its browser session was lost. Please sign in again.',
                    login_csrf=token()), 400
            origin = request.headers.get('Origin')
            if origin is not None and origin != 'https://dashboard.ponderinvestai.com':
                abort(403)
            try:
                allowed = attempts.consume(request.remote_addr)
            except sqlite3.Error:
                return 'Sign-in temporarily unavailable', 503
            if not allowed:
                return 'Too many sign-in attempts. Try again later.', 429, {'Retry-After': '600'}
            supplied_username = request.form.get('username', '')
            supplied_password = request.form.get('password', '')
            username_ok = secrets.compare_digest(supplied_username.encode(), username.encode())
            try:
                password_ok = (check_password_hash(password_hash, supplied_password) if password_hash else
                               secrets.compare_digest(supplied_password.encode(), password.encode()))
            except (ValueError, TypeError):
                password_ok = False
            if username_ok and password_ok:
                session.clear()
                session.update(authenticated=True, username=username, security_login_at=now(),
                               security_seen_at=now(), login_csrf=secrets.token_urlsafe(32))
                return redirect(safe_next(request.args.get('next', '/')))
            error = 'Invalid username or password.'
        return render_template('login.html', error=error, login_csrf=token())

    if 'login' not in app.view_functions:
        raise ValueError('Expected existing login endpoint')
    app.view_functions['login'] = protected_login

    @app.before_request
    def expire_sessions():
        from new_ponder_site.performance import public_code_request
        if public_code_request():return None
        if not session.get('authenticated'):
            return None
        started, seen = session.get('security_login_at'), session.get('security_seen_at')
        valid = (type(started) in (int, float) and type(seen) in (int, float)
                 and 0 <= now()-started <= 28800 and 0 <= now()-seen <= 1800)
        if not valid:
            session.clear()
            if request.path.startswith(('/api/', '/command/api/')):
                return jsonify(error='Sign in required'), 401
            return redirect('/login')
        session['security_seen_at'] = now()
        return None

    @app.after_request
    def headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Permissions-Policy'] = ('camera=(), microphone=(self), geolocation=()'
            if request.path == '/command/voice' else 'camera=(), microphone=(), geolocation=()')
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Strict-Transport-Security'] = 'max-age=31536000'
        response.headers.setdefault('Content-Security-Policy-Report-Only',
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        from new_ponder_site.performance import asset_response
        asset_response(response)
        return response

    hooks = app.after_request_funcs[None]
    hooks.remove(headers)
    hooks.insert(0, headers)
