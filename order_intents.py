"""Durable, fail-closed paper-order submission using only sqlite3 and stdlib.

submit_once returns a validated broker response ONLY for a newly submitted
intent, never a fill guarantee. Callers MUST inspect status before counting fills.
Known existing orders always raise OrderBlocked, exposing client_order_id,
broker_order_id, status and order attributes for reconciliation, not fill counts.
OrderBlocked means invalid input, changed reserved request, or unsafe release;
OrderUncertain means broker outcome/storage cannot be established. Neither is
permission to submit through another path. Never fall back to a direct POST.

All processes must share the same durable, local state_path. Do not delete or
rotate it, use ':memory:', or restore an older copy while trading. SQLite must
reside on storage supporting its locking and fsync semantics.

The first request's complete order_fields are reserved, with a generated stable
client_order_id. Repeated calls look up that ID; they never submit again, even
after terminal status. Partially filled orders remain reserved. External POSTs
are never retried here; disable retries in the supplied broker client's transport.

reconcile_and_release is a separate, explicit cycle-boundary operation. Stop
trading this symbol, refresh COMPLETE positions/open-order snapshots after the
order is terminal, then call it with the original client_order_id. Resume only
in a NEW decision cycle using refreshed data. Snapshot freshness/completeness
is the caller's responsibility; this module cannot prove either. This candidate
fails closed and is NOT unattended-live-ready: operator reconciliation and
release workflow remains unresolved. Sell release
requires a flat position, conservatively preventing repeated sales of a residual
position. There is intentionally no cancellation or force-release operation.
"""

import json
import sqlite3
import uuid
from contextlib import contextmanager
from decimal import Decimal


class OrderUncertain(RuntimeError):
    """Outcome cannot be established. Keep reservation and reconcile; do not POST."""


class OrderBlocked(RuntimeError):
    """Request or explicit release is unsafe. Do not POST through another path."""

    def __init__(self, message, *, client_order_id=None, broker_order_id=None,
                 status=None, order=None):
        super().__init__(message)
        self.client_order_id = client_order_id
        self.broker_order_id = broker_order_id
        self.status = status
        self.order = order


_TERMINAL = frozenset({"filled", "rejected", "canceled", "expired"})
_ACTIVE = frozenset({"new", "accepted", "pending_new", "partially_filled",
                     "pending_cancel", "pending_replace", "accepted_for_bidding",
                     "held", "stopped", "suspended", "calculated", "done_for_day"})


def _field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _key(symbol, side):
    if not isinstance(symbol, str) or not symbol.strip():
        raise OrderBlocked("A symbol is required")
    if not isinstance(side, str) or side.lower() not in {"buy", "sell"}:
        raise OrderBlocked("Side must be buy or sell")
    return symbol.strip().upper(), side.lower()


def _json_value(value):
    # Preserve exact financial strings, rather than converting through float.
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Nonfinite decimal")
        return str(value)
    raise TypeError("Order fields must be JSON values or finite Decimals")


def _request(fields):
    if "client_order_id" in fields:
        raise OrderBlocked("client_order_id is owned by the intent store")
    try:
        return json.dumps(fields, sort_keys=True, separators=(",", ":"),
                          allow_nan=False, default=_json_value)
    except (TypeError, ValueError) as exc:
        raise OrderBlocked("Order fields cannot be durably reserved") from exc


@contextmanager
def _db(state_path):
    conn = None
    try:
        if not state_path or str(state_path) == ":memory:":
            raise OrderBlocked("A durable database file is required")
        conn = sqlite3.connect(str(state_path), timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS order_intents (
            client_order_id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL, side TEXT NOT NULL,
            request_json TEXT NOT NULL, state TEXT NOT NULL,
            broker_order_id TEXT, released INTEGER NOT NULL DEFAULT 0
        )""")
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS active_order_intent
            ON order_intents(symbol, side) WHERE released = 0""")
        yield conn
        conn.execute("COMMIT")
    except (sqlite3.Error, OSError) as exc:
        raise OrderUncertain("Intent storage unavailable; no permission to submit") from exc
    finally:
        if conn is not None:
            try:
                conn.close()  # Rolls back any failed/uncommitted transaction.
            except (sqlite3.Error, OSError) as exc:
                raise OrderUncertain("Intent storage close failed; stop this cycle") from exc


def _active(conn, symbol, side):
    return conn.execute("""SELECT * FROM order_intents
        WHERE symbol=? AND side=? AND released=0""", (symbol, side)).fetchone()


def _validate(order, intent):
    try:
        broker_id = _field(order, "id")
        if not isinstance(broker_id, str) or not broker_id.strip():
            raise ValueError("Missing broker order id")
        for name in ("client_order_id", "symbol", "side"):
            if _field(order, name) != intent[name]:
                raise ValueError("Broker response identity mismatch: " + name)
        if intent["broker_order_id"] and broker_id != intent["broker_order_id"]:
            raise ValueError("Broker order id changed")
        status = _field(order, "status")
        if status not in _TERMINAL | _ACTIVE:
            raise ValueError("Missing or unrecognized broker status")
        return broker_id, status
    except Exception as exc:
        raise OrderUncertain("Unverified broker order; reservation retained") from exc


