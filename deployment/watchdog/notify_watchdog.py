"""Bounded alerts to the user's existing ntfy channel; no broker credentials."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import time
import urllib.request

from watchdog import atomic_json, read_json, signature


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def view(report, now):
    if not isinstance(report, dict) or type(report.get('observed_at')) not in (int, float):
        return {'healthy': False, 'reason': 'watchdog_status_unavailable'}
    age = now - report['observed_at']
    if not 0 <= age <= 150:
        return {'healthy': False, 'reason': 'watchdog_status_stale_or_future'}
    if type(report.get('healthy')) is not bool or not isinstance(report.get('checks'), dict):
        return {'healthy': False, 'reason': 'watchdog_status_invalid'}
    return {'healthy': report['healthy'], 'reason': 'healthy' if report['healthy'] else 'checks_failed', 'checks': report['checks'], 'market': report.get('market', 'unknown')}


def send(topic, title, message, opener=None):
    if not isinstance(topic, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', topic):
        return {'status': 'not_configured', 'device_receipt': 'unconfirmed'}
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request('https://ntfy.sh/' + topic, data=message.encode(),
                                     headers={'Title': title, 'Priority': 'high', 'Tags': 'warning'}, method='POST')
    try:
        with opener.open(request, timeout=8) as response:
            body = response.read(4097)
            if not 200 <= response.status < 300 or len(body) > 4096:
                return {'status': 'unconfirmed', 'device_receipt': 'unconfirmed'}
            acknowledgement = json.loads(body)
            accepted = isinstance(acknowledgement, dict) and acknowledgement.get('event') == 'message' and isinstance(acknowledgement.get('id'), str) and bool(acknowledgement['id'])
            return {'status': 'server_accepted' if accepted else 'unconfirmed', 'http_status': response.status, 'device_receipt': 'unconfirmed'}
    except (OSError, ValueError, TypeError):
        return {'status': 'unconfirmed', 'device_receipt': 'unconfirmed'}


def alert_message(current, label):
    """Describe this paper monitor without asserting anything about live execution."""
    labels = {
        'clock': 'broker clock', 'feed': 'strategy feed',
        'heartbeat:0': 'bot heartbeat', 'paper_release': 'paper release verification',
        'unit:tradebot.service': 'paper bot service',
        'unit:tradebot-dashboard.service': 'dashboard service',
        'entry_hold': 'entry hold requires operator review',
    }
    accepted = ('fresh', 'healthy', 'verified', 'stale_market_closed', None)
    failed = [labels.get(name, 'additional monitor check')
              for name, value in current.get('checks', {}).items() if value not in accepted]
    detail = ' Review: ' + ', '.join(dict.fromkeys(failed)) + '.' if failed else ''
    return ('Ponder paper monitoring ' + label + '. ' + current['reason'] + '.' + detail
            + ' Check Ponder before resuming paper entries.'
            + ' This report covers paper services; check the Live workspace for live engine status.')


def notify(report, previous, now, topic, sender=send, force_test=False):
    current = view(report, now)
    fingerprint = hashlib.sha256(json.dumps(current, sort_keys=True, allow_nan=False).encode()).hexdigest()
    previous = previous if isinstance(previous, dict) else {}
    last_attempt = previous.get('last_attempt', 0)
    last_success = previous.get('last_success', 0)
    changed = previous.get('fingerprint') != fingerprint
    test_pending = force_test or bool(previous.get('test_delivery_pending'))
    needs_notice = test_pending or not current['healthy'] or bool(previous.get('notified_unhealthy'))
    pending = needs_notice and (changed or bool(previous.get('notification_pending')))
    due = force_test or (needs_notice and (pending or now - last_success >= 7200) and now - last_attempt >= 300)
    state = {**previous, 'checked_at': now, 'fingerprint': fingerprint, 'healthy': current['healthy'], 'notification_pending': pending, 'test_delivery_pending': test_pending}
    if due:
        label = 'monitoring test' if test_pending else ('recovered' if current['healthy'] else 'needs attention')
        message = alert_message(current, label)
        delivery = sender(topic, 'Ponder paper monitoring', message)
        state.update(last_attempt=now, delivery=delivery)
        if delivery.get('status') == 'server_accepted':
            state.update(last_success=now, notified_unhealthy=not current['healthy'], notification_pending=False, test_delivery_pending=False)
    return state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', default='/var/lib/ponder-watchdog')
    parser.add_argument('--test', action='store_true')
    args = parser.parse_args()
    directory = Path(args.directory)
    try:
        report = read_json(directory / 'status.json')
    except (OSError, ValueError):
        report = {}
    try:
        previous = read_json(directory / 'notify-state.json')
    except (OSError, ValueError):
        previous = {}
    state = notify(report, previous, time.time(), os.environ.get('NTFY_TOPIC'), force_test=args.test)
    atomic_json(directory / 'notify-state.json', state)
    print(json.dumps({'healthy': state['healthy'], 'delivery': state.get('delivery', {'status': 'not_due'})}))


if __name__ == '__main__':
    main()
