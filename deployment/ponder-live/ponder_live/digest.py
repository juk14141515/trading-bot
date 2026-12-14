"""Scheduled status digest: python -m ponder_live.digest [open|close|daily]. Read-only; sends via ntfy/Discord."""
import json, os, sys, urllib.request
from .notify import Notifier

def main(kind='daily'):
    root = os.environ.get('PONDER_LIVE_HOME', os.path.expanduser('~/ponder-live'))
    secret = open(os.path.join(root, 'data', 'proxy.secret')).read().strip()
    req = urllib.request.Request('http://127.0.0.1:5051/api/status', headers={'X-Live-Proxy': secret})
    n = Notifier.from_env()
    try:
        s = json.load(urllib.request.urlopen(req, timeout=10))
    except Exception as e:
        n.send_now('Ponder Live: DOWN', 'Status check failed (%s). The watchdog should restart it; check the site.' % type(e).__name__, urgent=True)
        return 1
    ex = s.get('extra') or {}
    pos = ex.get('positions') or []
    h = s.get('health') or {}
    lines = ['State %s | health %s (%s)' % (s.get('state'), h.get('level'), h.get('score')),
             'Equity $%.2f | cash $%.2f' % (float(s.get('equity') or 0), float(s.get('cash') or 0)),
             'Positions: ' + (', '.join('%s x%s %+.1f%%' % (p.get('symbol'), p.get('qty'), float(p.get('plpc') or 0) * 100) for p in pos) or 'none')]
    if s.get('state') != 'RUNNING':
        lines.append('Bot is not running; trades only start when you press Start.')
    n.send_now('Ponder Live %s update' % kind, '\n'.join(lines), urgent=(h.get('level') == 'RED' or s.get('state') == 'REVIEW_REQUIRED'))
    return 0

if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'daily'))
