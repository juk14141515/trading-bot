"""Replay the live bot's actual rules on historical sessions, point in time (no look-ahead), and report results.

What it uses from the real bot: the same sizing function and Moderate limits ($500 start, whole shares, 30%/60%/3 positions,
1% risk, 3 trades/day, 6% stop / 12% target), the same score floors, and the same Evidence gate class, but evidence is rebuilt
for each session from events that had already matured before that session.
Assumptions (stated in the report): entries fill at the recorded signal price; exits are evaluated from the next session on daily
bars, stop first if both are touched, gap fills at the open; positions are closed at the 5th session; 0.10% round-trip cost.
Variants: 'bot@1.5' / 'bot@2' = same bot with 1% / 2% risk per trade (sensitivity only; live uses 1.5%). 'bot' (all gates), 'no_gates' (rules only), 'veto_only' (per-symbol evidence veto, no strategy-level blocks).
It reports; it never changes live settings."""
import csv, json, os, sys, tempfile, time
from datetime import date, timedelta
from decimal import Decimal as D

from .config import LIMITS as LIM
from .evidence import Evidence, LIVE_LIKE
from .sizing import plan_entry, NoSize

COST = 0.0010
HOLD = 5
START = 500.0


def load_bars(bars_dir):
    out = {}
    try:
        for fn in os.listdir(bars_dir):
            if fn.endswith('.json'):
                try:
                    out[fn[:-5]] = {b['d']: b for b in json.load(open(os.path.join(bars_dir, fn)))['bars']}
                except Exception:
                    pass
    except OSError:
        pass
    return out


def load_events(path):
    rows = []
    with open(path, newline='') as h:
        for r in csv.DictReader(h):
            rows.append(r)
    return rows


def _matured_before(rows, cutoff):
    return [r for r in rows if r['session'] <= cutoff]


class PIT:
    """Point-in-time Evidence: built only from events that had matured before the session."""
    def __init__(self, rows, header):
        self.rows, self.header, self.cache = rows, header, {}

    def at(self, session):
        cutoff = (date.fromisoformat(session) - timedelta(days=8)).isoformat()
        if cutoff in self.cache:
            return self.cache[cutoff]
        d = tempfile.mkdtemp(prefix='pit-')
        os.makedirs(d + '/research')
        with open(d + '/research/events.csv', 'w', newline='') as h:
            w = csv.DictWriter(h, fieldnames=self.header)
            w.writeheader()
            for r in self.rows:
                if r['session'] <= cutoff:
                    w.writerow(r)
        ev = Evidence(d, d)
        self.cache[cutoff] = ev
        return ev


