"""Bounded paper-intent reconciliation at the START of a NEW trading cycle.

Call reconcile_cycle before taking decision snapshots, never after submit_once
in the same cycle. The caller owns that ordering and must serialize cycles;
``now`` is reporting metadata, not proof of a new cycle. Fetch fresh decision
snapshots AFTER this function returns. No submits, cancels, or POST retries.

api provides get_order_by_client_order_id(id), list_positions(), and
list_orders(status="open", limit=500) with the default flat (not nested) orders.
The latter two must return complete list/tuple snapshots; an order list reaching
the broker's 500-row cap is rejected rather than assumed complete. Configure
bounded read timeouts on api; this module bounds intent count, not network time.

Result: checked_at (UTC ISO timestamp), checked (0..20), deferred (bool),
global_entry_hold (bool), reason (global reason or None), and holds/released
lists of {symbol, side, status, reason}. No raw errors, request fields, account
data or credentials are returned. Holds retain their durable reservation.
global_entry_hold suppresses NEW entries only: continue protecting ALL existing
positions even on storage errors. A routine symbol hold is not a cycle failure.

The inventory connection is strictly read-only. Only the existing explicit
reconcile_and_release function writes releases, rechecking the original ID and
terminal state. Sell release requires flat positions; residual canceled/expired
sells need operator handling. An absent database does nothing and creates no
file. Unknown orders (including failed before_submit callbacks returning 404)
remain uncertain forever without broker proof; they are never auto-released.
"""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from order_intents import OrderBlocked, reconcile_and_release


MAX_INTENTS = 20
ORDER_LIMIT = 500
_TERMINAL = frozenset({"filled", "rejected", "canceled", "expired"})
_ACTIVE = frozenset({"new", "accepted", "pending_new", "partially_filled",
                     "pending_cancel", "pending_replace", "accepted_for_bidding",
                     "held", "stopped", "suspended", "calculated", "done_for_day"})


def _field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _active_intents(state_path):
    if not state_path or str(state_path) == ":memory:":
        raise ValueError("Durable database path required")
    path = Path(state_path).resolve()
    try:
        path.stat()
    except FileNotFoundError:
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        rows = conn.execute("""SELECT client_order_id, symbol, side, broker_order_id
            FROM order_intents WHERE released=0 ORDER BY rowid LIMIT ?""",
            (MAX_INTENTS + 1,)).fetchall()
        result = [dict(row) for row in rows]
    for row in result:
        if (not _text(row["client_order_id"]) or not _text(row["symbol"])
                or row["side"] not in {"buy", "sell"}
                or row["symbol"] != row["symbol"].strip().upper()
                or (row["broker_order_id"] is not None
                    and not _text(row["broker_order_id"]))):
            raise ValueError("Invalid stored intent")
    return result


def _verified_status(order, intent):
    if not _text(_field(order, "id")):
        return None
    for name in ("client_order_id", "symbol", "side"):
        if _field(order, name) != intent[name]:
            return None
    if intent["broker_order_id"] and _field(order, "id") != intent["broker_order_id"]:
        return None
    status = _field(order, "status")
    return status if isinstance(status, str) and status in _TERMINAL | _ACTIVE else None


def _snapshots_reason(symbol, side, positions, orders):
    if not isinstance(positions, (list, tuple)) or not isinstance(orders, (list, tuple)):
        return "invalid_snapshots"
    if len(orders) >= ORDER_LIMIT:
        return "open_orders_may_be_truncated"
    quantities = {}
    for position in positions:
        name = _field(position, "symbol")
        if not _text(name) or name != name.strip().upper() or name in quantities:
            return "invalid_snapshots"
        try:
            qty = Decimal(str(_field(position, "qty")))
        except Exception:
            return "invalid_snapshots"
        if not qty.is_finite():
            return "invalid_snapshots"
        quantities[name] = qty
    seen = set()
    symbol_open = False
    for order in orders:
        name, order_id = _field(order, "symbol"), _field(order, "id")
        status = _field(order, "status")
        if (not _text(name) or name != name.strip().upper() or not _text(order_id)
                or order_id in seen or _field(order, "side") not in {"buy", "sell"}
                or not isinstance(status, str) or status not in _ACTIVE):
            return "invalid_snapshots"
        seen.add(order_id)
        symbol_open |= name == symbol
    if symbol_open:
        return "symbol_has_open_order"
    if side == "sell" and quantities.get(symbol, Decimal(0)) != 0:
        return "residual_sell_operator_hold"
    return None


def _entry(intent, status, reason):
    return {"symbol": intent["symbol"], "side": intent["side"],
            "status": status, "reason": reason}


def reconcile_cycle(api, state_path, now=None):
    """Return structured holds/releases; routine uncertainty never raises.

    now optionally accepts an aware datetime or Unix seconds. Each invocation
    must start a distinct cycle. No caching or automatic same-cycle invocation.
    Fresh complete broker snapshots are obtained separately for each terminal
    candidate; the explicit release then performs its own final order lookup.
    Any failure of that release is retained; unclassified release/storage errors
    conservatively set global_entry_hold without stopping position protection.
    """
    result = {"checked_at": None, "checked": 0, "deferred": False,
              "global_entry_hold": False, "reason": None, "holds": [], "released": []}
    try:
        instant = datetime.now(timezone.utc) if now is None else now
        if not isinstance(instant, datetime):
            instant = datetime.fromtimestamp(instant, timezone.utc)
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("Aware cycle timestamp required")
        result["checked_at"] = instant.astimezone(timezone.utc).isoformat()
    except Exception:
        result.update(global_entry_hold=True, reason="invalid_cycle_time")
        return result
    try:
        rows = _active_intents(state_path)
    except Exception:
        result.update(global_entry_hold=True, reason="storage_error")
        return result
    if len(rows) > MAX_INTENTS:
        result.update(deferred=True, global_entry_hold=True, reason="intent_limit")
    for intent in rows[:MAX_INTENTS]:
        result["checked"] += 1
        status = None
        try:
            order = api.get_order_by_client_order_id(intent["client_order_id"])
            status = _verified_status(order, intent)
        except Exception:
            result["holds"].append(_entry(intent, None, "broker_order_unknown"))
            continue
        if status is None:
            result["holds"].append(_entry(intent, None, "unverified_order"))
            continue
        if status not in _TERMINAL:
            result["holds"].append(_entry(intent, status, "order_active"))
            continue
        try:
            positions = api.list_positions()
            orders = api.list_orders(status="open", limit=ORDER_LIMIT)
            reason = _snapshots_reason(intent["symbol"], intent["side"], positions, orders)
        except Exception:
            reason = "snapshots_unavailable"
        if reason:
            result["holds"].append(_entry(intent, status, reason))
            continue
        try:
            released = reconcile_and_release(
                api, state_path, intent["symbol"], intent["side"],
                client_order_id=intent["client_order_id"], positions=positions, open_orders=orders)
        except OrderBlocked:
            result["holds"].append(_entry(intent, status, "release_blocked"))
            continue
        except Exception:
            # Includes storage failure and final broker recheck uncertainty. No
            # entry is worth guessing; exits for other positions still proceed.
            result.update(global_entry_hold=True, reason="release_uncertain")
            result["holds"].append(_entry(intent, status, "release_uncertain"))
            continue
        result["released"].append(_entry(intent, _field(released, "status"), "released"))
    return result
