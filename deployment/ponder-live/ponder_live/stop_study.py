"""Weekly stop study: current fixed 6% stop vs wider fixed stops and trailing stops, same bot, 1.5% risk, $500.
Trailing = stop ratchets to (highest daily high x (1 - pct)), checked next session, stop first. Wider stops size smaller (fixed risk)."""
import json, os, sys, time
from .replay import load_bars, load_events, run_window, COST, HOLD
from .config import LIMITS as LIM
from .maturity import Calendar, MaturityError, valid_bar
from .replay_evidence import METHOD
from .util import atomic_write_json

HOME = os.environ.get('PONDER_LIVE_HOME', os.path.expanduser('~/ponder-live'))
TB = os.path.expanduser('~/trading-bot')
VARIANTS = {'fixed 6% / 12% (current)': 'bot@1.5@6', 'fixed 8% / 16%': 'bot@1.5@8', 'fixed 10% / 20%': 'bot@1.5@10', 'fixed 12% / 24%': 'bot@1.5@12',
            'trailing 6%, no target': 'bot@1.5@6@trail', 'trailing 8%, no target': 'bot@1.5@8@trail', 'trailing 10%, no target': 'bot@1.5@10@trail',
            'trailing 6% + 12% target': 'bot@1.5@6@trailtp', 'trailing 8% + 16% target': 'bot@1.5@8@trailtp'}


def indep(sym, day, price, bars, cal, stop, take, trail):
    after = [d for d in cal if d > day][:HOLD]
    if len(after) < HOLD or any(not valid_bar(bars.get(sym,{}).get(d)) for d in after): return None
    st, tk = price * (1 - stop), price * (1 + take) if take else None
    for i, d in enumerate(after):
        b = bars.get(sym, {}).get(d)
        if not b: return None
        if b['o'] <= st: return (b['o'] / price - 1) * 100 - COST * 100
        if tk and b['o'] >= tk: return (b['o'] / price - 1) * 100 - COST * 100
        if b['l'] <= st: return (st / price - 1) * 100 - COST * 100
        if tk and b['h'] >= tk: return (tk / price - 1) * 100 - COST * 100
        if i == HOLD - 1: return (b['c'] / price - 1) * 100 - COST * 100
        if trail: st = max(st, b['h'] * (1 - stop))


def main():
    calendar = Calendar.load(HOME + '/data/research/calendar.json', time.time())
    bars = load_bars(HOME + '/data/research/bars', calendar)
    cal = [d for d in calendar.sessions if min(bars['SPY'])<=d<=calendar.completed_through()]
    if any(d not in bars['SPY'] for d in cal):raise MaturityError('Stop-study benchmark session coverage incomplete')
    rows = load_events(HOME + '/data/research/events.csv'); header = list(rows[0].keys())
    out = dict(generated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), data_through=cal[-1], windows={}, method=METHOD)
    for lbl, a in (('since_Aug25_paper_era', '2026-08-25'), ('last_90_days', cal[-64]), ('all_history', '2025-03-01')):
        w = run_window(rows, header, bars, a, cal[-1], variants=tuple(VARIANTS.values()), calendar=calendar)
        out['windows'][lbl] = {name: {k: w['variants'][v][k] for k in ('return_pct', 'closed_trades', 'win_rate', 'avg_trade_pct', 'max_drawdown_pct')} for name, v in VARIANTS.items()}
    d = json.load(open(TB + '/static/research/fill_adjusted_small_account_simulation_latest.json'))
    paper = {}
    for name, (s, t, tr) in {'fixed 6% / 12% (current)': (.06, .12, 0), 'fixed 8% / 16%': (.08, .16, 0), 'fixed 10% / 20%': (.10, .20, 0), 'fixed 12% / 24%': (.12, .24, 0),
                             'trailing 6%, no target': (.06, 0, 1), 'trailing 8%, no target': (.08, 0, 1), 'trailing 10%, no target': (.10, 0, 1),
                             'trailing 6% + 12% target': (.06, .12, 1), 'trailing 8% + 16% target': (.08, .16, 1)}.items():
        rs = [indep(x['symbol'], x['entry_timestamp'][:10], x['entry_fill_price'], bars, cal, s, t, tr) for x in d['fill_adjusted_completed_trades']]
        rs = [r for r in rs if r is not None]
        paper[name] = dict(n=len(rs), mean_pct=round(sum(rs) / len(rs), 2) if rs else None, win_rate=round(sum(r > 0 for r in rs) / len(rs), 2) if rs else None)
    out['paper_bot_8_real_entries_5day'] = paper
    atomic_write_json(HOME + '/data/research/stop_study.json', out)
    for k, w in out['windows'].items():
        print('==', k)
        for n, r in w.items(): print(f"{n:28s} ret={r['return_pct']:+6.2f}% trades={r['closed_trades']:3d} win={r['win_rate']} avg={r['avg_trade_pct']} mdd={r['max_drawdown_pct']}")
    print('== paper 8 entries, independent')
    for n, r in paper.items(): print(f"{n:28s} {r}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
