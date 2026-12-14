"""Pilot entry frequency from reconciled broker fills, never submission logs."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo
from allocated_risk import instant, number

MAX_TRADES_PER_DAY = 5
MAX_POSITION_PCT = .20
RISK_PER_TRADE_PCT = .005
MIN_SCORE_TO_TRADE = 68


def can_trade(symbol, score, state_file=None, now=None):
    try:
        if isinstance(score, bool) or not math.isfinite(float(score)) or score < MIN_SCORE_TO_TRADE:
            return False, 'scanner score below threshold or invalid'
        if not isinstance(symbol, str) or symbol != symbol.strip().upper() or not symbol:
            raise ValueError()
        path = Path(state_file) if state_file is not None else Path(__file__).resolve().parent / 'pilot_executions.json'
        if path.is_symlink() or path.stat().st_size > 2000000:
            raise ValueError()
        state = json.loads(path.read_text(encoding='utf-8'))
        current = datetime.now(timezone.utc) if now is None else instant(now)
        observed = instant(state['observed_at'])
        if state['schema'] != 1 or not -2 <= (current-observed).total_seconds() <= 30:
            raise ValueError()
        rows = state['executions']
        if not isinstance(rows, list) or len(rows) > 2000:
            raise ValueError()
        today = current.astimezone(ZoneInfo('America/New_York')).date()
        buys, symbols, seen = set(), set(), set()
        for row in rows:
            if not isinstance(row, dict) or row['id'] in seen or row['side'] not in ('buy', 'sell'):
                raise ValueError()
            seen.add(row['id'])
            if not all(isinstance(row[key], str) and 1 <= len(row[key]) <= 128 for key in ('id','order_id','symbol')):
                raise ValueError()
            number(str(row['qty']), True)
            number(str(row['price']), True)
            t = instant(row['transaction_time'])
            if t > observed:
                raise ValueError()
            if row['side'] == 'buy' and t.astimezone(ZoneInfo('America/New_York')).date() == today:
                buys.add(row['order_id'])
                symbols.add(row['symbol'])
        if len(buys) >= MAX_TRADES_PER_DAY:
            return False, 'max filled buy orders per day reached'
        if symbol in symbols:
            return False, 'symbol already has a filled buy today'
        return True, 'approved from reconciled broker execution counts'
    except Exception:
        return False, 'broker execution history is missing, stale or unverified'


def calculate_position_size(equity, price, volatility_pct):
    raise ValueError('Use the protected pilot sizing adapter with cash, exposure and stop-price checks')
