"""Observe Ponder health and request one trial ring per confirmed incident."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess
import tempfile
import time

from ponder_voice_alerts import VoiceAlerts


ROOT = Path('/var/lib/ponder-voice')
HEALTH = Path('/home/ubuntu/ponder-live/data/health.json')
TRIAL_END = datetime(2027, 1, 9, tzinfo=timezone.utc).timestamp()
STATES_DOWN = {'inactive', 'failed', 'deactivating'}


def observe(service, report, now):
    if service in STATES_DOWN:
        return 'live_engine_down'
    if service != 'active':
        return 'unknown'
    stamp = report.get('at')
    if type(stamp) not in (int, float) or not 0 <= now - stamp < 86400:
        return 'unknown'
    if now - stamp >= 180:
        return 'live_engine_stalled'
    positions = report.get('positions')
    protected = report.get('protected')
    if type(positions) is not int or positions < 0:
        return 'unknown'
    if positions == 0:
        return 'healthy'
    if protected is False:
        return 'unprotected_live_position'
    return 'healthy' if protected is True else 'unknown'


def advance(previous, observation, now):
    state = dict(previous)
    if observation == 'unknown':
        state.update(candidate=None, count=0)
        return state, None
    if state.get('candidate') != observation:
        state.update(candidate=observation, count=1, started_at=now)
        return state, None
    if now - state['started_at'] < 15:
        return state, None
    state['count'] = 2
    if observation == 'healthy':
        return {'candidate': 'healthy', 'count': 2, 'started_at': state['started_at']}, None
    if not state.get('incident'):
        state['incident'] = 'critical-' + secrets.token_hex(16)
    if state.get('outcome'):
        return state, None
    return state, state['incident']


def read_json(path, limit, private=False):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | (os.O_NOFOLLOW if private else 0))
    with os.fdopen(fd, 'rb') as stream:
        mode = os.fstat(stream.fileno())
        if not stat.S_ISREG(mode.st_mode) or mode.st_size > limit:
            raise ValueError('Invalid input file')
        if private and (mode.st_uid != os.geteuid() or mode.st_mode & 0o077):
            raise ValueError('Invalid private file permissions')
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Input exceeds size limit')
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError('Expected JSON object')
    return result


def save(path, state):
    fd, temp = tempfile.mkstemp(prefix='.critical-ring-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(state, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def main():
    now = time.time()
    if now >= TRIAL_END:
        return
    service = subprocess.check_output(
        ['/usr/bin/systemctl', 'show', '--property=ActiveState', '--value', 'ponder-live.service'],
        text=True, timeout=5).strip()
    try:
        report = read_json(HEALTH, 65536)
    except (OSError, ValueError):
        try:
            age = now - HEALTH.stat().st_mtime
        except OSError:
            age = None
        report = {'at': now - age} if age is not None and 180 <= age < 86400 else {}
    observation = observe(service, report, now)
    path = ROOT / 'critical-ring-state.json'
    try:
        previous = read_json(path, 4096, private=True)
    except FileNotFoundError:
        previous = {}
    state, incident = advance(previous, observation, now)
    if state != previous:
        save(path, state)
    if not incident:
        return
    settings = read_json(ROOT / 'twilio.json', 4096, private=True)
    adapter = VoiceAlerts(**settings, database=ROOT / 'trial-template-calls.sqlite3')
    if (ROOT / 'conversation-enabled').is_file():
        from ponder_phone_bridge import conversation_call
        outcome = conversation_call(adapter, incident, observation, now)
    else:
        outcome = adapter.trial_call(incident, now)
    if outcome != 'suppressed':
        state['outcome'] = outcome
        save(path, state)
        print(f'{observation}: {outcome}')


if __name__ == '__main__':
    os.umask(0o077)
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        raise SystemExit('Ponder voice monitor failed before completing the check.') from None
