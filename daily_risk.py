import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

STATE_FILE = Path(__file__).resolve().parent / 'daily_risk_state.json'


def check_daily_loss(equity, previous_close_equity, timestamp, loss_limit, state_file=None):
    path = Path(state_file) if state_file is not None else STATE_FILE
    text = str(timestamp).replace('Z', '+00:00')
    text = re.sub(r'(\d{2}:\d{2}:\d{2})\.(\d+)(?=[+-]\d{2}:\d{2}$|$)',
                  lambda match: match[1] + '.' + match[2][:6].ljust(6, '0'), text)
    clock = datetime.fromisoformat(text)
    if clock.tzinfo is None:
        raise ValueError('Broker clock must include a timezone')
    session_date = clock.astimezone(ZoneInfo('America/New_York')).date().isoformat()
    equity = float(equity)
    baseline = float(previous_close_equity)
    if not all(math.isfinite(value) and value > 0 for value in (equity, baseline)):
        raise ValueError('Daily-loss account inputs are invalid')
    if not 0 < loss_limit < 1:
        raise ValueError('Invalid daily loss limit')
    state = json.loads(path.read_text()) if path.exists() else {}
    if state.get('session_date') != session_date:
        state = {'session_date': session_date, 'baseline_equity': baseline, 'halted': False}
    baseline = float(state['baseline_equity'])
    if not math.isfinite(baseline) or baseline <= 0 or not isinstance(state.get('halted'), bool):
        raise ValueError('Persisted daily risk state is invalid')
    loss = (baseline - equity) / baseline
    state['halted'] = state['halted'] or loss >= loss_limit
    state['last_loss_fraction'] = loss
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, sort_keys=True))
    os.replace(temporary, path)
    return state
