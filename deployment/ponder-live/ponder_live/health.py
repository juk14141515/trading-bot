"""One auditable 0-100 readiness number built from fixed, visible parameters.
Deterministic by design: no model is allowed to place or approve an order."""
from decimal import Decimal as D

GREEN, YELLOW, RED = 'GREEN', 'YELLOW', 'RED'


def _row(name, weight, score, detail, hard=False):
    return {'name': name, 'weight': weight, 'score': round(max(0.0, min(1.0, score)), 2), 'detail': detail, 'hard_red': hard}


def spy_change_pct(snap_spy):
    try:
        last = D(str(snap_spy['latestTrade']['p']))
        prev = D(str(snap_spy['prevDailyBar']['c']))
        return (last / prev - 1) * 100
    except Exception:
        return None


def compute(snap, spy, regime_score, feed_ok, recent_rejects, limits, cycle_age_s=0, positions_ok=True):
    k, L = snap['risk'], limits
    rows = []
    chg = spy_change_pct(spy) if spy else None
    if chg is None:
        rows.append(_row('Market stress (SPY today)', 20, 0.5, 'SPY move unavailable'))
    else:
        s = 1.0 if chg >= D('-0.75') else 0.6 if chg >= D('-1.5') else 0.2 if chg > L['spy_stress_pause_pct'] else 0.0
        rows.append(_row('Market stress (SPY today)', 20, s, f'SPY {chg:+.2f}% vs prior close', hard=chg <= L['spy_stress_pause_pct']))
    rs = regime_score
    rows.append(_row('Market regime score', 15, 1.0 if rs >= 55 else 0.7 if rs >= 45 else 0.4 if rs >= 35 else 0.0, f'regime score {rs:.0f}'))
    d_used = float(k['day_loss_pct'] / L['daily_loss_halt_pct'])
    rows.append(_row('Daily loss headroom', 15, 1 - d_used, f"{k['day_loss_pct']*100:.2f}% of {L['daily_loss_halt_pct']*100:.0f}% limit"))
    w_used = float(k.get('week_loss_pct', 0) / L['weekly_loss_halt_pct'])
    rows.append(_row('Weekly loss headroom', 10, 1 - w_used, f"{k.get('week_loss_pct', 0)*100:.2f}% of {L['weekly_loss_halt_pct']*100:.0f}% limit"))
    dd_used = float(k['drawdown_pct'] / L['drawdown_halt_pct'])
    rows.append(_row('Drawdown headroom', 10, 1 - dd_used, f"{k['drawdown_pct']*100:.2f}% of {L['drawdown_halt_pct']*100:.0f}% limit"))
    rows.append(_row('Positions protected', 15, 1.0 if positions_ok else 0.0, 'all stops exact' if positions_ok else 'coverage problem', hard=not positions_ok))
    rows.append(_row('Order reliability (2h)', 5, 1.0 if recent_rejects == 0 else 0.7 if recent_rejects == 1 else 0.3 if recent_rejects == 2 else 0.0, f'{recent_rejects} rejections'))
    rows.append(_row('Strategy feed fresh', 5, 1.0 if feed_ok else 0.3, 'fresh' if feed_ok else 'stale (entries wait)'))
    rows.append(_row('Engine loop alive', 5, 1.0 if cycle_age_s < 90 else 0.0, f'{int(cycle_age_s)}s since last cycle'))
    total_w = sum(r['weight'] for r in rows)
    score = round(sum(r['weight'] * r['score'] for r in rows) / total_w * 100)
    hard = [r['name'] for r in rows if r['hard_red']]
    level = RED if hard or score < L['health_red_below'] else YELLOW if score < L['health_yellow_below'] else GREEN
    return {'score': score, 'level': level, 'rows': rows, 'hard': hard, 'spy_change': None if chg is None else float(chg)}