def simulate(events, bars, sessions, variant, pit, floor_extra=0):
    base_variant = variant.split('@')[0]
    STOP, TAKE = None, None
    L = dict(LIM)
    parts = variant.split('@')
    if len(parts) > 1:
        L['risk_per_trade_pct'] = D(parts[1]) / 100
    if len(parts) > 2:                                   # bot@risk@stop : take-profit stays at 2x the stop
        L['stop_loss_pct'] = D(parts[2]) / 100
        L['take_profit_pct'] = D(parts[2]) / 100 * 2
    trail = parts[3] if len(parts) > 3 else None          # bot@risk@stop@trail (no target) | @trailtp (keeps 2x-stop target)
    if trail == 'trail':
        L['take_profit_pct'] = D('1.0')
    variant_name, variant = variant, base_variant
    cash, pos, trades, day_trades = D(str(START)), [], [], {}
    equity_curve, vetoed, taken_keys = [], [], set()
    fun = dict(live_style_candidates=0, score_ok=0, affordable=0, vetoed=0, entered=0)
    for si, d in enumerate(sessions):
        # 1) manage open positions with today's bar (entries made today are not checked until tomorrow)
        for p in list(pos):
            if p['entry_day'] >= d:
                continue
            b = bars.get(p['sym'], {}).get(d)
            if not b:
                continue
            p['age'] += 1
            exit_px = None
            if b['o'] <= float(p['stop']):
                exit_px, why = b['o'], 'stop(gap)'
            elif b['l'] <= float(p['stop']):
                exit_px, why = float(p['stop']), 'stop'
            elif b['o'] >= float(p['take']):
                exit_px, why = b['o'], 'target(gap)'
            elif b['h'] >= float(p['take']):
                exit_px, why = float(p['take']), 'target'
            elif p['age'] >= HOLD:
                exit_px, why = b['c'], 'time'
            if exit_px is None and trail:
                p['stop'] = max(float(p['stop']), b['h'] * (1 - float(L['stop_loss_pct'])))
            if exit_px is not None:
                val_in, val_out = float(p['entry']) * p['qty'], exit_px * p['qty']
                pnl = val_out - val_in - COST * val_in
                cash += D(str(val_out)) - D(str(COST * val_in))
                trades.append(dict(sym=p['sym'], entry_day=p['entry_day'], exit_day=d, entry=float(p['entry']), exit=exit_px, qty=p['qty'],
                                   pnl=round(pnl, 2), ret_pct=round(pnl / val_in * 100, 2), why=why, score=p['score']))
                pos.remove(p)
        # 2) candidates (live-style families only), best score first
        ev = pit.at(d) if variant != 'no_gates' else None
        rules = ev.rules() if ev else {'block': None, 'bump': 0}
        cands = {}
        for r in events.get(d, []):
            if r['family'] in LIVE_LIKE and r['valid'] == '1' and r['entry_price'] and r['symbol'] in bars:
                if r['symbol'] not in cands or float(r['score']) > float(cands[r['symbol']]['score']):
                    cands[r['symbol']] = r
        ordered = sorted(cands.values(), key=lambda r: -float(r['score']))
        fun['live_style_candidates'] += len(ordered)
        if variant == 'bot' and rules['block']:
            for r in ordered:
                if float(r['score']) >= L['min_final_score']:
                    vetoed.append((r, 'strategy block'))
            ordered = []
        for r in ordered:
            sym, score = r['symbol'], float(r['score'])
            if score < L['min_final_score'] + rules.get('bump', 0) + floor_extra:
                continue
            fun['score_ok'] += 1
            if any(p['sym'] == sym for p in pos) or day_trades.get(d, 0) >= L['max_trades_per_day']:
                continue
            if ev is not None and variant in ('bot', 'veto_only'):
                a = ev.assess(sym)
                if a['veto']:
                    vetoed.append((r, a['veto']))
                    fun['vetoed'] += 1
                    continue
            price = D(r['entry_price'])
            gross = sum(D(str(p['entry'])) * p['qty'] for p in pos)
            eq = cash + gross
            try:
                plan = plan_entry(sym, price, price, eq, cash, cash, gross, len(pos), L)
            except NoSize:
                continue
            fun['affordable'] += 1
            cost_in = plan['price'] * plan['qty']
            cash -= cost_in
            pos.append(dict(sym=sym, qty=plan['qty'], entry=plan['price'], stop=plan['stop'], take=plan['take'], entry_day=d, age=0, score=score))
            day_trades[d] = day_trades.get(d, 0) + 1
            fun['entered'] += 1
        # 3) mark to market at close
        mv = D(0)
        for p in pos:
            b = bars.get(p['sym'], {}).get(d)
            mv += D(str(b['c'] if b else float(p['entry']))) * p['qty']
        equity_curve.append(float(cash + mv))
    open_pos = [dict(sym=p['sym'], qty=p['qty'], entry=float(p['entry'])) for p in pos]
    peak, mdd = START, 0.0
    for e in equity_curve:
        peak = max(peak, e)
        mdd = max(mdd, (peak - e) / peak * 100)
    n = len(trades)
    wins = [t for t in trades if t['pnl'] > 0]
    res = dict(variant=variant_name, start=START, end_equity=round(equity_curve[-1], 2) if equity_curve else START,
               return_pct=round((equity_curve[-1] / START - 1) * 100, 2) if equity_curve else 0.0, max_drawdown_pct=round(mdd, 2),
               funnel=fun, closed_trades=n, open_positions=open_pos, win_rate=round(len(wins) / n, 3) if n else None,
               avg_trade_pct=round(sum(t['ret_pct'] for t in trades) / n, 2) if n else None,
               realized_pnl=round(sum(t['pnl'] for t in trades), 2), trades=trades[-40:])
    # counterfactual: what the vetoed/blocked candidates went on to do (matured outcomes only)
    outs = []
    for r, why in vetoed:
        try:
            outs.append(float(r['bracket_5d']))
        except (TypeError, ValueError):
            pass
    res['gate'] = dict(candidates_stopped=len(vetoed), with_known_outcome=len(outs),
                       avg_outcome_if_taken_pct=round(sum(outs) / len(outs), 2) if outs else None,
                       verdict=('gate helped (stopped candidates averaged negative)' if outs and sum(outs) / len(outs) < 0 else
                                'gate cost money (stopped candidates averaged positive)' if outs else 'no stopped candidates with known outcomes'))
    return res


def run_window(rows, header, bars, start, end, variants=('bot', 'veto_only', 'no_gates', 'bot@1', 'bot@2')):
    events = {}
    for r in rows:
        events.setdefault(r['session'], []).append(r)
    spy = bars.get('SPY') or bars.get('AAPL') or {}
    cal = sorted(d for d in (spy or {}) if start <= d <= end) or sorted(d for d in events if start <= d <= end)
    pit = PIT(rows, header)
    out = {v: simulate(events, bars, cal, v, pit) for v in variants}
    return dict(start=start, end=end, sessions=len(cal), variants=out)


