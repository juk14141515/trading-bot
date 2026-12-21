"""Backtest the live bot against what the paper bot actually did, at the live $500 capital. Read-only report.

A) The paper bot's 8 real completed fill-adjusted trades (Aug 25-Sep 25 2026): could the live rules/sizing have taken them?
B) The paper strategy router ('switching': trend_continuation_v1 / trend_pullback_v1) decisions Oct 20-Nov 4 2026, replayed forward
   on daily bars with the live exits (6% stop / 12% target / 5 sessions / 0.10% cost) under live sizing and live score floors.
Limits: the paper router's own exit logic (trailing stops) is not reproduced; entries fill at the recorded scanner price."""
import json, os, sqlite3, sys, time
from datetime import date, datetime
from decimal import Decimal as D
from zoneinfo import ZoneInfo

from .config import LIMITS as LIM
from .maturity import Calendar, MaturityError, valid_bar
from .replay_evidence import METHOD
from .util import atomic_write_json
from .replay import load_bars, load_events, run_window, COST, HOLD, START
from .sizing import plan_entry, NoSize

HOME = os.environ.get('PONDER_LIVE_HOME', os.path.expanduser('~/ponder-live'))
TB = os.path.expanduser('~/trading-bot')
NY = ZoneInfo('America/New_York')


def sim(signals, bars, sessions, L, fractional=False, max_pos=None):
    L = dict(L)
    if max_pos:
        L['max_positions'] = max_pos
    by_day = {}
    for s in signals:
        by_day.setdefault(s['day'], []).append(s)
    cash, pos, trades, ec, dt = D(str(START)), [], [], [], {}
    for si, d in enumerate(sessions):
        for s in sorted(by_day.get(d, []), key=lambda s: -s['score']):
            if any(p['sym'] == s['sym'] for p in pos) or dt.get(d, 0) >= L['max_trades_per_day'] or len(pos) >= L['max_positions']:
                continue
            price = D(str(s['price']))
            prior=sessions[si-1] if si else None
            if any(p['day']<d and prior not in bars.get(p['sym'],{}) for p in pos):
                raise MaturityError('Prior comparison valuation unavailable')
            gross = sum(D(str(p['entry'] if p['day']==d else bars[p['sym']][prior]['c'])) * D(str(p['qty'])) for p in pos)
            eq = cash + gross
            try:
                if fractional:
                    stop = price * (1 - L['stop_loss_pct'])
                    q = float(min(eq * L['risk_per_trade_pct'] / (price - stop), eq * L['max_position_pct'] / price, (eq * L['max_gross_pct'] - gross) / price, cash / price))
                    if q <= 0 or q * float(price) < 25: raise NoSize('small')
                    plan = dict(qty=q, price=price, stop=stop, take=price * (1 + L['take_profit_pct']))
                else:
                    plan = plan_entry(s['sym'], price, price, eq, cash, cash, gross, len(pos), L)
            except NoSize:
                continue
            cash -= plan['price'] * D(str(plan['qty']))
            pos.append(dict(sym=s['sym'], qty=plan['qty'], entry=float(plan['price']), stop=float(plan['stop']), take=float(plan['take']), day=d, age=0, profile=s.get('profile')))
            dt[d] = dt.get(d, 0) + 1
        for p in list(pos):
            if p['day'] >= d:
                continue
            b = bars.get(p['sym'], {}).get(d)
            if not valid_bar(b):
                raise MaturityError('Open comparison position lacks completed prices')
            p['age'] += 1
            px = None
            if b['o'] <= p['stop']: px, why = b['o'], 'stop(gap)'
            elif b['o'] >= p['take']: px, why = b['o'], 'target(gap)'
            elif b['l'] <= p['stop']: px, why = p['stop'], 'stop'
            elif b['h'] >= p['take']: px, why = p['take'], 'target'
            elif p['age'] >= HOLD: px, why = b['c'], 'time'
            if px is not None:
                vi, vo = p['entry'] * p['qty'], px * p['qty']
                pnl = vo - vi - COST * vi
                cash += D(str(vo - COST * vi))
                trades.append(dict(sym=p['sym'], day=p['day'], exit_day=d, entry=p['entry'], exit=round(px, 2), qty=p['qty'], pnl=round(pnl, 2),
                                   ret_pct=round(pnl / vi * 100, 2), why=why, profile=p.get('profile')))
                pos.remove(p)
        mv = sum(float(bars.get(p['sym'], {}).get(d, {}).get('c', p['entry'])) * p['qty'] for p in pos)
        ec.append(float(cash) + mv)
    peak, mdd = START, 0.0
    for e in ec:
        peak = max(peak, e); mdd = max(mdd, (peak - e) / peak * 100)
    n = len(trades); w = [t for t in trades if t['pnl'] > 0]
    return dict(return_pct=round((ec[-1] / START - 1) * 100, 2) if ec else 0.0, max_drawdown_pct=round(mdd, 2), trades=n,
                win_rate=round(len(w) / n, 3) if n else None, avg_trade_pct=round(sum(t['ret_pct'] for t in trades) / n, 2) if n else None,
                open_positions=len(pos), trade_list=trades)


