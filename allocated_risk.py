"""Persistent, unitized allocated-capital risk controls for a serialized caller.

No broker calls or orders. Inputs must come from reconciled allocated NAV and
verified cash-flow events at their valuation boundary, not whole-account equity.
Bootstrap is explicit and never happens during an entry check. Unknown, corrupt,
stale or reordered inputs fail closed. Halts latch across dates and deposits;
this module has no reset/release API. The caller must retain protective exits.
"""
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import json
import os
import re
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo
from process_lock import acquire

D = Decimal
LIMITS = {'daily': D('.02'), 'weekly': D('.05'), 'drawdown': D('.08')}


class RiskHeld(ValueError):
    pass


def number(value, positive=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise RiskHeld('Explicit decimal risk input required')
    if isinstance(value, str) and len(value) > 160:
        raise RiskHeld('Oversized risk input')
    try:
        n = D(value)
    except Exception:
        raise RiskHeld('Invalid risk input') from None
    if not n.is_finite() or abs(n) > D('1e9') or (positive and n <= 0):
        raise RiskHeld('Invalid risk input')
    if n and (abs(n) < D('1e-12') or len(n.as_tuple().digits) > 100):
        raise RiskHeld('Risk input precision out of bounds')
    return n


def instant(value):
    try:
        stamp = str(value).replace('Z', '+00:00')
        stamp = re.sub(r'(\d{2}:\d{2}:\d{2})\.(\d+)(?=[+-]\d{2}:\d{2}$)',
                       lambda match: match[1] + '.' + match[2][:6].ljust(6, '0'), stamp)
        t = datetime.fromisoformat(stamp)
        if t.tzinfo is None or t.utcoffset() is None:
            raise ValueError()
        return t.astimezone(timezone.utc)
    except Exception:
        raise RiskHeld('Aware timestamp required') from None


def periods(t):
    d = t.astimezone(ZoneInfo('America/New_York')).date()
    iso = d.isocalendar()
    return d.isoformat(), f'{iso.year}-W{iso.week:02d}'


def save(path, state):
    fd, temporary = tempfile.mkstemp(prefix='.allocated-risk-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(state, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        if os.name != 'nt':
            directory = os.open(path.parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def initialize(path, nav, timestamp, *, verified_flat_opening=False, evidence_digest=None):
    """Operator bootstrap for a verified flat, explicitly allocated pilot only."""
    path, t, value = Path(path), instant(timestamp), number(nav, True)
    if verified_flat_opening is not True or value > 1000:
        raise RiskHeld('Verified opening allocation of at most 1000 required')
    with acquire(str(path) + '.lock'):
        if os.path.lexists(path):
            raise RiskHeld('Existing risk state cannot be replaced')
        day, week = periods(t)
        state = dict(schema=1, last_time=t.isoformat(), last_id='bootstrap',
            last_nav=str(value), last_flow='0', units=str(value), price='1',
            daily_base='1', weekly_base='1', high_water='1', day=day,
            week=week, halts=[], last_losses={'daily': '0', 'weekly': '0', 'drawdown': '0'})
        if evidence_digest is not None:
            if not isinstance(evidence_digest, str) or not re.fullmatch('[0-9a-f]{64}', evidence_digest):
                raise RiskHeld('Invalid activity evidence digest')
            state['activity_history_digest'] = evidence_digest
        save(path, state)
        return state


def observe(path, *, nav, external_flow, timestamp, snapshot_id,
            evidence_verified=False, now=None, evidence_digest=None):
    """Persist one reconciled observation. Duplicate IDs must match exactly.

    external_flow is the incremental allocated deposit/withdrawal included in
    nav, valued immediately at this boundary. An upstream adapter must prove
    cash-flow completeness and ordering. Deposits never count as gains.
    """
    if evidence_verified is not True:
        raise RiskHeld('Allocated NAV/cash-flow evidence is unverified')
    if not isinstance(snapshot_id, str) or not 1 <= len(snapshot_id) <= 128:
        raise RiskHeld('Stable bounded snapshot ID required')
    t, current = instant(timestamp), datetime.now(timezone.utc) if now is None else instant(now)
    if not -2 <= (current - t).total_seconds() <= 30:
        raise RiskHeld('Risk snapshot stale or future-dated')
    value, flow = number(nav, True), number(external_flow)
    if evidence_digest is not None and (not isinstance(evidence_digest, str) or not re.fullmatch('[0-9a-f]{64}', evidence_digest)):
        raise RiskHeld('Invalid activity evidence digest')
    path = Path(path)
    with acquire(str(path) + '.lock'):
        try:
            if path.is_symlink() or path.stat().st_size > 8192:
                raise ValueError()
            state = json.loads(path.read_text(encoding='utf-8'))
            if state['schema'] != 1 or not isinstance(state['halts'], list) or any(h not in LIMITS for h in state['halts']):
                raise ValueError()
            previous_time = instant(state['last_time'])
            if (state['day'], state['week']) != periods(previous_time):
                raise ValueError()
            units = number(state['units'], True)
            previous_price = number(state['price'], True)
            daily, weekly, peak = (number(state[k], True) for k in ('daily_base', 'weekly_base', 'high_water'))
            if peak < max(previous_price, daily, weekly) or len(state['halts']) != len(set(state['halts'])):
                raise ValueError()
        except (OSError, ValueError, KeyError, TypeError):
            raise RiskHeld('Risk state missing, invalid or corrupt; manual review required') from None
        if snapshot_id == state['last_id']:
            if t != previous_time or value != number(state['last_nav'], True) or flow != number(state['last_flow']) or (evidence_digest is not None and evidence_digest != state.get('activity_history_digest')):
                raise RiskHeld('Conflicting duplicate snapshot')
            return state
        if t <= previous_time:
            raise RiskHeld('Risk snapshots must advance in time')
        with localcontext() as ctx:
            ctx.prec = 80
            # Performance precedes this boundary's flow; subscriptions/redemptions
            # issue/remove units at that price, preserving drawdown and returns.
            price = (value - flow) / units
            if price <= 0:
                raise RiskHeld('Nonpositive pre-flow NAV')
            new_units = units + flow / price
            if new_units <= 0:
                raise RiskHeld('Allocation exhausted')
            day, week = periods(t)
            if day != state['day']:
                daily = previous_price
            if week != state['week']:
                weekly = previous_price
            peak = max(peak, price)
            losses = {'daily': max(D(0), (daily-price)/daily),
                      'weekly': max(D(0), (weekly-price)/weekly),
                      'drawdown': max(D(0), (peak-price)/peak)}
            halts = sorted(set(state['halts']) | {k for k in LIMITS if losses[k] >= LIMITS[k]})
            state.update(last_time=t.isoformat(), last_id=snapshot_id, last_nav=str(value),
                last_flow=str(flow), units=str(new_units), price=str(price), daily_base=str(daily),
                weekly_base=str(weekly), high_water=str(peak), day=day, week=week,
                halts=halts, last_losses={k: str(v) for k, v in losses.items()})
            if evidence_digest is not None:
                state['activity_history_digest'] = evidence_digest
            save(path, state)
            return state
