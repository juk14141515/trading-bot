from decimal import Decimal as D, ROUND_DOWN


class NoSize(ValueError):
    pass


def plan_entry(symbol, signal_price, live_price, equity, cash, buying_power, gross, n_positions, limits):
    equity, cash, bp = D(str(equity)), D(str(cash)), D(str(buying_power))
    gross, live = D(str(gross)), D(str(live_price))
    if n_positions >= limits['max_positions']:
        raise NoSize('max positions reached')
    if abs(live / signal_price - 1) > limits['max_price_drift']:
        raise NoSize('price moved beyond tolerance')
    stop = (live * (1 - limits['stop_loss_pct'])).quantize(D('0.01'), ROUND_DOWN)
    take = (live * (1 + limits['take_profit_pct'])).quantize(D('0.01'), ROUND_DOWN)
    risk_per_share = live - stop
    if risk_per_share <= 0:
        raise NoSize('invalid stop')
    by_risk = (equity * limits['risk_per_trade_pct']) / risk_per_share
    by_pos = equity * limits['max_position_pct'] / live
    by_gross = (equity * limits['max_gross_pct'] - gross) / live
    by_cash = min(cash, bp) / live            # cash only: no margin use
    qty = int(min(by_risk, by_pos, by_gross, by_cash))
    if qty < 1 or qty * live < limits['min_order_dollars']:
        raise NoSize('whole-share size below minimum under all limits')
    return {'symbol': symbol, 'qty': qty, 'stop': stop, 'take': take, 'price': live,
            'planned_loss': risk_per_share * qty, 'dollars': live * qty}


RAMP_TRADES = 10
RAMP_SCALE = D("0.5")


def ramp_scale(closed_trades, equity):
    """Half size until RAMP_TRADES real closed round trips exist; then full size only if real results
    have held up (net P&L not worse than -2% of equity and mean return not below -1%). Returns (scale, reason)."""
    n = len(closed_trades)
    if n < RAMP_TRADES:
        return RAMP_SCALE, f"ramp: half size until {RAMP_TRADES} real closed trades ({n} so far)"
    pnl = sum(t["pnl"] for t in closed_trades)
    mean = sum(t["ret_pct"] for t in closed_trades) / n
    if pnl < -0.02 * float(equity) or mean < -1.0:
        return RAMP_SCALE, f"ramp held at half size: real results weak (P&L {pnl:.2f}, mean {mean:.2f}%)"
    return D(1), f"full size: {n} real trades, P&L {pnl:.2f}, mean {mean:.2f}%"
