"""Server-only coordination of bounded observations, entry holds and notifications."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import time

from watchdog import read_json, validate_config, collect_units, observe_source, evaluate, write_reports, atomic_json
from smart_control import decide, execute_marker, OWNER, MARKER_NAME
from notify_watchdog import notify, view
from watchdog_channels import notify_channels


def release_verified(policy_path, code_root=Path('/run/ponder-code')):
    try:
        policy = read_json(policy_path)
        if policy.get('paper_only') is not True or not isinstance(policy.get('code_sha256'), dict) or not policy['code_sha256']:
            return False
        for name, expected in policy['code_sha256'].items():
            if Path(name).name != name or not name.endswith('.py'):
                return False
            path = Path(code_root) / name
            if path.stat().st_size > 1048576 or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                return False
        return True
    except (OSError, ValueError, TypeError):
        return False


def control(report, directory, marker_root, verified, now, observer):
    state_path = directory / (observer + '-control-state.json')
    try:
        previous = read_json(state_path)
    except (OSError, ValueError):
        previous = {}
    marker = marker_root / MARKER_NAME
    ownership = 'NONE'
    if os.path.lexists(marker):
        try:
            ownership = 'WATCHDOG' if read_json(marker).get('owner') == OWNER else 'OTHER'
        except (OSError, ValueError, AttributeError):
            ownership = 'UNKNOWN'
    observed = view(report, now)
    age = now - report.get('observed_at', 0) if isinstance(report, dict) else float('inf')
    fresh = 'FRESH' if 0 <= age <= 150 else 'STALE'
    decision = decide(observation_freshness=fresh, paper_mode_verified=verified,
                      watchdog_health=observed['healthy'], current_entry_stop_ownership=ownership,
                      consecutive_failures=previous.get('consecutive_failures', 0))
    result = execute_marker(decision, configured_root=marker_root, now=now)
    atomic_json(state_path, {'observed_at': now, 'consecutive_failures': decision.consecutive_failures, 'action': decision.action, 'result': result})
    return {'action': decision.action, 'result': result, 'paper_release_verified': verified}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('observe', 'notify'))
    parser.add_argument('--test-alert', action='store_true')
    parser.add_argument('--config', default='/etc/ponder-watchdog/config.json')
    parser.add_argument('--policy', default='/etc/ponder-watchdog/release-policy.json')
    parser.add_argument('--public', default='/srv/ponder-operations')
    args = parser.parse_args()
    config = validate_config(read_json(args.config))
    directory, public = Path(config['output_dir']), Path(args.public)
    now = time.time()
    verified = release_verified(args.policy)
    if args.mode == 'observe':
        observations = {'units': collect_units(), 'heartbeats': [observe_source(source) for source in config['heartbeats']],
                        'feed': observe_source(config['feed']), 'clock': observe_source(config['clock'])}
        report = evaluate(config, observations, now)
        report['checks']['paper_release'] = 'verified' if verified else 'unverified'
        if not verified:
            report['healthy'] = False
        action = control(report, directory, public, verified, now, 'observer')
        report['control'] = action
        if os.path.lexists(public / MARKER_NAME):
            report['checks']['entry_hold'] = 'operator_review_required'
            report['healthy'] = False
        write_reports(config, report)
        atomic_json(public / 'status.json', report)
        os.chmod(public / 'status.json', 0o644)
        print(json.dumps({'healthy': report['healthy'], 'control': action}))
        return 0
    try:
        report = read_json(directory / 'status.json')
    except (OSError, ValueError):
        report = {}
    control(report, directory, public, verified, now, 'notifier')
    try:
        previous = read_json(directory / 'notify-state.json')
    except (OSError, ValueError):
        previous = {}
    state = notify_channels(report, previous, time.time(), os.environ, force_test=args.test_alert or not previous)
    atomic_json(directory / 'notify-state.json', state)
    print(json.dumps({'healthy': state['healthy'], 'delivery': state.get('delivery', {'status': 'not_due'})}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