def _weekly_notes(home, d):
    """Half-size ramp status + stop study headline for the weekly self-review. Never raises."""
    parts = []
    try:
        from .fills import Fills
        from .sizing import ramp_scale, RAMP_TRADES
        fl = Fills(home + '/data/fills.sqlite3')
        tr = fl.trades()
        scale, why = ramp_scale(tr, 500)
        parts.append(f"Size ramp: {len(tr)} of {RAMP_TRADES} real trades closed; {why}.")
    except Exception as e:
        parts.append(f'Size ramp status unavailable ({type(e).__name__}).')
    try:
        import contextlib, io
        from . import stop_study
        with contextlib.redirect_stdout(io.StringIO()):
            stop_study.main()
        r = json.load(open(d + '/stop_study.json'))['windows']
        a, n = r['all_history'], r['last_90_days']
        cur = 'fixed 6% / 12% (current)'
        best = max((k for k in a if k != cur), key=lambda k: a[k]['return_pct'])
        parts.append(f"Stop study: current 6%/12% stop {a[cur]['return_pct']:+.2f}% all history, {n[cur]['return_pct']:+.2f}% last 90 days; best alternative ({best}) {a[best]['return_pct']:+.2f}% / {n[best]['return_pct']:+.2f}%. No change unless an alternative wins in both windows.")
    except Exception as e:
        parts.append(f'Stop study unavailable ({type(e).__name__}).')
    return ' '.join(parts)


def main():
    home = os.environ.get('PONDER_LIVE_HOME', os.path.expanduser('~/ponder-live'))
    d = home + '/data/research'
    path = d + '/events.csv'
    rows = load_events(path)
    header = list(rows[0].keys())
    bars = load_bars(d + '/bars')
    last = max(s for s in bars.get('SPY', bars.get('AAPL', {})))
    ld = date.fromisoformat(last)
    wins = {'last_week': (ld - timedelta(days=7), ld), 'last_2_weeks': (ld - timedelta(days=14), ld), 'last_90_days': (ld - timedelta(days=90), ld), 'all_history': (date(2025, 3, 1), ld)}
    res = dict(generated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), data_through=last, windows={},
               symbols_without_bars=sorted({r['symbol'] for r in rows if r['family'] in LIVE_LIKE and r['symbol'] not in bars})[:30],
               assumptions=__doc__.split('Assumptions (stated in the report): ')[1].split('\nVariants')[0].replace('\n', ' '))
    for k, (a, b) in wins.items():
        res['windows'][k] = run_window(rows, header, bars, a.isoformat(), b.isoformat())
    tmp = d + '/replay_latest.json.tmp'
    json.dump(res, open(tmp, 'w'), indent=1)
    os.replace(tmp, d + '/replay_latest.json')
    for k, w in res['windows'].items():
        for v, r in w['variants'].items():
            print(f"{k:13s} {v:10s} trades={r['closed_trades']:3d} ret={r['return_pct']:+6.2f}% win={r['win_rate']} avg={r['avg_trade_pct']} mdd={r['max_drawdown_pct']}% open={len(r['open_positions'])} gate={r['gate']['candidates_stopped']} funnel={r['funnel']}")
    entry = dict(at=res['generated_at'], data_through=last, **{k: {v: dict(ret=r['return_pct'], trades=r['closed_trades'], win=r['win_rate'], mdd=r['max_drawdown_pct'])
                 for v, r in w['variants'].items()} for k, w in res['windows'].items()})
    with open(d + '/learning_log.jsonl', 'a') as h:               # permanent record of how the bot's measured results evolve
        h.write(json.dumps(entry) + '\n')
    if 'notify' in sys.argv[1:]:
        from .notify import Notifier
        b, w = res['windows']['last_week']['variants']['bot'], res['windows']['last_90_days']['variants']
        txt = (f"Weekly self-review (data through {last}). Last week the bot's rules would have made {b['closed_trades']} trades "
               f"({b['return_pct']:+.2f}%); {b['funnel']['live_style_candidates']} live-style candidates, {b['funnel']['score_ok']} passed score floors, "
               f"{b['funnel']['affordable']} were affordable at $500. 90 days: bot {w['bot']['return_pct']:+.2f}% vs no gates {w['no_gates']['return_pct']:+.2f}%.")
        txt += ' ' + _weekly_notes(home, d)
        Notifier.from_env().send_now('Ponder weekly self-review', txt)
    return 0


if __name__ == '__main__':
    sys.exit(main())
