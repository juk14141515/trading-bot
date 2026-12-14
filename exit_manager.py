import json
import math
import os
from pathlib import Path

STATE_FILE = Path(__file__).resolve().parent / 'trailing_state.json'
TRAILING_HIGH_WATER = {}
TRAILING_ENTRY_PRICE = {}
STATE_LOADED = False


def load_trailing_state():
    global STATE_LOADED
    if STATE_LOADED:
        return
    if STATE_FILE.exists():
        payload = json.loads(STATE_FILE.read_text())
        restored = {}
        for symbol, row in payload.items():
            entry, high = float(row['entry_price']), float(row['high_water'])
            if not math.isfinite(entry) or entry <= 0 or not math.isfinite(high):
                raise ValueError('Invalid persisted trailing state')
            restored[symbol] = (entry, high)
        for symbol, (entry, high) in restored.items():
            TRAILING_ENTRY_PRICE[symbol] = entry
            TRAILING_HIGH_WATER[symbol] = high
    STATE_LOADED = True


def save_trailing_state():
    payload = {symbol: {'entry_price': TRAILING_ENTRY_PRICE[symbol], 'high_water': high}
               for symbol, high in TRAILING_HIGH_WATER.items()}
    temporary = STATE_FILE.with_suffix('.tmp')
    temporary.write_text(json.dumps(payload, sort_keys=True))
    os.replace(temporary, STATE_FILE)


def reset_trailing_state(symbol):
    load_trailing_state()
    TRAILING_HIGH_WATER.pop(symbol, None)
    TRAILING_ENTRY_PRICE.pop(symbol, None)
    save_trailing_state()


def sync_trailing_positions(positions):
    load_trailing_state()
    active = {position.symbol: float(position.avg_entry_price) for position in positions}
    changed = False
    for symbol in list(TRAILING_HIGH_WATER):
        if symbol not in active or active[symbol] != TRAILING_ENTRY_PRICE.get(symbol):
            TRAILING_HIGH_WATER.pop(symbol, None)
            TRAILING_ENTRY_PRICE.pop(symbol, None)
            changed = True
    if changed:
        save_trailing_state()


def should_exit(position, get_trend):
    load_trailing_state()
    symbol = position.symbol
    entry = float(position.avg_entry_price)
    current = float(position.current_price)

    change = (current - entry) / entry
    if TRAILING_ENTRY_PRICE.get(symbol) != entry:
        TRAILING_HIGH_WATER.pop(symbol, None)
    TRAILING_ENTRY_PRICE[symbol] = entry

    # === 1. Trailing stop
    # Track each position's best unrealized gain while the bot process is running.
    # Once a position has been up at least 5%, exit if it gives back 2% or more.
    previous_high = TRAILING_HIGH_WATER.get(symbol, change)
    high_water = max(previous_high, change)
    TRAILING_HIGH_WATER[symbol] = high_water
    save_trailing_state()

    if high_water >= 0.05 and change <= high_water - 0.02:
        return True, "trailing stop"

    # === 2. Dead trade (give it time)
    if abs(change) < 0.01:
        return False, None  # DO NOT exit yet

    # === 3. Weak trend exit
    if get_trend(symbol) == "neutral" and change < -0.02:
        return True, "weak trend"

    # === 4. Slow loser (important)
    if change < -0.03:
        return True, "slow loser"

    return False, None
