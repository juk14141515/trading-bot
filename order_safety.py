import math
import time
from urllib.parse import urlsplit


def require_paper_endpoint(base_url):
    if not isinstance(base_url, str) or base_url not in (
        "https://paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets/",
    ):
        raise ValueError("This release is restricted to the exact Alpaca paper endpoint.")


def positive_number(value, name):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f'Invalid {name}')
    return number


def build_buy_plan(symbol, price, shares, atr, account, positions, open_orders,
                   total_cap, single_cap, minimum_dollars, replacing_symbol=None):
    if open_orders:
        raise ValueError('Outstanding orders must reconcile before another entry.')
    if any(position.symbol == symbol for position in positions):
        raise ValueError(f'Already holding {symbol}')
    price = positive_number(price, 'price')
    atr = positive_number(atr, 'ATR')
    equity = positive_number(account.equity, 'equity')
    buying_power = positive_number(account.buying_power, 'buying power')
    requested_shares = positive_number(shares, 'position size')
    deployed = 0.0
    released = 0.0
    replacement_found = replacing_symbol is None
    for position in positions:
        value = abs(float(position.market_value))
        if not math.isfinite(value):
            raise ValueError('Invalid position market value')
        if position.symbol == replacing_symbol:
            if float(position.qty) <= 0:
                raise ValueError('Replacement must be an existing long position')
            released += value
            replacement_found = True
        else:
            deployed += value
    if not replacement_found:
        raise ValueError('Rotation source position is no longer present')
    dollars_available = min(equity * single_cap, equity * total_cap - deployed, buying_power + released)
    shares = min(int(requested_shares), math.floor(max(0, dollars_available) / price))
    dollars = math.floor(shares * price * 100) / 100
    if shares <= 0 or dollars < minimum_dollars:
        raise ValueError('Insufficient capacity for the minimum entry after all caps')
    return {'symbol': symbol, 'price': price, 'shares': shares, 'dollars': dollars, 'atr': atr}


def wait_for_full_close(api, order, symbol, timeout_seconds=10, poll_seconds=1):
    order_id = getattr(order, 'id', None)
    if not order_id:
        return False
    deadline = time.monotonic() + timeout_seconds
    while True:
        current = api.get_order(order_id)
        status = str(current.status).lower()
        if status in {'rejected', 'canceled', 'expired', 'suspended', 'done_for_day'}:
            return False
        if status == 'filled' and not any(position.symbol == symbol for position in api.list_positions()):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll_seconds)
