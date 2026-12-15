"""Fail-closed final entry checks for the paper-only candidate release."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import time

from daily_risk import check_daily_loss
from order_safety import require_paper_endpoint
from entry_interlock import require_entry_interlock


def timestamp(value):
    text = str(value).replace('Z', '+00:00')
    text = re.sub(r'(\d{2}:\d{2}:\d{2})\.(\d+)(?=[+-]\d{2}:\d{2}$|$)',
                  lambda match: match[1] + '.' + match[2][:6].ljust(6, '0'), text)
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError('Timestamp must include a timezone')
    return parsed.astimezone(timezone.utc)


def require_fresh(value, now, maximum_age, label):
    age = (now - timestamp(value)).total_seconds()
    if not -2 <= age <= maximum_age:
        raise ValueError(label + ' is stale or future-dated')


def entry_stop_requested(root):
    for path in (Path(root) / 'STOP_TRADING', Path.cwd() / 'STOP_TRADING', Path(root) / 'WATCHDOG_ENTRY_HOLD.json', Path(root) / 'SERVICE_ENTRY_HOLD.json'):
        try:
            path.lstat()
            return True
        except FileNotFoundError:
            pass
    return False


def require_entry_allowed(api, base_url, root, symbol, setup, planned_price,
                          daily_loss_limit, now=None):
    require_entry_interlock(root)
    root = Path(root)
    started = time.monotonic()
    require_paper_endpoint(base_url)
    if entry_stop_requested(root):
        raise ValueError('Entry stop is active')
    fixed_now = now
    def observed_now():
        return fixed_now if fixed_now is not None else datetime.now(timezone.utc)
    now = observed_now()
    if now.tzinfo is None:
        raise ValueError('Local validation clock must be timezone-aware')
    clock = api.get_clock()
    now = observed_now()
    require_fresh(clock.timestamp, now, 30, 'Broker clock')
    if clock.is_open is not True:
        raise ValueError('Market is not open')
    if (timestamp(clock.next_close)-now).total_seconds() < 600:
        raise ValueError('No new pilot entries within ten minutes of session close')
    account = api.get_account()
    if getattr(account, 'trading_blocked', None) is not False or str(getattr(account, 'status', '')).upper() != 'ACTIVE':
        raise ValueError('Broker account is blocked or its status is unknown')
    state = check_daily_loss(account.equity, account.last_equity, clock.timestamp,
                             daily_loss_limit, root / 'daily_risk_state.json')
    if state['halted']:
        raise ValueError('Daily-loss entry halt is active')
    event = json.loads((root / 'paper_switch_data' / 'latest.json').read_text())
    now = observed_now()
    decision = event['decision']
    if decision.get('selected') != setup or symbol not in decision.get('allowed_symbols', []):
        raise ValueError('Latest router decision does not allow this entry')
    require_fresh(event['context']['now'], now, 900, 'Router decision')
    require_fresh(event['scanner_source_timestamp'], now, 900, 'Router scanner source')
    feed = json.loads((root / 'static' / 'research' / 'market_intelligence_latest.json').read_text())
    require_fresh(feed['updated_at'], now, 900, 'Current scanner feed')
    trade = api.get_latest_trade(symbol)
    now = observed_now()
    require_fresh(trade.timestamp, now, 60, 'Sizing trade')
    price = float(trade.price)
    planned_price = float(planned_price)
    if not all(math.isfinite(value) and value > 0 for value in (price, planned_price)):
        raise ValueError('Invalid entry price')
    if abs(price / planned_price - 1) > .005:
        raise ValueError('Entry price moved beyond the 0.5% paper validation tolerance')
    if api.list_orders(status='open', limit=500):
        raise ValueError('Pending orders require reconciliation')
    if any(position.symbol == symbol for position in api.list_positions()):
        raise ValueError('Position appeared during entry validation')
    final_clock = api.get_clock()
    final_account = api.get_account()
    now = observed_now()
    require_fresh(final_clock.timestamp, now, 30, 'Final broker clock')
    if final_clock.is_open is not True:
        raise ValueError('Market closed during entry validation')
    if (timestamp(final_clock.next_close)-now).total_seconds() < 600:
        raise ValueError('Session close is too near for a new pilot entry')
    if getattr(final_account, 'trading_blocked', None) is not False or str(getattr(final_account, 'status', '')).upper() != 'ACTIVE':
        raise ValueError('Final account eligibility is blocked or unknown')
    state = check_daily_loss(final_account.equity, final_account.last_equity,
                             final_clock.timestamp, daily_loss_limit, root / 'daily_risk_state.json')
    if state['halted']:
        raise ValueError('Daily-loss entry halt activated during validation')
    require_fresh(trade.timestamp, now, 60, 'Final sizing trade')
    require_fresh(event['context']['now'], now, 900, 'Final router decision')
    require_fresh(event['scanner_source_timestamp'], now, 900, 'Final router scanner source')
    require_fresh(feed['updated_at'], now, 900, 'Final scanner feed')
    if time.monotonic() - started > 15:
        raise ValueError('Entry validation took too long; obtain fresh inputs')
    if entry_stop_requested(root):
        raise ValueError('Entry stop activated during validation')
    remaining = min(2, 30 - (now - timestamp(final_clock.timestamp)).total_seconds(),
                    60 - (now - timestamp(trade.timestamp)).total_seconds(),
                    900 - (now - timestamp(event['context']['now'])).total_seconds(),
                    900 - (now - timestamp(feed['updated_at'])).total_seconds(),
                    900 - (now - timestamp(event['scanner_source_timestamp'])).total_seconds())
    if remaining <= 0:
        raise ValueError('Entry approval expired; refresh inputs')
    return {'validated_at': now.isoformat(), 'trade_price': price, 'daily_loss': state['last_loss_fraction'],
            'submit_deadline_monotonic': time.monotonic() + remaining}


def require_approval_current(approval, root):
    require_entry_interlock(root)
    if time.monotonic() > approval['submit_deadline_monotonic']:
        raise ValueError('Entry approval expired before submission')
    if entry_stop_requested(root):
        raise ValueError('Entry stop activated before submission')


def require_exit_position_current(api, symbol, quantity):
    positions = [position for position in api.list_positions() if position.symbol == symbol]
    if len(positions) != 1:
        raise ValueError('Exit position is absent or ambiguous')
    current = float(positions[0].qty)
    quantity = float(quantity)
    if not all(math.isfinite(value) and value > 0 for value in (current, quantity)) or quantity > current:
        raise ValueError('Exit quantity no longer matches the current long position')
    if any(order.symbol == symbol for order in api.list_orders(status='open', limit=500)):
        raise ValueError('Exit symbol has a pending order')
