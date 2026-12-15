"""Bounded owner updates with durable per-channel receipts and semantic deduplication."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .delivery import send_discord, send_ntfy

LINK = 'https://dashboard.ponderinvestai.com/command/team'
ZONE = ZoneInfo('America/Phoenix')


def read(path, limit=2_000_000):
    if path.is_symlink():
        raise ValueError('Symlinked report')
    with path.open('rb') as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Oversized report')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('Invalid report')
    return value


def write(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, sort_keys=True))
    temporary.replace(path)


def clean(value, size=100):
    return ' '.join(str(value).split())[:size].replace('@', '')


def observations(report, now):
    stamp = report.get('last_tick')
    fresh = type(stamp) in (int, float) and 0 <= now - stamp <= 900
    roles = report.get('roles', [])
    if not isinstance(roles, list) or len(roles) > 32:
        roles = []
    seen = {'team': 'fresh' if fresh else 'stale'}
    labels = {}
    for role in roles:
        if not isinstance(role, dict) or not isinstance(role.get('id'), str):
            continue
        identifier = role['id'][:60]
        state = clean(role.get('status', role.get('state', 'waiting')), 40)
        # Timestamps, heartbeat ages, dataset hashes and routine counts are not changes.
        semantic = [state, role.get('headline')]
        if identifier in ('security_analyst', 'qa_tester'):
            semantic.append(role.get('findings'))
        seen[identifier] = hashlib.sha256(json.dumps(semantic, sort_keys=True).encode()).hexdigest()
        labels[identifier] = f"{clean(role.get('name', identifier), 55)}: {state}"
    for experiment in report.get('experiments', [])[:100]:
        if not isinstance(experiment, dict):
            continue
        # Coarse milestones are research evidence, never a recommendation to trade.
        spec = experiment.get('spec', {})
        key = 'experiment:' + hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]
        count = experiment.get('new_matured_events', 0)
        if type(count) is int and count >= 20:
            seen[key] = str(count // 20)
            labels[key] = 'Forward research gained another 20 matured observations; review required'
    return fresh, seen, labels, roles


def tick(report, state, now):
    """Pure policy: one activation, meaningful changes, one weekday 16:15 Phoenix recap."""
    fresh, seen, labels, roles = observations(report, now)
    local = datetime.fromtimestamp(now, ZONE)
    previous = state.get('observed', {})
    changed = set(seen) ^ set(previous)
    changed.update(k for k in seen.keys() & previous.keys() if seen[k] != previous[k])
    pending = set(state.get('changes', [])) | changed
    quiet = local.hour < 7 or local.hour >= 21
    recap = local.weekday() < 5 and (local.hour, local.minute) >= (16, 15)
    recap_key = local.date().isoformat()
    kind = None
    if not state.get('activated'):
        kind = 'activation'
    elif not state.get('pending') and not quiet:
        if recap and state.get('recap') != recap_key:
            kind = 'recap'
        elif pending and now - state.get('last_created', 0) >= 3600:
            kind = 'changes'
    if kind:
        lines = []
        if kind == 'activation':
            lines.append('Research team updates are enabled. Meaningful changes plus one weekday afternoon recap; quiet hours 9pm-7am Arizona.')
        elif kind == 'recap':
            lines.append('Weekday research recap (Arizona time).')
        else:
            lines.append('Research team changes since the last update:')
        lines.append(f"Team report: {'fresh' if fresh else 'unavailable or stale'}. {len(roles)} specialists reported.")
        chosen = labels if kind in ('activation', 'recap') else {k: labels[k] for k in sorted(pending) if k in labels}
        for key, label in list(chosen.items())[:12]:
            lines.append('• ' + label)
        lines.extend(['Research findings require review. No trading settings changed.', LINK])
        message = '\n'.join(lines)[:1700]
        event = {'id': hashlib.sha256(f'{now}:{kind}:{message}'.encode()).hexdigest(),
                 'kind': kind, 'created_at': now, 'message': message, 'channels': {}}
        state['pending'] = event
        state['activated'] = True
        state['last_created'] = now
        if recap:
            state['recap'] = recap_key
        pending.clear()
    state['observed'] = seen
    state['changes'] = sorted(pending)
    return state


def run(report_path, state_dir, publish_dir, now=None, senders=None, environ=None):
    now = time.time() if now is None else now
    environ = os.environ if environ is None else environ
    senders = senders or {'ntfy': send_ntfy, 'discord': send_discord}
    state_dir.mkdir(parents=True, exist_ok=True)
    publish_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            state = read(state_dir / 'state.json', 200_000)
        except FileNotFoundError:
            state = {}
        try:
            report = read(report_path)
        except (OSError, ValueError):
            report = {}
        # Never overwrite a still-pending delivery, even during initial activation.
        if not state.get('pending'):
            tick(report, state, now)
        else:
            _, seen, _, _ = observations(report, now)
            old = state.get('observed', {})
            changes = {k for k in set(seen) | set(old) if seen.get(k) != old.get(k)}
            state['changes'] = sorted(set(state.get('changes', [])) | changes)
            state['observed'] = seen
        write(state_dir / 'state.json', state)
        event = state.get('pending')
        if event:
            for channel, envkey in [('ntfy', 'NTFY_TOPIC'), ('discord', 'DISCORD_WEBHOOK_URL')]:
                receipt = event['channels'].get(channel, {})
                if receipt.get('status') == 'server_accepted' or receipt.get('attempts', 0) >= 3:
                    continue
                if now - receipt.get('at', -10000) < 600:
                    continue
                attempts = receipt.get('attempts', 0) + 1
                # Persist before sending: a process crash cannot cause an immediate duplicate.
                receipt = {'status': 'unconfirmed', 'attempts': attempts, 'at': now}
                event['channels'][channel] = receipt
                write(state_dir / 'state.json', state)
                try:
                    result = senders[channel](environ.get(envkey), 'Ponder research team', event['message'])
                    receipt.update(status=result['status'], http_status=result.get('http_status'))
                except Exception:
                    receipt['status'] = 'unconfirmed'
                write(state_dir / 'state.json', state)
            if all(r.get('status') == 'server_accepted' or r.get('attempts', 0) >= 3 for r in event['channels'].values()) and len(event['channels']) == 2:
                state['last_event'] = event
                state.pop('pending')
        latest = state.get('pending') or state.get('last_event') or {}
        public = {'at': now, 'policy': 'Meaningful changes + weekday 16:15 recap; America/Phoenix; quiet 21:00–07:00',
                  'summary': latest.get('message', 'No update yet'), 'event_at': latest.get('created_at'),
                  'channels': latest.get('channels', {}), 'pending': bool(state.get('pending')),
                  'device_receipt': 'unconfirmed'}
        write(state_dir / 'state.json', state)
        write(publish_dir / 'latest.json', public)
        return public