def outcome(sym, day, price, bars, sessions):
    """Independent 5-session bracket outcome of a signal (stop first), as a % return after cost."""
    stop, take = price * (1 - float(LIM['stop_loss_pct'])), price * (1 + float(LIM['take_profit_pct']))
    after = [d for d in sessions if d > day][:HOLD]
    if len(after) < HOLD or any(not valid_bar(bars.get(sym,{}).get(d)) for d in after):
        return None
    for i, d in enumerate(after):
        b = bars.get(sym, {}).get(d)
        if not b: return None
        if b['o'] <= stop: return (b['o'] / price - 1) * 100 - COST * 100
        if b['o'] >= take: return (b['o'] / price - 1) * 100 - COST * 100
        if b['l'] <= stop: return (stop / price - 1) * 100 - COST * 100
        if b['h'] >= take: return (take / price - 1) * 100 - COST * 100
        if i == HOLD - 1: return (b['c'] / price - 1) * 100 - COST * 100


def stats(rs):
    rs = [r for r in rs if r is not None]
    n = len(rs)
    return dict(n=n, mean_pct=round(sum(rs) / n, 2) if n else None, win_rate=round(sum(1 for r in rs if r > 0) / n, 3) if n else None)


def main():
    calendar = Calendar.load(HOME + '/data/research/calendar.json', time.time())
    bars = load_bars(HOME + '/data/research/bars', calendar)
    cal = [d for d in calendar.sessions if min(bars['SPY'])<=d<=calendar.completed_through()]
    if any(d not in bars['SPY'] for d in cal):raise MaturityError('Comparison benchmark session coverage incomplete')
    out = {}
    # ---- A) paper bot's real trades
    d = json.load(open(TB + '/static/research/fill_adjusted_small_account_simulation_latest.json'))
    A = []
    for t in d['fill_adjusted_completed_trades']:
        ed, xd, px = t['entry_timestamp'][:10], t['exit_timestamp'][:10], t['entry_fill_price']
        row = dict(sym=t['symbol'], entry=ed, exit=xd, paper_ret_pct=round(t['return_pct_from_fills'], 2), price=round(px, 2))
        for lbl, sc in (('full', D(1)), ('half', D('0.5'))):
            L2 = dict(LIM, risk_per_trade_pct=LIM['risk_per_trade_pct'] * sc, max_position_pct=LIM['max_position_pct'] * sc)
            try:
                row['live_' + lbl + '_qty'] = plan_entry(t['symbol'], D(str(px)), D(str(px)), 500, 500, 500, 0, 0, L2)['qty']
            except NoSize as e:
                row['live_' + lbl + '_qty'] = 0
        o = outcome(t['symbol'], ed, px, bars, cal)
        row['live_exit_rules_ret_pct'] = round(o, 2) if o is not None else None
        A.append(row)
    out['A_paper_real_trades'] = dict(trades=A, paper_summary=d['paper_fill_summary'],
                                      paper_500_fractional_replay={k: d['small_account_500_replay'][k] for k in ('ending_equity', 'realized_return_pct', 'max_drawdown_pct', 'completed_replay_trades')},
                                      affordable_full=sum(1 for r in A if r['live_full_qty'] >= 1), affordable_half=sum(1 for r in A if r['live_half_qty'] >= 1))
    # ---- B) paper router replay
    c = sqlite3.connect('file:' + TB + '/paper_switch_data/decisions.sqlite3?mode=ro', uri=True)
    P, F, PF, snaps = {}, {}, {}, 0
    for ts, pl in c.execute('select timestamp,payload from decisions order by timestamp'):
        p = json.loads(pl)
        if not p['context'].get('market_open'):
            continue
        snaps += 1
        day = datetime.fromisoformat(ts[:26] + ts[-6:] if False else ts[:19]).date().isoformat()
        prof = p['decision'].get('selected')
        rows = {r['symbol']: r for r in p['scanner_rows']}
        for s in p['decision']['allowed_symbols']:
            r = rows.get(s)
            if r and s in bars:
                P.setdefault((day, s), dict(day=day, sym=s, price=r['price'], score=r['final_score'], profile=prof))
                if r['final_score'] >= LIM['min_final_score'] and r['entry_score'] >= LIM['min_entry_score']:
                    PF.setdefault((day, s), dict(day=day, sym=s, price=r['price'], score=r['final_score'], profile=prof))
        for s, r in rows.items():
            if s in bars and r['final_score'] >= LIM['min_final_score'] and r['entry_score'] >= LIM['min_entry_score']:
                F.setdefault((day, s), dict(day=day, sym=s, price=r['price'], score=r['final_score'], profile=prof))
    sets = {'paper_router_picks': list(P.values()), 'live_score_floors_on_same_scans': list(F.values()), 'router_picks_that_also_pass_live_floors': list(PF.values())}
    days = sorted({s['day'] for v in sets.values() for s in v}) or [cal[-1]]
    sess = [x for x in cal if x >= days[0]]
    B = dict(snapshots_market_open=snaps, first_day=days[0], last_day=days[-1], data_through=cal[-1])
    for name, sg in sets.items():
        B[name] = dict(signals=len(sg), independent_outcomes=stats([outcome(s['sym'], s['day'], s['price'], bars, cal) for s in sg]),
                       symbols=sorted({s['sym'] for s in sg}),
                       live_rules_500=({k: v for k, v in sim(sg, bars, sess, LIM).items() if k != 'trade_list'}),
                       live_rules_500_half_size=({k: v for k, v in sim(sg, bars, sess, dict(LIM, risk_per_trade_pct=LIM['risk_per_trade_pct'] / 2, max_position_pct=LIM['max_position_pct'] / 2)).items() if k != 'trade_list'}),
                       paper_style_fractional_2pos=({k: v for k, v in sim(sg, bars, sess, LIM, fractional=True, max_pos=2).items() if k != 'trade_list'}))
    prof = {}
    for s in sets['paper_router_picks']:
        prof.setdefault(s['profile'], []).append(outcome(s['sym'], s['day'], s['price'], bars, cal))
    B['by_profile_router_picks'] = {k: stats(v) for k, v in prof.items()}
    B['score_range_router_picks'] = [min((s['score'] for s in sets['paper_router_picks']), default=None), max((s['score'] for s in sets['paper_router_picks']), default=None)]
    out['B_router_replay'] = B
    # ---- C) live bot (with evidence gates) over the same windows
    rows = load_events(HOME + '/data/research/events.csv'); header = list(rows[0].keys())
    out['C_live_bot_same_windows'] = {}
    for lbl, a in (('paper_trade_era_Aug25_to_data', '2026-08-25'), ('router_era_Oct20_to_data', '2026-10-20')):
        w = run_window(rows, header, bars, a, cal[-1], variants=('bot', 'no_gates'), calendar=calendar)
        out['C_live_bot_same_windows'][lbl] = {v: {k: r[k] for k in ('return_pct', 'closed_trades', 'win_rate', 'avg_trade_pct', 'max_drawdown_pct')} for v, r in w['variants'].items()}
    out['method'] = METHOD
    out['generated_at'] = datetime.utcnow().isoformat() + 'Z'
    out['assumptions'] = __doc__
    atomic_write_json(HOME + '/data/research/paper_compare.json', out)
    print(json.dumps({k: v for k, v in out.items() if k != 'assumptions'}, indent=1, default=str))


if __name__ == '__main__':
    sys.exit(main())
