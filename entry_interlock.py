"""Paper entry interlock; deliberately independent of browser presence and exits."""
import json
import math
import os
from pathlib import Path
import stat
import subprocess
import time


REPORT = Path('/srv/ponder-operations/status.json')
HOLD = 'SERVICE_ENTRY_HOLD.json'
UNITS = ('tradebot.service', 'tradebot-dashboard.service')
EXPECTED = {
    'clock': 'fresh',
    'feed': 'fresh',
    'heartbeat:0': 'fresh',
    'paper_release': 'verified',
    'unit:tradebot.service': 'healthy',
    'unit:tradebot-dashboard.service': 'healthy',
}


class EntryHealthError(ValueError):
    pass


def validate_report(report, now):
    if not isinstance(report, dict) or report.get('schema_version') != 1:
        raise EntryHealthError('Operational report is missing or invalid')
    observed = report.get('observed_at')
    if type(observed) not in (int, float) or not math.isfinite(observed):
        raise EntryHealthError('Operational observation time is invalid')
    if not -2 <= now - observed <= 90:
        raise EntryHealthError('Operational report is stale or future-dated')
    checks = report.get('checks')
    if not isinstance(checks, dict) or report.get('healthy') is not True:
        raise EntryHealthError('Operational health is not verified')
    if checks.get('entry_hold') is not None:
        raise EntryHealthError('Watchdog review is required')
    expected = dict(EXPECTED)
    if report.get('market') == 'closed':
        expected['feed'] = checks.get('feed') if checks.get('feed') in ('fresh', 'stale_market_closed') else 'fresh'
    elif report.get('market') != 'open':
        raise EntryHealthError('Market session status is unknown')
    if any(checks.get(name) != value for name, value in expected.items()):
        raise EntryHealthError('A trading-critical source is unavailable')
    if any(value not in ('healthy', 'fresh', 'verified', 'stale_market_closed') for value in checks.values()):
        raise EntryHealthError('An additional operational check requires review')
    control = report.get('control')
    if not isinstance(control, dict) or control.get('paper_release_verified') is not True:
        raise EntryHealthError('Paper release attestation is unavailable')
    return report['market']


def read_report():
    import pwd
    trusted = {0, pwd.getpwnam('ponder-watchdog').pw_uid}
    descriptor = os.open(REPORT, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 65536:
            raise EntryHealthError('Operational report is not a bounded regular file')
        if metadata.st_uid not in trusted or metadata.st_mode & 0o022:
            raise EntryHealthError('Operational report ownership is not trusted')
        return json.loads(os.read(descriptor, 65537))
    finally:
        os.close(descriptor)


def service_health():
    result = subprocess.run(
        ['/usr/bin/systemctl', 'show', *UNITS, '--property=Id,ActiveState,SubState', '--no-pager'],
        capture_output=True, text=True, timeout=2, check=True,
    )
    states = {}
    for block in result.stdout.strip().split('\n\n'):
        fields = dict(line.split('=', 1) for line in block.splitlines() if '=' in line)
        states[fields.get('Id')] = (fields.get('ActiveState'), fields.get('SubState'))
    if set(states) != set(UNITS) or any(value != ('active', 'running') for value in states.values()):
        raise EntryHealthError('A trading-critical service is not running')


def latch(root):
    path = Path(root) / HOLD
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(descriptor, 'w') as handle:
        json.dump({'schema_version': 1, 'reason': 'service_health_review_required', 'observed_at': time.time()}, handle)
        handle.flush()
        os.fsync(handle.fileno())


def require_entry_interlock(root):
    try:
        if os.path.lexists(Path(root) / HOLD):
            raise EntryHealthError('Service-health entry hold requires operator review')
        market = validate_report(read_report(), time.time())
        service_health()
    except Exception as error:
        try:
            latch(root)
        except OSError:
            raise EntryHealthError('Entry blocked; health hold could not be persisted') from None
        raise EntryHealthError('Entry blocked; service health requires operator review') from error
    if market != 'open':
        raise EntryHealthError('Market is closed; no new entry is permitted')
