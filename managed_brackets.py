"""Bounded, explicitly owned PAPER bracket sidecar; no broker imports or sells.

register_parent(path, *, client_order_id, broker_order_id, symbol) records an
already verified parent in a dedicated durable SQLite registry. No discovery
from prefixes, positions or account-wide orders. Conflicting ownership is an
error. Exact repeated registration is idempotent and NEVER resets cancellation
or revives a retired parent. Verified terminal/flat parents become durable
tombstones: they remain registered but do not consume the active evaluation
limit or create same-symbol conflicts. Registry schema upgrades preserve every
old row and cancellation latch; legacy rows start nonretired.

evaluate_managed_brackets(api, registry_path, positions, *, now=None,
                          allow_cancel=False, paper_mode_verified=False)
GETs at most 10 registered parents via get_order(id, nested=True). positions
must be a fresh COMPLETE account list from the caller, not a symbol subset.
now must be aware and within 30 seconds of the local UTC clock. Caller must
verify a PAPER-only endpoint/credentials before explicitly passing BOTH flags
as True. This module cannot authenticate that assertion. Default evaluation
never cancels, but may migrate registry metadata and retire verified history.
No live cancellation is authorized by this contract.

Only an exact owned, active BUY bracket with zero fills, no symbol position,
and submission age >60 seconds can have its PARENT cancellation requested. A
second fresh parent GET rechecks it, then a committed cross-process attempt
latch precedes cancel_order(parent_id). Every cancel response is provisional:
return HOLD_CANCEL_UNCERTAIN, confirm through GET on a later evaluation, NEVER
retry even on exception, crash or re-registration. Disable cancellation retries
in the supplied API transport. There remains a broker-side fill/cancel race;
this is a paper validation candidate, not atomic conditional cancellation.

Partial parents ALWAYS return urgent HOLD_PARTIAL_NEEDS_PROTECTION. Filled
parents need exactly two distinct nested native SELL legs (stop/stop_limit and
limit), active status, matching symbol and remaining quantity equal to the
current long position. An explicit conflicting parent_order_id is foreign.
Nested membership is the native ownership link when the broker omits that
field. Unknown/extra/inactive legs, overcoverage and residual inventory hold;
the sidecar never repairs protection, POSTs orders, sells, or cancels children.
Even flat parents HOLD if children appear active, to expose possible oversells.
TERMINAL_FLAT is returned only after a fresh owned terminal parent GET, current
position quantity zero, no unresolved children, and committed retirement. A
retirement storage failure holds instead. Position freshness/completeness is
the caller's responsibility; retirement is not atomic with broker state changes.

Result: evaluated, deferred, global_entry_hold, error (fixed code or None),
results [{client_order_id, broker_order_id, symbol, status, urgent}]. Routine
errors never raise; preserve position protection elsewhere on every HOLD.
Input bounds: 10 evaluated parents, 1000 positions, bounded IDs/decimals. More
parents => deferred entry hold, not clearance. Configure API read timeouts.
Do not delete/rotate the registry or restore an old copy to retry cancellation.
"""

import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Context, Decimal, localcontext
from pathlib import Path


MAX_PARENTS = 10
MAX_POSITIONS = 1000
_ACTIVE_PARENT = frozenset({"new", "accepted", "pending_new", "accepted_for_bidding", "held"})
_ACTIVE_CHILD = frozenset({"new", "accepted", "partially_filled"})
_TERMINAL = frozenset({"filled", "canceled", "expired", "rejected"})


class RegistryError(RuntimeError):
    """Ownership could not be durably established; no action is authorized."""


def _utc_now():
    return datetime.now(timezone.utc)


def _field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _identifier(value, max_length=128):
    if (not isinstance(value, str) or not value or len(value) > max_length
            or not value.isascii() or any(ord(char) < 33 or ord(char) > 126 for char in value)):
        raise ValueError("Invalid identifier")
    return value


def _identity(client_id, broker_id, symbol):
    _identifier(client_id)
    _identifier(broker_id)
    _identifier(symbol, 32)
    if symbol != symbol.upper():
        raise ValueError("Uppercase symbol required")
    return client_id, broker_id, symbol


