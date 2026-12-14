"""Small public operational observations; no prices, balances, keys or orders."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile


def publish(root, event, *, market_open=None, clock_timestamp=None, now=None):
    if event not in {'cycle_started', 'cycle_finished', 'cycle_error', 'market_clock'}:
        raise ValueError('Unknown operational event')
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('Operational observation must have a timezone')
    stamp = now.astimezone(timezone.utc).isoformat()
    path = Path(root) / 'static' / 'research' / 'operations_health.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    state = {}
    if path.exists():
        if path.stat().st_size > 16384:
            raise ValueError('Unexpected operational status size')
        prior = json.loads(path.read_text())
        state = {key: prior[key] for key in ('last_success_at_utc', 'clock_observed_at_utc', 'market_open', 'broker_clock_at_utc') if key in prior}
    manual_entry_halt = (Path(root) / 'STOP_TRADING').exists()
    watchdog_entry_halt = (Path(root) / 'WATCHDOG_ENTRY_HOLD.json').exists()
    service_entry_halt = os.path.lexists(Path(root) / 'SERVICE_ENTRY_HOLD.json')
    state.update(schema=1, observed_at_utc=stamp, event=event,
                 manual_entry_halt=manual_entry_halt,
                 watchdog_entry_halt=watchdog_entry_halt,
                 service_entry_halt=service_entry_halt,
                 entry_halt_active=manual_entry_halt or watchdog_entry_halt or service_entry_halt)
    if event == 'cycle_finished':
        state['last_success_at_utc'] = stamp
    if event == 'market_clock':
        if type(market_open) is not bool or clock_timestamp is None:
            raise ValueError('Explicit broker market clock required')
        from entry_gate import timestamp
        clock = timestamp(clock_timestamp)
        if not -2 <= (now - clock).total_seconds() <= 30:
            raise ValueError('Broker market clock is stale or future-dated')
        state.update(clock_observed_at_utc=stamp, market_open=market_open, broker_clock_at_utc=clock.isoformat())
    descriptor, temporary = tempfile.mkstemp(prefix='.operations-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(state, stream, allow_nan=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o644)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return state


def publish_safely(root, event, **kwargs):
    try:
        publish(root, event, **kwargs)
        return True
    except (OSError, ValueError, TypeError):
        return False
