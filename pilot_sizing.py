"""Offline long-only sizing for the proposed 2026-12-02 pilot policy.

No imports from production, broker access, orders, or policy-file writes.
Money/rates accept Decimal, decimal strings, or integers; floats/bools are rejected.
Fees are a flat USD charge PER SIDE plus fee_bps PER SIDE on modeled fills.
Slippage is adverse bps PER SIDE. Minimum order uses reference-price notional.
This validates proposed entry sizing only, not portfolio halts or protective orders.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, localcontext

D = Decimal
RISK = D('0.005')
POSITION = D('0.20')
GROSS = D('0.50')
INITIAL_CAP = D('1000')


class SizingRejected(ValueError):
    """Invalid inputs or no size satisfying the draft constraints."""


def decimal_value(name, value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise SizingRejected(f'{name}: use a Decimal, decimal string, or integer')
    if (isinstance(value, str) and len(value) > 80) or (isinstance(value, int) and value.bit_length() > 64):
        raise SizingRejected(f'{name}: oversized numeric input')
    try:
        number = D(value)
    except (InvalidOperation, ValueError):
        raise SizingRejected(f'{name}: invalid decimal') from None
    if not number.is_finite() or number < 0 or (positive and number == 0):
        raise SizingRejected(f'{name}: expected a finite {"positive" if positive else "nonnegative"} number')
    # Bound arithmetic and precision rather than silently round extreme inputs.
    if number > D('1e12') or (number and number < D('1e-12')) or len(number.as_tuple().digits) > 24:
        raise SizingRejected(f'{name}: outside supported magnitude/precision')
    return number


@dataclass(frozen=True)
class PilotSize:
    quantity: Decimal
    budget_equity: Decimal
    risk_budget: Decimal
    reference_notional: Decimal
    modeled_entry_price: Decimal
    modeled_stop_fill: Decimal
    entry_fee: Decimal
    stop_exit_fee: Decimal
    entry_cash_required: Decimal
    modeled_round_trip_slippage: Decimal
    planned_loss: Decimal
    resulting_position_notional: Decimal
    resulting_gross_notional: Decimal


def size_pilot(*, price, stop, equity, cash, buying_power, fractionable,
               minimum_order, fee_bps='0', slippage_bps='0', fee_per_side='0',
               allocated_capital='1000', existing_position_notional='0',
               existing_gross_notional='0', open_positions=0,
               fractional_increment='0.000001', max_planned_loss=None):
    """Return a conservative proposed size or raise SizingRejected.

    Budget equity = min(account equity, designated allocation, initial $1000 cap).
    Existing exposure must include this symbol and all allocated-portfolio positions.
    Position/gross limits use slipped entry notional; fees also consume cash and BP.
    Stop loss can exceed planned_loss because of gaps, fills, or unavailable exits.
    No funding above the cap is allocated by this function.
    """
    if type(fractionable) is not bool:
        raise SizingRejected('fractionable must be boolean')
    if type(open_positions) is not int or not 0 <= open_positions <= 3:
        raise SizingRejected('open_positions must be an integer from 0 to 3')
    values = locals().copy()
    positive = {'price', 'stop', 'equity', 'allocated_capital', 'fractional_increment'}
    names = ('price', 'stop', 'equity', 'cash', 'buying_power', 'minimum_order',
             'fee_bps', 'slippage_bps', 'fee_per_side', 'allocated_capital',
             'existing_position_notional', 'existing_gross_notional', 'fractional_increment')
    v = {n: decimal_value(n, values[n], positive=n in positive) for n in names}
    with localcontext() as ctx:
        ctx.prec = 80
        p, s = v['price'], v['stop']
        if s >= p:
            raise SizingRejected('long-only stop must be below reference price')
        if v['fee_bps'] >= 10000 or v['slippage_bps'] >= 10000:
            raise SizingRejected('fee/slippage bps must be below 10000')
        ep, eg = v['existing_position_notional'], v['existing_gross_notional']
        if ep > eg or (eg > 0 and open_positions == 0) or (eg == 0 and open_positions != 0):
            raise SizingRejected('inconsistent existing exposure/open_positions')
        if open_positions == 3 and ep == 0:
            raise SizingRejected('maximum three open positions')
        increment = v['fractional_increment'] if fractionable else D(1)
        if increment > 1:
            raise SizingRejected('fractional_increment must be at most one share')
        base = min(v['equity'], v['allocated_capital'], INITIAL_CAP)
        risk = base * RISK
        if max_planned_loss is not None:
            risk = min(risk, decimal_value('remaining loss budget', max_planned_loss, positive=True))
        rate, slip, flat = v['fee_bps'] / 10000, v['slippage_bps'] / 10000, v['fee_per_side']
        entry, exit_fill = p * (1 + slip), s * (1 - slip)
        unit_loss = entry - exit_fill + rate * (entry + exit_fill)
        unit_cash = entry * (1 + rate)
        position_room, gross_room = base * POSITION - ep, base * GROSS - eg
        limits = ((risk - 2 * flat) / unit_loss,
                  position_room / entry, gross_room / entry,
                  (v['cash'] - flat) / unit_cash,
                  (v['buying_power'] - flat) / unit_cash)
        q = (min(limits) / increment).to_integral_value(rounding=ROUND_FLOOR) * increment
        if q <= 0:
            raise SizingRejected('no affordable quantity within risk/exposure/cash/buying-power limits')
        if q * p < v['minimum_order']:
            raise SizingRejected('below minimum order after sizing constraints')
        entry_fee, exit_fee = q * entry * rate + flat, q * exit_fill * rate + flat
        cash_needed = q * entry + entry_fee
        loss = q * (entry - exit_fill) + entry_fee + exit_fee
        if (loss > risk or cash_needed > min(v['cash'], v['buying_power'])
                or ep + q * entry > base * POSITION or eg + q * entry > base * GROSS):
            raise SizingRejected('rounded quantity exceeds a sizing limit')
        return PilotSize(q, base, risk, q * p, entry, exit_fill, entry_fee,
                         exit_fee, cash_needed, q * ((entry - p) + (s - exit_fill)),
                         loss, ep + q * entry, eg + q * entry)


def legacy_allocation_check(equity, minimum_order='500', allocation='0.08'):
    """Demonstrate legacy minimum-order compatibility; no actual setting changes."""
    e = decimal_value('equity', equity, positive=True)
    m = decimal_value('minimum_order', minimum_order, positive=True)
    a = decimal_value('allocation', allocation, positive=True)
    if a > 1:
        raise SizingRejected('allocation must not exceed one')
    with localcontext() as ctx:
        ctx.prec = 80
        return {'order_budget': e * a, 'minimum_order': m, 'compatible': e * a >= m}


if __name__ == '__main__':
    for capital in ('500', '1000'):
        print(f'OFFLINE legacy compatibility at ${capital}: {legacy_allocation_check(capital)}')
    print('Planned stop risk is a model, not a guaranteed loss cap. No orders submitted.')