def _record(state_path, intent, state, broker_id=None):
    with _db(state_path) as conn:
        current = conn.execute("SELECT broker_order_id FROM order_intents WHERE client_order_id=?",
                               (intent["client_order_id"],)).fetchone()
        if (broker_id and current and current["broker_order_id"]
                and current["broker_order_id"] != broker_id):
            raise OrderUncertain("Broker order id changed concurrently")
        result = conn.execute("""UPDATE order_intents SET state=?,
            broker_order_id=COALESCE(?, broker_order_id)
            WHERE client_order_id=? AND released=0""",
            (state, broker_id, intent["client_order_id"]))
        if result.rowcount != 1:
            raise OrderUncertain("Intent was released concurrently; stop this decision cycle")


def submit_once(api, state_path, symbol, side, *, intent_tag='paper', before_submit=None, **order_fields):
    """Return a new submission response, or block after GET of the original order.

    api supplies submit_order(**fields) and get_order_by_client_order_id(id).
    All economic fields (qty/notional/type/prices/time_in_force/etc.) are stored
    before POST and replayed from storage for that POST. Changed fields cannot
    replace an active intent. EVERY validated existing order raises OrderBlocked;
    lookup/validation failure raises OrderUncertain, including any broker 404.
    """
    symbol, side = _key(symbol, side)
    if intent_tag not in {'paper', 'ps1-tc', 'ps1-tp', 'ps1-base'}:
        raise OrderBlocked('Unknown paper attribution tag')
    if before_submit is not None and not callable(before_submit):
        raise OrderBlocked('Pre-submission check must be callable')
    request_json = _request(order_fields)
    with _db(state_path) as conn:
        intent = _active(conn, symbol, side)
        created = intent is None
        if created:
            client_id = intent_tag + '-' + uuid.uuid4().hex
            conn.execute("""INSERT INTO order_intents
                (client_order_id,symbol,side,request_json,state)
                VALUES (?,?,?,?, 'submitting')""",
                (client_id, symbol, side, request_json))
            intent = _active(conn, symbol, side)
        intent = dict(intent)
    # The transaction has committed before ANY external call, including POST.
    try:
        if created:
            fields = json.loads(intent["request_json"])
            if before_submit is not None:
                before_submit()
            order = api.submit_order(symbol=symbol, side=side,
                                     client_order_id=intent["client_order_id"], **fields)
        else:
            order = api.get_order_by_client_order_id(intent["client_order_id"])
        broker_id, status = _validate(order, intent)
    except BaseException as exc:
        # Also retain uncertainty on interrupts after a possible accepted POST.
        _record(state_path, intent, "uncertain")
        if not isinstance(exc, Exception):
            raise
        raise OrderUncertain("Broker outcome uncertain; original intent retained") from exc
    _record(state_path, intent, status, broker_id)
    if not created:
        message = "Existing order retained; not a new submission"
        if intent["request_json"] != request_json:
            message += "; active intent reserves different order fields"
        raise OrderBlocked(message, client_order_id=intent["client_order_id"],
                           broker_order_id=broker_id, status=status, order=order)
    return order


def _check_snapshots(symbol, side, positions, open_orders):
    if not isinstance(positions, (list, tuple)) or not isinstance(open_orders, (list, tuple)):
        raise OrderBlocked("Complete positions and open orders lists are required")
    for order in open_orders:
        order_symbol = _field(order, "symbol")
        if not isinstance(order_symbol, str) or not order_symbol:
            raise OrderBlocked("Open-order snapshot lacks a symbol")
        if order_symbol.upper() == symbol:
            raise OrderBlocked("Symbol still has an open order")
    seen = set()
    for position in positions:
        position_symbol = _field(position, "symbol")
        try:
            if not isinstance(position_symbol, str) or not position_symbol:
                raise ValueError("Missing symbol")
            position_symbol = position_symbol.upper()
            quantity = Decimal(str(_field(position, "qty")))
            if not quantity.is_finite() or position_symbol in seen:
                raise ValueError("Invalid or duplicate position")
            seen.add(position_symbol)
        except Exception as exc:
            raise OrderBlocked("Invalid positions snapshot") from exc
        if side == "sell" and position_symbol == symbol and quantity != 0:
            raise OrderBlocked("Sell release requires a flat reconciled position")


def reconcile_and_release(api, state_path, symbol, side, *, client_order_id,
                          positions, open_orders):
    """Explicitly release one terminal intent; return its validated broker order.

    Requires the exact reserved ID and complete, fresh snapshots (see module
    contract). Rejects unknown/nonterminal broker state and any same-symbol open
    order. Sell positions must be flat; buy positions may be nonzero. Never call
    within the stale decision cycle that submitted the order. Release is not
    idempotent: absent/replaced reservations raise OrderBlocked.
    """
    symbol, side = _key(symbol, side)
    with _db(state_path) as conn:
        intent = _active(conn, symbol, side)
        if intent is None or intent["client_order_id"] != client_order_id:
            raise OrderBlocked("No matching active intent to release")
        try:
            order = api.get_order_by_client_order_id(client_order_id)
            broker_id, status = _validate(order, intent)
        except Exception as exc:
            raise OrderUncertain("Cannot verify terminal order; reservation retained") from exc
        if status not in _TERMINAL:
            raise OrderBlocked("Order is still active")
        _check_snapshots(symbol, side, positions, open_orders)
        conn.execute("""UPDATE order_intents SET released=1,state=?,broker_order_id=?
            WHERE client_order_id=? AND released=0""", (status, broker_id, client_order_id))
    return order
