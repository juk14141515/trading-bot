"""Opt-in PAPER recovery of one explicitly owned partial native BUY bracket.

recover_partial_bracket(api, root, parent, *, registry_path=None, now=None,
    paper_mode_verified=False, allow_recovery=False) returns status, urgent,
global_entry_hold and optional exit_client_order_id. Disabled means no I/O.
parent is exactly {client_order_id, broker_order_id, symbol}, proved against
root/order_intents.sqlite3. Registry defaults to root/managed_brackets.sqlite3;
pass the SAME durable registry used by managed_brackets if configured elsewhere.
Never delete/rotate these stores. No child cancellations, funding, or live use.

Cancellation uses the managed parent's durable attempt latch. Every response
holds until a later GET proves terminal state. Exits use submit_once with a
committed per-parent attempt latch as well as the shared sell intent: a crash
before reservation or a failed callback may require operator review, never an
automatic retry. Flat/terminal/children-closed/no-orders proof retires history.
The account must match the existing allocation baseline at each action guard;
the caller verifies paper endpoint/credentials and handles accounting before
and after. Flags are assertions, not endpoint authentication. Snapshot checks
and parent cancellation are NOT atomic with broker fills or external trades.
Configure API timeouts and disable transport write retries. No live clearance.
"""

import json
import sqlite3
from contextlib import closing
from decimal import Context, localcontext
from pathlib import Path

import managed_brackets as managed
from allocation_accounting import read_baseline, require_account_identity
from order_intents import OrderBlocked, OrderUncertain, submit_once
from process_lock import acquire


_CLOSED = frozenset({"canceled", "expired", "rejected"})
_OPEN = frozenset({"new", "accepted", "pending_new", "partially_filled", "pending_cancel",
                   "pending_replace", "accepted_for_bidding", "held", "stopped",
                   "suspended", "calculated", "done_for_day"})


class _Held(Exception):
    pass


def _hold(code):
    raise _Held(code)


def _clock(api, now, require_open=False):
    if not managed._fresh(now):
        _hold("HOLD_STALE_CLOCK")
    clock = api.get_clock()
    stamp = managed._time(managed._field(clock, "timestamp"))
    if not -2 <= (now - stamp).total_seconds() <= 30:
        _hold("HOLD_STALE_CLOCK")
    is_open = managed._field(clock, "is_open")
    if type(is_open) is not bool:
        _hold("HOLD_CLOCK_UNKNOWN")
    if require_open and not is_open:
        _hold("HOLD_MARKET_CLOSED")


def _ownership(root, parent):
    if not isinstance(parent, dict) or set(parent) != {"client_order_id", "broker_order_id", "symbol"}:
        _hold("HOLD_PARENT_IDENTITY")
    identity = managed._identity(*(parent[key] for key in ("client_order_id", "broker_order_id", "symbol")))
    path = root / "order_intents.sqlite3"
    if path.is_symlink():
        _hold("HOLD_STORAGE")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM order_intents WHERE client_order_id=?", (identity[0],)).fetchone()
    if (row is None or tuple(row[key] for key in ("client_order_id", "broker_order_id", "symbol")) != identity
            or row["side"] != "buy" or row["released"] not in (0, 1)
            or not isinstance(row["request_json"], str) or len(row["request_json"]) > 16384):
        _hold("HOLD_PARENT_IDENTITY")
    fields = json.loads(row["request_json"])
    if not isinstance(fields, dict) or fields.get("order_class") != "bracket":
        _hold("HOLD_PARENT_IDENTITY")
    return managed._decimal(fields.get("qty"), positive=True)


def _account(api, root, expected=None):
    baseline = read_baseline(root / "allocation_baseline.json")
    require_account_identity(root, api.get_account())
    digest = baseline["account_hash"]
    if expected is not None and digest != expected:
        _hold("HOLD_ACCOUNT_IDENTITY")
    return digest


def _get_parent(api, root, parent):
    requested = _ownership(root, parent)
    order = api.get_order(parent["broker_order_id"], nested=True)
    try:
        status, qty, filled = managed._parent(order, parent)
    except Exception:
        _hold("HOLD_PARENT_IDENTITY")
    if qty != requested or (status == "filled" and filled != qty):
        _hold("HOLD_PARENT_IDENTITY")
    if (isinstance(order, dict) and "legs" not in order) or (not isinstance(order, dict) and not hasattr(order, "legs")):
        _hold("HOLD_CHILDREN_UNKNOWN")
    return order, status, qty, filled


