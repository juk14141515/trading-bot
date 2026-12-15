"""Paper candidate sizing adapter. Not a deployed or live-approved release."""
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
from pilot_sizing import SizingRejected, decimal_value, size_pilot
from entry_gate import require_approval_current
from allocation_accounting import require_current as require_allocated_current, remaining_loss_budget, require_account_identity


def build_pilot_plan(symbol, price, atr, account, positions, open_orders, asset,
                     replacing_symbol=None, *, allocated_capital='1000', whole_only=False,
                     stop_price=None, allocated_nav=None, max_planned_loss=None):
    # Do not sell an existing holding on the assumption that a replacement will
    # become affordable. Rotation needs its own fill-aware integration review.
    if replacing_symbol is not None:
        raise SizingRejected('Pilot rotation is disabled pending fill-aware validation')
    if not isinstance(symbol, str) or not symbol or symbol != symbol.strip().upper():
        raise SizingRejected('Invalid symbol')
    if not isinstance(positions, (list, tuple)) or not isinstance(open_orders, (list, tuple)):
        raise SizingRejected('Complete position/order snapshots required')
    if open_orders:
        raise SizingRejected('Outstanding orders must reconcile before entry')
    if len(positions) >= 3:
        raise SizingRejected('Maximum three positions')
    if (str(account.status) != 'ACTIVE' or account.trading_blocked is not False
            or account.account_blocked is not False):
        raise SizingRejected('Unverified or blocked account')
    if (asset.symbol != symbol or str(asset.status) != 'active'
            or asset.tradable is not True or type(asset.fractionable) is not bool):
        raise SizingRejected('Unverified asset eligibility')
    p = decimal_value('price', str(price), positive=True)
    a = decimal_value('ATR', str(atr), positive=True)
    stop = p - 2 * a if stop_price is None else decimal_value('stop price', str(stop_price), positive=True)
    if stop <= 0:
        raise SizingRejected('ATR stop is not positive')
    gross = Decimal(0)
    seen = set()
    for position in positions:
        if not isinstance(position.symbol, str) or position.symbol in seen or position.symbol == symbol:
            raise SizingRejected('Duplicate or already-held symbol')
        seen.add(position.symbol)
        decimal_value('long position quantity', str(position.qty), positive=True)
        gross += decimal_value('long market value', str(position.market_value), positive=True)
    equity = str(account.equity) if allocated_nav is None else min(decimal_value('account equity', str(account.equity), positive=True), decimal_value('allocated NAV', str(allocated_nav), positive=True))
    sized = size_pilot(price=p, stop=stop, equity=equity, cash=str(account.cash),
        buying_power=str(account.buying_power), fractionable=False if whole_only else asset.fractionable,
        minimum_order='1', allocated_capital=allocated_capital, existing_gross_notional=gross,
        open_positions=len(positions), slippage_bps='10', fee_bps='1', max_planned_loss=max_planned_loss)
    return {'symbol': symbol, 'price': float(p), 'atr': float(a),
            'shares': float(sized.quantity), 'quantity': str(sized.quantity),
            'dollars': float(sized.reference_notional),
            'planned_loss': str(sized.planned_loss), 'risk_budget': str(sized.risk_budget),
            'budget_equity': str(sized.budget_equity), 'modeled_stop': str(stop),
            'max_entry_price': str(sized.modeled_entry_price),
            'scope': 'paper candidate; modeled costs, not guaranteed loss protection'}


def build_protected_pilot_plan(symbol, price, atr, account, positions, open_orders, asset,
                               replacing_symbol=None, *, allocated_nav=None, max_planned_loss=None):
    """$500 whole-share native-bracket candidate; never silently drops protection.

    GTC exits survive session closure. Pending GTC entry expiry and broker-child
    reconciliation remain release prerequisites, so this candidate is NOT READY
    for unattended deployment. Fractional brackets were rejected by paper broker.
    """
    p = decimal_value('price', str(price), positive=True)
    a = decimal_value('ATR', str(atr), positive=True)
    if p < 1:
        raise SizingRejected('Pilot excludes sub-dollar securities')
    stop = (p - 2 * a).quantize(Decimal('.01'), rounding=ROUND_FLOOR)
    plan = build_pilot_plan(symbol, p, a, account, positions, open_orders, asset,
        replacing_symbol, allocated_capital='500', whole_only=True, stop_price=stop,
        allocated_nav=allocated_nav, max_planned_loss=max_planned_loss)
    limit = Decimal(plan['max_entry_price']).quantize(Decimal('.01'), rounding=ROUND_FLOOR)
    target = (p + 2 * (p-stop)).quantize(Decimal('.01'), rounding=ROUND_CEILING)
    if not 0 < stop < limit < target:
        raise SizingRejected('Invalid bracket prices')
    plan.update(order_class='bracket', stop_loss={'stop_price': str(stop)},
                take_profit={'limit_price': str(target)}, type='limit',
                limit_price=str(limit), time_in_force='gtc',
                requires_pending_entry_expiry=True)
    return plan


def require_pilot_submission_current(api, plan, approval, root):
    """Revalidate capacity using current broker snapshots, then approval deadline.

    Never upsize the reserved intent. Network latency invalidates the short
    approval deadline rather than extending it. Broker fills can still gap.
    """
    symbol = plan['symbol']
    protected = plan.get('order_class') == 'bracket'
    risk_state = None
    if protected:
        risk_state = require_allocated_current(root)
    latest = api.get_latest_trade(symbol).price
    current_account = api.get_account()
    if protected:
        require_account_identity(root, current_account)
    current = build_pilot_plan(symbol, latest,
        plan['atr'], current_account, api.list_positions(),
        api.list_orders(status='open', limit=500), api.get_asset(symbol),
        allocated_capital='500' if protected else '1000', whole_only=protected,
        stop_price=plan['stop_loss']['stop_price'] if protected else None,
        allocated_nav=risk_state['last_nav'] if protected else None,
        max_planned_loss=remaining_loss_budget(risk_state) if protected else None)
    if abs(Decimal(str(latest)) / Decimal(str(plan['price'])) - 1) > Decimal('.005'):
        raise SizingRejected('Price moved after approval')
    requested = decimal_value('reserved quantity', plan['quantity'], positive=True)
    if requested > Decimal(current['quantity']):
        raise SizingRejected('Capacity shrank after intent reservation; reconcile held intent')
    require_approval_current(approval, root)
    if protected:
        require_allocated_current(root)