def _path(path):
    if not path or str(path) == ":memory:":
        raise ValueError("Durable registry required")
    return Path(path).resolve()


def _connect(path, mode):
    conn = sqlite3.connect(_path(path).as_uri() + "?mode=" + mode,
                           uri=True, timeout=1, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def _schema(conn):
    """Create/upgrade inside the caller's IMMEDIATE transaction, never reset rows."""
    conn.execute("""CREATE TABLE IF NOT EXISTS managed_bracket_parents (
        client_order_id TEXT PRIMARY KEY, broker_order_id TEXT NOT NULL UNIQUE,
        symbol TEXT NOT NULL, cancel_attempted INTEGER NOT NULL DEFAULT 0
        CHECK(cancel_attempted IN (0,1)), retired INTEGER NOT NULL DEFAULT 0
        CHECK(retired IN (0,1)))""")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(managed_bracket_parents)")}
    if not {"client_order_id", "broker_order_id", "symbol", "cancel_attempted"} <= columns:
        raise RegistryError("Invalid registry schema")
    if "retired" not in columns:
        conn.execute("""ALTER TABLE managed_bracket_parents ADD COLUMN
            retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1))""")
    conn.execute("CREATE INDEX IF NOT EXISTS managed_symbol ON managed_bracket_parents(symbol)")
    conn.execute("""CREATE INDEX IF NOT EXISTS managed_nonretired
        ON managed_bracket_parents(retired, symbol)""")


def register_parent(registry_path, *, client_order_id, broker_order_id, symbol):
    """Persist explicit verified ownership; return True if new, False if repeated.

    Caller must already have broker-confirmed identity, then register before
    sidecar evaluation. No broker calls occur here; errors raise RegistryError.
    """
    try:
        identity = _identity(client_order_id, broker_order_id, symbol)
        with closing(_connect(registry_path, "rwc")) as conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            _schema(conn)
            rows = conn.execute("""SELECT * FROM managed_bracket_parents
                WHERE client_order_id=? OR broker_order_id=?""", identity[:2]).fetchall()
            if rows:
                if len(rows) != 1 or tuple(rows[0][key] for key in
                        ("client_order_id", "broker_order_id", "symbol")) != identity:
                    raise RegistryError("Conflicting parent ownership")
                conn.execute("COMMIT")
                return False
            conn.execute("""INSERT INTO managed_bracket_parents
                (client_order_id,broker_order_id,symbol) VALUES (?,?,?)""", identity)
            conn.execute("COMMIT")
            return True
    except Exception as exc:
        raise RegistryError("Parent registration failed") from exc


def _load(registry_path):
    with closing(_connect(registry_path, "ro")) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(managed_bracket_parents)")}
        if not {"client_order_id", "broker_order_id", "symbol", "cancel_attempted"} <= columns:
            raise RegistryError("Invalid registry schema")
    if "retired" not in columns:
        with closing(_connect(registry_path, "rw")) as conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            _schema(conn)
            conn.execute("COMMIT")
    with closing(_connect(registry_path, "ro")) as conn:
        if conn.execute("""SELECT 1 FROM managed_bracket_parents
                WHERE retired IS NULL OR retired NOT IN (0,1) LIMIT 1""").fetchone():
            raise RegistryError("Invalid retirement state")
        rows = [dict(row) for row in conn.execute("""SELECT client_order_id,broker_order_id,
            symbol,cancel_attempted FROM managed_bracket_parents
            WHERE retired=0 ORDER BY rowid LIMIT ?""",
            (MAX_PARENTS + 1,))]
        # Count all symbols, including deferred parents, to catch overcoverage.
        symbols = [row["symbol"] for row in rows]
        placeholders = ",".join("?" for _ in symbols)
        duplicates = {row["symbol"] for row in conn.execute(
            "SELECT symbol FROM managed_bracket_parents WHERE retired=0 AND symbol IN (" + placeholders
            + ") GROUP BY symbol HAVING COUNT(*)>1", symbols)} if symbols else set()
    for row in rows:
        _identity(row["client_order_id"], row["broker_order_id"], row["symbol"])
        if row["cancel_attempted"] not in (0, 1):
            raise RegistryError("Invalid cancellation state")
    return rows, duplicates


def _claim_cancel(path, intent):
    with closing(_connect(path, "rw")) as conn:
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        changed = conn.execute("""UPDATE managed_bracket_parents SET cancel_attempted=1
            WHERE client_order_id=? AND broker_order_id=? AND symbol=?
            AND cancel_attempted=0 AND retired=0""",
            tuple(intent[key] for key in ("client_order_id", "broker_order_id", "symbol"))).rowcount
        conn.execute("COMMIT")
    return changed == 1


def _retire(path, intent):
    """Keep immutable ownership/cancellation history; concurrent retirement is OK."""
    with closing(_connect(path, "rw")) as conn:
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        identity = tuple(intent[key] for key in ("client_order_id", "broker_order_id", "symbol"))
        row = conn.execute("""SELECT retired FROM managed_bracket_parents
            WHERE client_order_id=? AND broker_order_id=? AND symbol=?""", identity).fetchone()
        if row is None or row["retired"] not in (0, 1):
            raise RegistryError("Retirement identity unavailable")
        conn.execute("""UPDATE managed_bracket_parents SET retired=1
            WHERE client_order_id=? AND broker_order_id=? AND symbol=? AND retired=0""", identity)
        conn.execute("COMMIT")


def _decimal(value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("Exact decimal required")
    if isinstance(value, str) and len(value) > 64:
        raise ValueError("Oversized decimal")
    if isinstance(value, int) and value.bit_length() > 48:
        raise ValueError("Oversized decimal")
    number = Decimal(value)
    if (not number.is_finite() or len(number.as_tuple().digits) > 30
            or not -12 <= number.as_tuple().exponent <= 12 or number.adjusted() >= 12
            or number < 0 or (positive and number == 0)):
        raise ValueError("Invalid decimal")
    return number


def _time(value):
    if isinstance(value, str) and len(value) <= 48:
        text = value.replace("Z", "+00:00")
        text = re.sub(r"(\d{2}:\d{2}:\d{2})\.(\d+)(?=[+-]\d{2}:\d{2}$|$)",
                      lambda match: match[1] + "." + match[2][:6].ljust(6, "0"), text)
        value = datetime.fromisoformat(text)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Aware timestamp required")
    return value.astimezone(timezone.utc)


def _fresh(now):
    return abs((_utc_now() - now).total_seconds()) <= 30


def _positions(positions):
    if not isinstance(positions, (list, tuple)) or len(positions) > MAX_POSITIONS:
        raise ValueError("Complete bounded positions required")
    result = {}
    for position in positions:
        symbol = _identifier(_field(position, "symbol"), 32)
        if symbol != symbol.upper() or symbol in result:
            raise ValueError("Invalid position symbol")
        raw = _field(position, "qty")
        # Shorts are retained as non-flat conflicts, never treated as absence.
        if isinstance(raw, (str, int, Decimal)) and not isinstance(raw, bool):
            if len(str(raw)) > 64:
                raise ValueError("Oversized quantity")
            number = Decimal(raw)
            sign = -1 if number < 0 else 1
            result[symbol] = _decimal(str(number.copy_abs())) * sign
        else:
            raise ValueError("Invalid quantity")
    return result


def _parent(order, intent):
    for field, key in (("id", "broker_order_id"), ("client_order_id", "client_order_id"),
                       ("symbol", "symbol")):
        if _field(order, field) != intent[key]:
            raise ValueError("Parent ownership mismatch")
    if _field(order, "side") != "buy" or _field(order, "order_class") != "bracket":
        raise ValueError("Not an owned BUY bracket")
    qty = _decimal(_field(order, "qty"), positive=True)
    filled = _decimal(_field(order, "filled_qty"))
    if filled > qty:
        raise ValueError("Overfilled parent")
    status = _field(order, "status")
    if not isinstance(status, str) or status not in _ACTIVE_PARENT | _TERMINAL | {
            "partially_filled", "pending_cancel", "pending_replace"}:
        raise ValueError("Unknown parent state")
    return status, qty, filled


def _protected(order, intent, position):
    legs = _field(order, "legs")
    if not isinstance(legs, (list, tuple)) or len(legs) != 2:
        return False
    seen = set()
    roles = {}
    for leg in legs:
        child_id = _identifier(_field(leg, "id"))
        parent_link = _field(leg, "parent_order_id")
        if (child_id == intent["broker_order_id"] or child_id in seen
                or _field(leg, "symbol") != intent["symbol"] or _field(leg, "side") != "sell"
                or (parent_link is not None and parent_link != intent["broker_order_id"])
                or _field(leg, "status") not in _ACTIVE_CHILD):
            return False
        seen.add(child_id)
        kind = _field(leg, "type")
        role = "stop" if kind in ("stop", "stop_limit") else "profit" if kind == "limit" else None
        if role is None or role in roles:
            return False
        qty = _decimal(_field(leg, "qty"), positive=True)
        filled = _decimal(_field(leg, "filled_qty"))
        if filled > qty or qty - filled != position:
            return False
        if role == "stop":
            roles[role] = _decimal(_field(leg, "stop_price"), positive=True)
            if kind == "stop_limit":
                _decimal(_field(leg, "limit_price"), positive=True)
        else:
            roles[role] = _decimal(_field(leg, "limit_price"), positive=True)
    return set(roles) == {"stop", "profit"} and roles["stop"] < roles["profit"]


def _closed_children(order, intent):
    legs = _field(order, "legs")
    if legs is None:
        return True
    if not isinstance(legs, (list, tuple)) or len(legs) > 2:
        return False
    seen = set()
    for leg in legs:
        child_id = _identifier(_field(leg, "id"))
        parent_link = _field(leg, "parent_order_id")
        if (child_id == intent["broker_order_id"] or child_id in seen
                or _field(leg, "symbol") != intent["symbol"] or _field(leg, "side") != "sell"
                or (parent_link is not None and parent_link != intent["broker_order_id"])
                or _field(leg, "status") not in _TERMINAL):
            return False
        seen.add(child_id)
    return True


def _status(api, path, intent, position, now, allow_cancel, paper_mode_verified,
            duplicate_symbol=False):
    order = api.get_order(intent["broker_order_id"], nested=True)
    try:
        status, qty, filled = _parent(order, intent)
    except Exception:
        return "HOLD_IDENTITY_OR_PARENT_STATE", True
    if status == "filled" and filled != qty:
        return "HOLD_PARENT_STATE", True
    if position == 0 and status in _TERMINAL:
        try:
            closed_children = _closed_children(order, intent)
        except Exception:
            closed_children = False
        if not closed_children:
            return "HOLD_FLAT_WITH_UNRESOLVED_CHILDREN", True
        if not _fresh(now):
            return "HOLD_STALE_EVALUATION", True
        try:
            _retire(path, intent)
        except Exception:
            return "HOLD_STORAGE_ERROR", True
        return "TERMINAL_FLAT", False
    if status == "partially_filled" or 0 < filled < qty:
        return "HOLD_PARTIAL_NEEDS_PROTECTION", True
    if duplicate_symbol:
        return "HOLD_MULTIPLE_PARENTS_SAME_SYMBOL", True
    if position < 0:
        return "HOLD_POSITION_NOT_LONG", True
    if status == "filled" and filled == qty:
        if position > filled:
            return "HOLD_POSITION_OWNERSHIP", True
        try:
            protected = _protected(order, intent, position)
        except Exception:
            protected = False
        return ("PROTECTED", False) if protected else ("HOLD_PROTECTION_INVALID", True)
    if status in _TERMINAL:
        return "HOLD_CLOSED_WITH_POSITION", True
    if filled != 0:
        return "HOLD_PARENT_STATE", True
    if position != 0:
        return "HOLD_POSITION_CONFLICT", True
    if intent["cancel_attempted"]:
        return "HOLD_CANCEL_ALREADY_ATTEMPTED", True
    if status not in _ACTIVE_PARENT:
        return "HOLD_PARENT_PENDING", False
    submitted = _time(_field(order, "submitted_at"))
    age = (now - submitted).total_seconds()
    if age < 0:
        return "HOLD_PARENT_TIME", False
    if age <= 60:
        return "HOLD_UNFILLED", False
    if not allow_cancel or not paper_mode_verified:
        return "HOLD_CANCEL_DISABLED", False
    # Recheck parent, including identity/fills, immediately before the durable
    # cancellation claim. Do not recurse or act on children in this recheck.
    current = api.get_order(intent["broker_order_id"], nested=True)
    try:
        current_status, current_qty, current_filled = _parent(current, intent)
    except Exception:
        return "HOLD_IDENTITY_OR_PARENT_STATE", True
    if current_status == "partially_filled" or 0 < current_filled < current_qty:
        return "HOLD_PARTIAL_NEEDS_PROTECTION", True
    if (current_status not in _ACTIVE_PARENT or current_filled != 0
            or current_qty != qty or _time(_field(current, "submitted_at")) != submitted):
        return "HOLD_PARENT_CHANGED", True
    if not _fresh(now):
        return "HOLD_STALE_EVALUATION", True
    try:
        claimed = _claim_cancel(path, intent)
    except Exception:
        return "HOLD_STORAGE_ERROR", True
    if not claimed:
        return "HOLD_CANCEL_ALREADY_ATTEMPTED", True
    if _fresh(now):
        try:
            api.cancel_order(intent["broker_order_id"])
        except Exception:
            pass  # Accepted-response-lost and NOT_FOUND are never retry rights.
    return "HOLD_CANCEL_UNCERTAIN", True


def _evaluate(api, registry_path, positions, *, now=None,
              allow_cancel=False, paper_mode_verified=False):
    result = {"evaluated": 0, "deferred": False, "global_entry_hold": False,
              "error": None, "results": []}
    try:
        now = _utc_now() if now is None else _time(now)
        if not _fresh(now):
            raise ValueError()
        if type(allow_cancel) is not bool or type(paper_mode_verified) is not bool:
            raise ValueError()
    except Exception:
        result.update(global_entry_hold=True, error="INVALID_NOW_OR_PERMISSIONS")
        return result
    try:
        positions = _positions(positions)
    except Exception:
        result.update(global_entry_hold=True, error="INVALID_POSITIONS")
        return result
    try:
        parents, duplicate_symbols = _load(registry_path)
    except Exception:
        result.update(global_entry_hold=True, error="REGISTRY_UNAVAILABLE")
        return result
    if len(parents) > MAX_PARENTS:
        result.update(deferred=True, global_entry_hold=True)
    for intent in parents[:MAX_PARENTS]:
        result["evaluated"] += 1
        if not _fresh(now):
            status, urgent = "HOLD_STALE_EVALUATION", True
        else:
            try:
                status, urgent = _status(api, registry_path, intent, positions.get(intent["symbol"], 0),
                                         now, allow_cancel, paper_mode_verified,
                                         duplicate_symbol=intent["symbol"] in duplicate_symbols)
            except Exception:
                status, urgent = "HOLD_BROKER_UNKNOWN", True
        result["results"].append({key: intent[key] for key in
                                   ("client_order_id", "broker_order_id", "symbol")}
                                  | {"status": status, "urgent": urgent})
        if status.startswith("HOLD"):
            result["global_entry_hold"] = True
    return result


def evaluate_managed_brackets(api, registry_path, positions, *, now=None,
                              allow_cancel=False, paper_mode_verified=False):
    """Evaluate owned parents only; default no broker writes, errors fail closed."""
    with localcontext(Context(prec=80)):
        return _evaluate(api, registry_path, positions, now=now,
                         allow_cancel=allow_cancel, paper_mode_verified=paper_mode_verified)