def _position(api, symbol, filled):
    quantities = managed._positions(api.list_positions())
    qty = quantities.get(symbol, 0)
    if qty < 0 or qty > filled:
        _hold("HOLD_FOREIGN_POSITION")
    return qty


def _orders_clear(api, symbol):
    orders = api.list_orders(status="open", limit=500)
    if not isinstance(orders, (list, tuple)) or len(orders) >= 500:
        _hold("HOLD_OPEN_ORDERS_INCOMPLETE")
    seen = set()
    for order in orders:
        identifier = managed._identifier(managed._field(order, "id"))
        name = managed._identifier(managed._field(order, "symbol"), 32)
        status = managed._field(order, "status")
        if (identifier in seen or name != name.upper() or managed._field(order, "side") not in ("buy", "sell")
                or not isinstance(status, str) or status not in _OPEN):
            _hold("HOLD_OPEN_ORDERS_INCOMPLETE")
        seen.add(identifier)
        if name == symbol:
            _hold("HOLD_OPEN_SYMBOL_ORDER")


def _bind(registry, parent, account_hash):
    managed.register_parent(registry, **parent)
    with closing(managed._connect(registry, "rw")) as conn:
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS partial_bracket_recoveries (
            client_order_id TEXT PRIMARY KEY, broker_order_id TEXT NOT NULL UNIQUE,
            symbol TEXT NOT NULL, account_hash TEXT NOT NULL,
            exit_attempted INTEGER NOT NULL DEFAULT 0 CHECK(exit_attempted IN (0,1)),
            reserved_qty TEXT)""")
        identity = tuple(parent[key] for key in ("client_order_id", "broker_order_id", "symbol"))
        conn.execute("""INSERT OR IGNORE INTO partial_bracket_recoveries
            (client_order_id,broker_order_id,symbol,account_hash) VALUES (?,?,?,?)""", (*identity, account_hash))
        row = conn.execute("SELECT * FROM partial_bracket_recoveries WHERE client_order_id=?", (identity[0],)).fetchone()
        if (row is None or tuple(row[key] for key in ("client_order_id", "broker_order_id", "symbol")) != identity
                or row["account_hash"] != account_hash or row["exit_attempted"] not in (0, 1)):
            _hold("HOLD_RECOVERY_IDENTITY")
        parent_row = conn.execute("SELECT * FROM managed_bracket_parents WHERE client_order_id=?", (identity[0],)).fetchone()
        conn.execute("COMMIT")
    return dict(row), dict(parent_row)


def _claim_exit(registry, parent, account_hash, qty):
    with closing(managed._connect(registry, "rw")) as conn:
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        count = conn.execute("""UPDATE partial_bracket_recoveries SET exit_attempted=1,reserved_qty=?
            WHERE client_order_id=? AND broker_order_id=? AND symbol=? AND account_hash=? AND exit_attempted=0""",
            (str(qty), parent["client_order_id"], parent["broker_order_id"], parent["symbol"], account_hash)).rowcount
        conn.execute("COMMIT")
    return count == 1


def _exit_snapshot(api, root, parent, account_hash, now, reserved=None):
    _clock(api, now, require_open=reserved is not None)
    _account(api, root, account_hash)
    order, status, total, filled = _get_parent(api, root, parent)
    if status not in _CLOSED and (reserved is not None or status != "filled"):
        _hold("HOLD_PARENT_NOT_TERMINAL")
    if not managed._closed_children(order, parent):
        _hold("HOLD_CHILDREN_NOT_TERMINAL")
    qty = _position(api, parent["symbol"], filled)
    _orders_clear(api, parent["symbol"])
    if status == "filled" and qty != 0:
        _hold("HOLD_FILLED_PARENT_USE_NATIVE_PROTECTION")
    if reserved is not None and (qty == 0 or qty != reserved or not 0 < filled < total):
        _hold("HOLD_RESERVED_POSITION_CHANGED")
    _clock(api, now, require_open=reserved is not None)
    return qty, filled, total


def _recover(api, root, parent, registry, now):
    _clock(api, now)
    account_hash = _account(api, root)
    order, status, total, filled = _get_parent(api, root, parent)
    position = _position(api, parent["symbol"], filled)
    if status in _CLOSED or (status == "filled" and position == 0):
        position, filled, total = _exit_snapshot(api, root, parent, account_hash, now)
        recovery, registration = _bind(registry, parent, account_hash)
        if position == 0:
            managed._retire(registry, parent)
            return {"status": "CLOSED", "urgent": False, "global_entry_hold": False}
        if registration["retired"]:
            _hold("HOLD_RETIRED_WITH_POSITION")
        if not 0 < filled < total:
            _hold("HOLD_NOT_PARTIAL")
        if recovery["exit_attempted"]:
            _hold("HOLD_EXIT_RESERVED")
        _clock(api, now, require_open=True)
        # The irreversible attempt latch precedes the shared durable intent.
        if not _claim_exit(registry, parent, account_hash, position):
            _hold("HOLD_EXIT_RESERVED")
        def before_submit():
            _exit_snapshot(api, root, parent, account_hash, now, reserved=position)
        try:
            result = submit_once(api, root / "order_intents.sqlite3", parent["symbol"], "sell",
                                 qty=str(position), type="market", time_in_force="day",
                                 before_submit=before_submit)
        except OrderBlocked:
            _hold("HOLD_EXIT_RESERVED")
        except OrderUncertain:
            _hold("HOLD_EXIT_UNCERTAIN")
        return {"status": "EXIT_SUBMITTED", "urgent": True, "global_entry_hold": True,
                "exit_client_order_id": managed._field(result, "client_order_id")}
    if status == "filled":
        _hold("HOLD_FILLED_PARENT_USE_NATIVE_PROTECTION")
    if not 0 < filled < total:
        _hold("HOLD_NOT_PARTIAL")
    _clock(api, now, require_open=True)
    _, registration = _bind(registry, parent, account_hash)
    if registration["retired"]:
        _hold("HOLD_RETIRED_WITH_POSITION")
    if registration["cancel_attempted"]:
        _hold("HOLD_CANCEL_PENDING")
    if status not in managed._ACTIVE_PARENT | {"partially_filled"}:
        _hold("HOLD_CANCEL_PENDING")
    # Racing fills are re-read, never extrapolated from the earlier snapshot.
    _account(api, root, account_hash)
    _, current_status, current_total, current_filled = _get_parent(api, root, parent)
    _position(api, parent["symbol"], current_filled)
    if (current_status not in managed._ACTIVE_PARENT | {"partially_filled"}
            or not 0 < current_filled < current_total):
        _hold("HOLD_PARENT_CHANGED")
    _clock(api, now, require_open=True)
    if not managed._claim_cancel(registry, parent):
        _hold("HOLD_CANCEL_PENDING")
    # A failure after the committed latch is still never retried.
    try:
        _clock(api, now, require_open=True)
        api.cancel_order(parent["broker_order_id"])
    except Exception:
        pass
    _hold("HOLD_CANCEL_UNCERTAIN")


def recover_partial_bracket(api, root, parent, *, registry_path=None, now=None,
                             paper_mode_verified=False, allow_recovery=False):
    """One-parent bounded recovery; all uncertainty holds, no raw errors returned."""
    result = {"status": "HOLD_RECOVERY_DISABLED", "urgent": True, "global_entry_hold": True}
    if paper_mode_verified is not True or allow_recovery is not True:
        return result
    try:
        with localcontext(Context(prec=80)):
            root = Path(root).resolve()
            now = managed._utc_now() if now is None else managed._time(now)
            registry = root / "managed_brackets.sqlite3" if registry_path is None else Path(registry_path).resolve()
            # Acquire before any irreversible attempt latch. Busy entry work
            # causes a later safe reevaluation, never consumes a recovery retry.
            try:
                handle=acquire(root/'.pilot-order-action.lock')
            except RuntimeError:
                result['status']='HOLD_ACTION_BUSY'
                return result
            with handle:
                return _recover(api, root, parent, registry, now)
    except _Held as exc:
        result["status"] = str(exc)
    except (sqlite3.Error, OSError):
        result["status"] = "HOLD_STORAGE_OR_TRANSPORT"
    except Exception:
        result["status"] = "HOLD_UNVERIFIED"
    return result
