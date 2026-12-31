"""Promotion gate: decides which research setup families have earned the right to be considered for live use.
It only REPORTS. It never changes live trading. A family can be used live only if it passes every test here AND you
add it to data/promotion_approved.json yourself. If an approved family stops passing it is flagged REVOKED.

Tests use walk-forward holdout (the last 40% of events by time is never used to judge the first 60%), cluster the
events by session date so correlated same-day signals count once, and check the result does not hinge on one symbol."""
import csv, json, math, os, statistics, sys, time, io, hashlib
from collections import defaultdict
from .maturity import Calendar, MaturityError, FIELDS

CRITERIA = dict(min_events=150, min_holdout=60, min_holdout_sessions=25, min_holdout_mean_pct=0.30, min_t=2.5,
                min_train_mean_pct=0.0, min_profit_factor=1.2, holdout_fraction=0.4)


def _load(path, calendar=None, now_fn=time.time, raw_bytes=None):
    calendar = calendar or Calendar.load(os.path.join(os.path.dirname(path), "calendar.json"), now_fn())
    rows = []
    try:
        with (io.StringIO(raw_bytes.decode('utf-8-sig')) if raw_bytes is not None else open(path, newline='')) as h:
            reader = csv.DictReader(h)
            if not set(FIELDS).issubset(reader.fieldnames or []):
                raise MaturityError('Legacy research rows require a calendar-verified rebuild')
            for r in reader:
                try:
                    if not calendar.accepts(r):
                        continue
                    rows.append((r['ts_utc'], r['session'], r['symbol'], r['family'], float(r['bracket_5d'])))
                except (KeyError, TypeError, ValueError):
                    continue
    except OSError:
        pass
    return rows


def _session_means(rows):
    by = defaultdict(list)
    for _, sess, _, _, v in rows:
        by[sess].append(v)
    return [sum(v) / len(v) for _, v in sorted(by.items())]


def _t(xs):
    if len(xs) < 3:
        return 0.0
    sd = statistics.stdev(xs)
    return statistics.mean(xs) / (sd / math.sqrt(len(xs))) if sd > 0 else 0.0


def _pf(vals):
    g = sum(v for v in vals if v > 0)
    l = -sum(v for v in vals if v < 0)
    return g / l if l > 0 else (99.0 if g > 0 else 0.0)


def evaluate_family(rows, C=CRITERIA):
    rows = sorted(rows)
    n = len(rows)
    cut = int(n * (1 - C['holdout_fraction']))
    train, hold = rows[:cut], rows[cut:]
    hv = [r[4] for r in hold]
    hs = _session_means(hold)
    half = len(hold) // 2
    h1, h2 = [r[4] for r in hold[:half]], [r[4] for r in hold[half:]]
    m = dict(events=n, train_events=len(train), holdout_events=len(hold), holdout_sessions=len(hs),
             train_mean=round(statistics.mean(r[4] for r in train), 3) if train else None,
             holdout_mean=round(statistics.mean(hv), 3) if hv else None,
             holdout_win_rate=round(sum(v > 0 for v in hv) / len(hv), 3) if hv else None,
             holdout_profit_factor=round(_pf(hv), 2) if hv else None, holdout_t_by_session=round(_t(hs), 2))
    fails = []
    if n < C['min_events']:
        fails.append(f"only {n} events (need {C['min_events']})")
    if len(hold) < C['min_holdout']:
        fails.append(f"only {len(hold)} holdout events (need {C['min_holdout']})")
    if len(hs) < C['min_holdout_sessions']:
        fails.append(f"holdout spans {len(hs)} sessions (need {C['min_holdout_sessions']})")
    insufficient = bool(fails)
    if hv:
        if m['train_mean'] is None or m['train_mean'] <= C['min_train_mean_pct']:
            fails.append('training period not profitable')
        if m['holdout_mean'] < C['min_holdout_mean_pct']:
            fails.append(f"holdout mean {m['holdout_mean']}% below {C['min_holdout_mean_pct']}%")
        if m['holdout_t_by_session'] < C['min_t']:
            fails.append(f"holdout t={m['holdout_t_by_session']} below {C['min_t']}")
        if m['holdout_profit_factor'] < C['min_profit_factor']:
            fails.append(f"profit factor {m['holdout_profit_factor']} below {C['min_profit_factor']}")
        if h1 and h2 and (statistics.mean(h1) <= 0 or statistics.mean(h2) <= 0):
            fails.append('holdout not positive in both halves')
        by_sym = defaultdict(float)
        for r in hold:
            by_sym[r[2]] += r[4]
        if by_sym:
            top = max(by_sym, key=by_sym.get)
            rest = [r[4] for r in hold if r[2] != top]
            m['top_symbol'] = top
            if not rest or statistics.mean(rest) <= 0:
                fails.append(f'result depends on one symbol ({top})')
    if insufficient:
        status = 'INSUFFICIENT'
    elif not fails:
        status = 'CANDIDATE'
    elif m['holdout_mean'] is not None and (m['holdout_mean'] <= 0 or m['holdout_t_by_session'] < -1):
        status = 'REJECTED'
    else:
        status = 'WATCH'
    m.update(status=status, failed=fails)
    return m


def evaluate(events_csv, out_path, approved_path, now=None, calendar=None):
    fam = defaultdict(list)
    maturity_error = None; raw = b''
    try:
        with open(events_csv, 'rb') as stream:raw = stream.read(32_000_001)
        if len(raw)>32_000_000:raise MaturityError('Promotion input exceeds size bound')
        calendar = calendar or Calendar.load(os.path.join(os.path.dirname(events_csv),'calendar.json'),time.time())
        loaded = _load(events_csv, calendar=calendar, raw_bytes=raw)
    except (MaturityError,OSError,UnicodeError) as error:
        loaded, maturity_error = [], str(error)
    for r in loaded:
        fam[r[3]].append(r)
    try:
        approved = set(json.load(open(approved_path)).get('approved', []))
    except (OSError, ValueError):
        approved = set()
    out = {}
    for f, rows in fam.items():
        m = evaluate_family(rows)
        if f in approved:
            m['status'] = 'APPROVED' if m['status'] == 'CANDIDATE' else 'REVOKED'
            if m['status'] == 'REVOKED':
                m['failed'] = ['approved earlier but no longer passes: ' + '; '.join(m['failed'])]
        out[f] = m
    for f in approved - set(out):
        out[f] = dict(status='REVOKED', failed=['approved but no data'], events=0)
    res = dict(generated_at=now or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), criteria=CRITERIA, families=out,
               maturity_error=maturity_error, source_sha256=hashlib.sha256(raw).hexdigest() if raw else None,
               calendar_digest=calendar.digest if calendar is not None else None,
               note='Report only. Nothing here changes live trading. Approval is recorded by you in promotion_approved.json.')
    tmp = out_path + '.tmp'
    with open(tmp, 'w') as h:
        json.dump(res, h, indent=1)
    os.replace(tmp, out_path)
    return res


def main():
    d = os.environ.get('PONDER_LIVE_HOME', os.path.expanduser('~/ponder-live')) + '/data'
    r = evaluate(d + '/research/events.csv', d + '/research/promotion.json', d + '/promotion_approved.json')
    for f, m in sorted(r['families'].items()):
        print(f"{f:28s} {m['status']:12s} n={m['events']:5d} hold_mean={m.get('holdout_mean')} t={m.get('holdout_t_by_session')}")


if __name__ == '__main__':
    sys.exit(main())
