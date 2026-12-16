import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time


DIRECTORY = Path('/var/lib/ponder-security')
KEYS = {'admin_keys': Path('/home/ubuntu/.ssh/authorized_keys'),
        'worker_keys': Path('/var/lib/ponder-worker/.ssh/authorized_keys'),
        'root_keys': Path('/root/.ssh/authorized_keys')}
INTEGRITY = {'worker_entry': Path('/opt/ponder-research-control/entry.py'),
             'monitor_protocol': Path('/opt/ponder-research-control/monitor_protocol.py'),
             'watch_backend': Path('/home/ubuntu/trading-bot/new_ponder_site/command_center/observability.py'),
             'watch_script': Path('/home/ubuntu/trading-bot/new_ponder_site/command_center/static/watch.js')}


def hashes(paths):
    return {name: hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None for name, path in paths.items()}


def command(arguments):
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=20)
    if result.returncode or len(result.stdout) > 4_000_000:
        raise OSError('Security observation unavailable')
    return result.stdout


def configuration(output):
    return dict(line.split(' ', 1) for line in output.splitlines() if ' ' in line)


def journal_summary(output):
    lines = output.splitlines()
    result = {'window_minutes': 15, 'accepted_research': 0, 'accepted_admin': 0,
              'accepted_other': 0, 'accepted_password': 0, 'failed_attempts': 0,
              'truncated': len(lines) >= 2000}
    for line in lines:
        match = re.search(r'Accepted (\S+) for (\S+) from ', line)
        if match:
            method, user = match.groups()
            category = 'accepted_research' if user == 'ponder-worker' else 'accepted_admin' if user == 'ubuntu' else 'accepted_other'
            result[category] += 1
            if method != 'publickey':
                result['accepted_password'] += 1
        if 'Failed password' in line or 'Invalid user' in line:
            result['failed_attempts'] += 1
    return result


def recent_journal_files(now, roots=(Path('/var/log/journal'),Path('/run/log/journal'))):
    # Do not rescan months of archived journals on a small trading server. File
    # rotation updates mtimes; include every system journal changed in this window.
    paths=[path for root in roots for path in root.glob('*/*.journal')
           if path.name.startswith('system') and path.stat().st_mtime>=now-960]
    if not paths or len(paths)>8:raise OSError('Bounded system-journal window unavailable')
    return sorted(paths)


def collect(baseline):
    checks = {}
    try:
        config = configuration(command(['/usr/sbin/sshd', '-T']))
        checks['ssh_password_login_disabled'] = config.get('passwordauthentication') == 'no' and config.get('kbdinteractiveauthentication') == 'no'
        checks['root_ssh_login_disabled'] = config.get('permitrootlogin') == 'no'
    except (OSError, subprocess.SubprocessError):
        checks.update(ssh_password_login_disabled=None, root_ssh_login_disabled=None)
    try:
        config = configuration(command(['/usr/sbin/sshd', '-T', '-C', 'user=ponder-worker,host=localhost,addr=127.0.0.1']))
        checks['restricted_worker_gateway'] = (config.get('disableforwarding') == 'yes' and config.get('permittty') == 'no'
                                               and config.get('permituserrc') == 'no'
                                               and config.get('forcecommand') == '/usr/bin/python3 -I /opt/ponder-research-control/entry.py')
    except (OSError, subprocess.SubprocessError):
        checks['restricted_worker_gateway'] = None
    try:
        checks['firewall_active'] = command(['/usr/sbin/ufw', 'status']).startswith('Status: active')
    except (OSError, subprocess.SubprocessError):
        checks['firewall_active'] = None
    for label, paths in (('key_inventory_unchanged', KEYS), ('research_gateway_unchanged', INTEGRITY)):
        try:
            checks[label] = bool(baseline.get(label)) and hashes(paths) == baseline[label]
        except OSError:
            checks[label] = None
    try:
        files=recent_journal_files(time.time())
        arguments=['/usr/bin/journalctl']
        for path in files:arguments.extend(['--file',str(path)])
        arguments.extend(['-u','ssh','--since','15 minutes ago','-n','2000','--reverse','--no-pager','-o','cat'])
        journal = journal_summary(command(arguments))
        checks['ssh_journal_available'] = True
        checks['known_login_identities_only'] = None if journal['truncated'] else journal['accepted_other'] == 0 and journal['accepted_password'] == 0
        journal_error=None
    except (OSError, subprocess.SubprocessError) as error:
        journal = None
        journal_error='timeout' if isinstance(error,subprocess.TimeoutExpired) else 'observation_unavailable'
        checks.update(ssh_journal_available=False, known_login_identities_only=None)
    descriptions = {
        'ssh_password_login_disabled': 'SSH password-authentication policy needs review.',
        'root_ssh_login_disabled': 'Direct root SSH key login is still permitted. This is a hardening gap, not proof of intrusion.',
        'restricted_worker_gateway': 'Restricted research-worker SSH policy needs review.',
        'firewall_active': 'Server firewall status needs review.',
        'key_inventory_unchanged': 'Authorized SSH-key files differ from the owner-reviewed baseline.',
        'research_gateway_unchanged': 'Research gateway or monitoring files differ from their reviewed hashes.',
        'ssh_journal_available': 'SSH event observations are unavailable.',
        'known_login_identities_only': 'Unexpected-account or non-public-key successful SSH authentication observed. Investigate promptly.'}
    alerts = [{'code': name, 'severity': 'warning' if name == 'root_ssh_login_disabled' or value is None else 'critical',
               'message': ('Check unavailable: ' if value is None else '') + descriptions[name]}
              for name, value in checks.items() if value is not True]
    if journal and journal['failed_attempts'] >= 20:
        alerts.append({'code': 'ssh_attempts', 'severity': 'warning', 'message': 'Repeated failed SSH attempts observed; attempts alone do not establish a breach.'})
    return {'version': 1, 'checked_at': time.time(), 'checks': checks, 'ssh': journal, 'journal_error':journal_error,'alerts': alerts,
            'scope': 'Read-only posture and change detection; not full intrusion detection. No web-login, endpoint EDR or camera audit connected.'}


def main():
    baseline = json.loads((DIRECTORY / 'baseline.json').read_text())
    result = collect(baseline)
    try:
        previous = json.loads((DIRECTORY / 'status.json').read_text())
    except (OSError, ValueError):
        previous = {}
    events = previous.get('events', [])[-79:]
    signature = lambda record: [(alert['code'], alert['severity']) for alert in record.get('alerts', [])]
    if signature(previous) != signature(result) or not previous:
        events.append({'at': result['checked_at'], 'summary': 'Configured security warning set changed.',
                       'warning_codes': [alert['code'] for alert in result['alerts']]})
    result['events'] = events
    temporary = DIRECTORY / 'status.tmp'
    temporary.write_text(json.dumps(result, allow_nan=False), encoding='utf-8')
    os.chmod(temporary, 0o644)
    temporary.replace(DIRECTORY / 'status.json')
    print(json.dumps({'checked_at': result['checked_at'], 'warnings': len(result['alerts'])}))


if __name__ == '__main__':
    main()
