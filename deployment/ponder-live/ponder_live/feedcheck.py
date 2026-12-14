"""Stale strategy-feed alert: python -m ponder_live.feedcheck. Read-only; alerts via ntfy/Discord once per day."""
import datetime as dt, json, os, subprocess, time
from .notify import Notifier

FEED = os.path.expanduser('~/trading-bot/top_10_candidates_v2.json')
MAX_AGE_S = 20 * 60


def check(now=None, mtime=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.weekday() >= 5 or not (dt.time(13, 45) <= now.time() <= dt.time(20, 0)):
        return None                                   # outside regular hours (UTC, DST-agnostic window)
    mtime = os.path.getmtime(FEED) if mtime is None and os.path.exists(FEED) else mtime
    age = None if mtime is None else now.timestamp() - mtime
    return age if (age is None or age > MAX_AGE_S) else 0


def main():
    root = os.environ.get('PONDER_LIVE_HOME', os.path.expanduser('~/ponder-live'))
    st_path = os.path.join(root, 'data', 'feedcheck.json')
    st = json.load(open(st_path)) if os.path.exists(st_path) else {}
    now = dt.datetime.now(dt.timezone.utc); today = now.date().isoformat()
    r = check(now)
    n = Notifier.from_env()
    if r is None:
        return 0
    if r == 0:
        if st.get('alerted') == today and not st.get('recovered'):
            n.send_now('Ponder Live: strategy feed recovered', 'Fresh candidates are flowing again; entries can resume.')
            st['recovered'] = True
    elif st.get('alerted') != today:
        svc = subprocess.run(['systemctl', 'is-active', 'tradebot'], capture_output=True, text=True).stdout.strip()
        age = 'missing' if r is None else '%d min old' % (r // 60)
        n.send_now('Ponder Live: strategy feed STALE', 'Candidate file is %s during market hours, so the live bot cannot enter new trades (existing positions stay protected). Signal service tradebot is %s.' % (age, svc), urgent=False)
        st.update(alerted=today, recovered=False)
    json.dump(st, open(st_path, 'w'))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
