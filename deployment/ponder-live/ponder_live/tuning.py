"""Weekly score-floor tuning from REAL fills, with human approval.

  python -m ponder_live.tuning propose     # weekly timer: analyse, write + notify a proposal (changes nothing)
  python -m ponder_live.tuning approve ID  # operator only (SSH): writes data/score_floor.json
  python -m ponder_live.tuning reject ID
The engine reads data/score_floor.json each cycle, clamped to [FLOOR_MIN, FLOOR_MAX]. Proposals only ever RAISE
floors by at most STEP per week; lowering is never proposed automatically."""
import json, math, os, sys, time
from .config import LIMITS
from .util import atomic_write_json

FLOOR_MIN, FLOOR_MAX, STEP = 66, 80, 2
MIN_TRADES, MIN_BAND, BAND = 20, 8, 4
EXPIRE_S = 14 * 86400


def effective_floors(path, limits=LIMITS):
    """Base limits plus the approved override, clamped. Never lowers below the config values minus 2."""
    f, e = limits['min_final_score'], limits['min_entry_score']
    try:
        with open(path) as h:
            o = json.load(h)
        f = min(FLOOR_MAX, max(FLOOR_MIN, int(o['min_final_score'])))
        e = min(FLOOR_MAX, max(FLOOR_MIN, int(o['min_entry_score'])))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return f, e


def apply_overrides(limits, path):
    f, e = effective_floors(path, limits)
    return dict(limits, min_final_score=f, min_entry_score=e)


def _stats(rs):
    n = len(rs)
    if n < 2:
        return n, (rs[0] if rs else 0.0), 0.0
    m = sum(rs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in rs) / (n - 1))
    return n, m, (m / (sd / math.sqrt(n)) if sd else 0.0)


def analyse(trades, cur_final, cur_entry):
    """trades: closed round trips with 'score' (final) and 'ret_pct'. Returns a proposal dict or a reason."""
    sc = [t for t in trades if t.get('score') is not None]
    if len(sc) < MIN_TRADES:
        return {'propose': False, 'reason': f'only {len(sc)} real closed trades with a recorded score (need {MIN_TRADES}); no change proposed'}
    band = [t['ret_pct'] for t in sc if t['score'] < cur_final + BAND]
    upper = [t['ret_pct'] for t in sc if t['score'] >= cur_final + BAND]
    nb, mb, tb = _stats(band)
    nu, mu, _ = _stats(upper)
    ev = {'trades': len(sc), 'band': f'{cur_final}-{cur_final + BAND - 0.01:.0f}', 'band_n': nb, 'band_mean_pct': round(mb, 3),
          'band_t': round(tb, 2), 'upper_n': nu, 'upper_mean_pct': round(mu, 3)}
    if nb >= MIN_BAND and mb < 0 and mu > mb and cur_final < FLOOR_MAX:
        nf = min(FLOOR_MAX, cur_final + STEP)
        ne = min(FLOOR_MAX, cur_entry + STEP)
        return {'propose': True, 'min_final_score': nf, 'min_entry_score': ne, 'evidence': ev,
                'reason': f'real trades just above the floor lose on average ({mb:+.2f}% over {nb}) while higher scores do better ({mu:+.2f}% over {nu})'}
    return {'propose': False, 'evidence': ev, 'reason': 'real results do not justify a change'}


def _load(p, default):
    try:
        with open(p) as h:
            return json.load(h)
    except (OSError, ValueError):
        return default


def paths():
    root = os.environ.get('PONDER_LIVE_HOME', os.path.expanduser('~/ponder-live'))
    d = os.path.join(root, 'data')
    return d, os.path.join(d, 'score_floor.json'), os.path.join(d, 'proposals.json')


def propose():
    from .fills import Fills
    from .notify import Notifier
    d, floor_p, prop_p = paths()
    fl = Fills(os.path.join(d, 'fills.sqlite3'))
    cf, ce = effective_floors(floor_p)
    res = analyse(fl.trades(), cf, ce)
    props = _load(prop_p, [])
    now = time.time()
    for p in props:
        if p['status'] == 'pending' and now - p['created'] > EXPIRE_S:
            p['status'] = 'expired'
    n = Notifier.from_env()
    if res['propose'] and not any(p['status'] == 'pending' for p in props):
        pid = time.strftime('%Y%m%d', time.gmtime(now))
        props.append(dict(id=pid, created=now, status='pending', current=[cf, ce], proposed=[res['min_final_score'], res['min_entry_score']],
                          reason=res['reason'], evidence=res['evidence']))
        n.send_now('Ponder Live: score-floor proposal (needs your approval)',
                   f"Proposed: raise minimum scores {cf}/{ce} to {res['min_final_score']}/{res['min_entry_score']}. {res['reason']}. Nothing changes until you approve it (tell your Perplexity assistant 'approve {pid}').")
    else:
        n.send_now('Ponder Live: weekly score-floor review', f"No change proposed. {res['reason']}. Current floors {cf}/{ce}.")
    atomic_write_json(prop_p, props)
    print(json.dumps(res, indent=1))
    return 0


def decide(pid, ok):
    d, floor_p, prop_p = paths()
    props = _load(prop_p, [])
    p = next((x for x in props if x['id'] == pid and x['status'] == 'pending'), None)
    if not p:
        print('no such pending proposal'); return 1
    p['status'] = 'approved' if ok else 'rejected'
    p['decided'] = time.time()
    if ok:
        atomic_write_json(floor_p, {'min_final_score': p['proposed'][0], 'min_entry_score': p['proposed'][1], 'approved_proposal': pid, 'approved_at': time.time()})
    atomic_write_json(prop_p, props)
    print(p['status'], p['proposed'] if ok else '')
    return 0


if __name__ == '__main__':
    a = sys.argv[1:] or ['propose']
    raise SystemExit(propose() if a[0] == 'propose' else decide(a[1], a[0] == 'approve'))
