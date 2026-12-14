"""OFFLINE validation ledger: broker executions, FIFO long inventory, Decimal.

build_ledger(events, *, history_complete=False, opening_lots=(), currency='USD')
replays one account in one currency. It does not fetch/authenticate exports,
trade, persist state, value holdings, calculate returns, or grant live clearance.
An upstream adapter must verify broker provenance, pagination, stable execution
IDs, fees, and history coverage. source='broker'/confirmed=True are assertions,
not authentication. Never feed bot logs, order acknowledgments, cumulative
filled_qty, positions' average prices, or guessed execution IDs as executions.

Every record is a dict with source='broker', confirmed=True, currency, and an
aware ISO timestamp (or aware datetime). Fill: kind='fill', execution_id,
order_id, symbol, side='buy'/'sell', qty, price, fee (explicit zero or None when
unknown), optional integer sequence for same-timestamp broker ordering. Each
partial execution has its OWN ID and incremental qty. Cash: kind='deposit' or
'withdrawal', activity_id, amount. Cash flows are NEVER profit/loss.

Optional opening_lots are COMPLETE, broker-confirmed FIFO lots: lot_id, symbol,
qty, cost_basis (total remaining cost INCLUDING entry fees, or None), timestamp,
optional sequence, source, confirmed, currency. They must predate executions
for that symbol. No average-position-cost substitution is supported.
history_complete=True explicitly certifies a complete opening inventory (empty
means verified flat), all executions and fees through the export cutoff. The
safe default is incomplete history, with no claimed cost basis or sell P/L.

Result is a dict containing Decimal amounts (not JSON floats): history_status,
pnl_status, realized_pnl (None unless complete), known_realized_component,
fees (None if any execution fee unknown), known_fees, deposits, withdrawals,
net_deposits, positions, fills, issues, input_count, duplicate_count. The known
component is only the sum of provable FIFO matches, NEVER total account P/L.
Positions with unproven inventory report quantity/cost_basis=None and retain
observed_net_quantity for diagnosis. Shorts, corrections/busts, corporate
actions, dividends, transfers and multiple currencies are unsupported; reject
or declare incomplete upstream. All broker fees must be allocated upstream to
executions; standalone fee events are rejected rather than silently omitted.

At most 10,000 input events and 2,000 opening lots, bounded IDs/symbols/decimal
magnitudes/scales. Conflicting IDs or invalid input raise LedgerInputError;
there is no partial result. Exact-repeat dedup is within each full replay; replay
the FULL accumulated export on every call. FIFO fee/cost allocation uses an
isolated 80-digit Decimal context and carries division remainders to the final
slice; no cent rounding is applied. Equal timestamps need unique broker sequence
values per symbol or P/L for that symbol is withheld, never guessed.
"""

from collections import defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal, localcontext


MAX_EVENTS = 10_000
MAX_OPENING_LOTS = 2_000
ZERO = Decimal(0)


class LedgerInputError(ValueError):
    """Invalid/unsupported/conflicting input; no reliable ledger was produced."""


def _text(value, name, limit=128):
    if not isinstance(value, str) or not value or len(value) > limit or value != value.strip():
        raise LedgerInputError("Invalid " + name)
    if not value.isascii() or any(ord(char) < 33 or ord(char) > 126 for char in value):
        raise LedgerInputError("Invalid " + name)
    return value


def _amount(value, name, *, positive=False, unknown=False):
    if value is None and unknown:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise LedgerInputError("Decimal, integer or decimal string required for " + name)
    if isinstance(value, str) and len(value) > 80:
        raise LedgerInputError("Oversized " + name)
    if isinstance(value, int) and value.bit_length() > 64:
        raise LedgerInputError("Oversized " + name)
    try:
        number = Decimal(value)
    except Exception as exc:
        raise LedgerInputError("Invalid " + name) from exc
    if not number.is_finite():
        raise LedgerInputError("Nonfinite " + name)
    parts = number.as_tuple()
    if len(parts.digits) > 36 or not -12 <= parts.exponent <= 18 or number.adjusted() >= 18:
        raise LedgerInputError("Out-of-bounds " + name)
    if number < 0 or (positive and number == 0):
        raise LedgerInputError("Nonpositive/negative " + name)
    return number


def _timestamp(value):
    try:
        if isinstance(value, str):
            if len(value) > 48:
                raise ValueError()
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError()
        return value.astimezone(timezone.utc)
    except Exception as exc:
        raise LedgerInputError("Aware broker timestamp required") from exc


def _normalize(raw, currency, opening):
    if not isinstance(raw, dict) or len(raw) > 16:
        raise LedgerInputError("Bounded event dictionaries required")
    common = {"source", "confirmed", "currency", "timestamp"}
    kind = "opening" if opening else raw.get("kind")
    if not isinstance(kind, str) or kind not in {"opening", "fill", "deposit", "withdrawal"}:
        raise LedgerInputError("Unsupported event kind")
    if not opening and kind == "opening":
        raise LedgerInputError("Opening lots must be supplied separately")
    allowed = common | ({"lot_id", "symbol", "qty", "cost_basis", "sequence"} if opening else
                        {"kind", "execution_id", "order_id", "symbol", "side", "qty", "price", "fee", "sequence"}
                        if kind == "fill" else {"kind", "activity_id", "amount"})
    if raw.keys() - allowed:
        raise LedgerInputError("Unsupported fields; use incremental execution records")
    if raw.get("source") != "broker" or raw.get("confirmed") is not True:
        raise LedgerInputError("Broker-confirmed records required")
    if raw.get("currency") != currency:
        raise LedgerInputError("Mixed or missing currency")
    item = {"kind": kind, "timestamp": _timestamp(raw.get("timestamp"))}
    id_field = "lot_id" if opening else "execution_id" if kind == "fill" else "activity_id"
    item["id"] = _text(raw.get(id_field), id_field)
    if kind in {"opening", "fill"}:
        symbol = _text(raw.get("symbol"), "symbol", 32)
        if symbol != symbol.upper():
            raise LedgerInputError("Uppercase symbol required")
        item["symbol"] = symbol
        item["qty"] = _amount(raw.get("qty"), "qty", positive=True)
        sequence = raw.get("sequence")
        if sequence is not None and (type(sequence) is not int or not 0 <= sequence < 2**63):
            raise LedgerInputError("Invalid broker sequence")
        item["sequence"] = sequence
        if opening:
            item["cost"] = _amount(raw.get("cost_basis"), "cost_basis", unknown=True)
        else:
            item["order_id"] = _text(raw.get("order_id"), "order_id")
            if raw.get("side") not in ("buy", "sell"):
                raise LedgerInputError("Unsupported execution side")
            item["side"] = raw["side"]
            item["price"] = _amount(raw.get("price"), "price", positive=True)
            item["fee"] = _amount(raw.get("fee"), "fee", unknown=True)
    else:
        item["amount"] = _amount(raw.get("amount"), "amount", positive=True)
    return item


def _read(records, limit, currency, opening=False):
    unique = {}
    count = duplicates = 0
    try:
        iterator = iter(records)
    except TypeError as exc:
        raise LedgerInputError("Iterable records required") from exc
    for raw in iterator:
        count += 1
        if count > limit:
            raise LedgerInputError("Input record limit exceeded")
        item = _normalize(raw, currency, opening)
        namespace = "cash" if item["kind"] in {"deposit", "withdrawal"} else item["kind"]
        key = (namespace, item["id"])
        if key in unique:
            if unique[key] != item:
                raise LedgerInputError("Conflicting stable record ID")
            duplicates += 1
        else:
            unique[key] = item
    return list(unique.values()), count, duplicates


def _sort_key(item):
    sequence = item.get("sequence")
    return item["timestamp"], sequence if sequence is not None else -1, item["id"]


def build_ledger(events, *, history_complete=False, opening_lots=(), currency="USD"):
    """Replay a bounded, normalized export; return an offline validation report.

    Invalid input raises LedgerInputError. Missing provenance/basis/fees never
    becomes zero cost. No I/O and no mutation of the caller's records.
    """
    if type(history_complete) is not bool:
        raise LedgerInputError("history_complete must be an explicit boolean")
    currency = _text(currency, "currency", 3)
    if len(currency) != 3 or not currency.isalpha() or currency != currency.upper():
        raise LedgerInputError("Three-letter currency required")
    items, count, duplicates = _read(events, MAX_EVENTS, currency)
    opening, opening_count, opening_duplicates = _read(opening_lots, MAX_OPENING_LOTS, currency, True)
    with localcontext() as ctx:
        ctx.prec = 80
        # Precision AND rounding/traps must not depend on the host process.
        from decimal import ROUND_HALF_EVEN
        ctx.rounding = ROUND_HALF_EVEN
        return _replay(items, opening, history_complete, currency, count + opening_count,
                       duplicates + opening_duplicates)


def _replay(items, opening, history_complete, currency, count, duplicates):
    issues = []
    fills = [item for item in items if item["kind"] == "fill"]
    symbols = {item["symbol"] for item in opening + fills}
    tainted = set() if history_complete else set(symbols)
    if not history_complete:
        issues.append({"code": "incomplete_history"})
    groups = defaultdict(list)
    for item in opening + fills:
        groups[(item["symbol"], item["timestamp"])].append(item)
    for (symbol, _), group in groups.items():
        sequences = [item["sequence"] for item in group]
        if len(group) > 1 and (None in sequences or len(set(sequences)) != len(sequences)):
            tainted.add(symbol)
            issues.append({"code": "ambiguous_execution_order", "symbol": symbol})
    by_symbol = defaultdict(list)
    for item in fills:
        by_symbol[item["symbol"]].append(item)
    for lot in opening:
        if any(fill["timestamp"] <= lot["timestamp"] for fill in by_symbol[lot["symbol"]]):
            raise LedgerInputError("Opening lots must predate that symbol's executions")
        if lot["cost"] is None:
            issues.append({"code": "unknown_opening_cost", "symbol": lot["symbol"]})
    balances = defaultdict(lambda: ZERO)
    for lot in opening:
        balances[lot["symbol"]] += lot["qty"]
    for fill in sorted(fills, key=_sort_key):
        symbol = fill["symbol"]
        balances[symbol] += fill["qty"] if fill["side"] == "buy" else -fill["qty"]
        if balances[symbol] < 0 and symbol not in tainted:
            # Missing earlier inventory can invalidate even PRIOR FIFO matches.
            tainted.add(symbol)
            issues.append({"code": "unexplained_inventory_or_short", "symbol": symbol})
    inventory = defaultdict(deque)
    for lot in sorted(opening, key=_sort_key):
        inventory[lot["symbol"]].append({"qty": lot["qty"], "cost": lot["cost"]})
    realized_component = known_fees = deposits = withdrawals = ZERO
    unknown_fees = False
    fill_results = []
    for item in sorted(items, key=_sort_key):
        if item["kind"] != "fill":
            if item["kind"] == "deposit":
                deposits += item["amount"]
            else:
                withdrawals += item["amount"]
            continue
        symbol, qty, fee = item["symbol"], item["qty"], item["fee"]
        if fee is None:
            unknown_fees = True
            issues.append({"code": "unknown_execution_fee", "execution_id": item["id"], "symbol": symbol})
        else:
            known_fees += fee
        entry = {"execution_id": item["id"], "order_id": item["order_id"], "symbol": symbol,
                 "side": item["side"], "qty": qty, "fee": fee, "realized_pnl": None,
                 "known_realized_component": ZERO, "matched_qty": ZERO, "unmatched_qty": ZERO}
        if item["side"] == "buy":
            cost = None if fee is None else qty * item["price"] + fee
            inventory[symbol].append({"qty": qty, "cost": cost})
        else:
            remaining, remaining_fee = qty, fee
            complete = symbol not in tainted and fee is not None
            component = ZERO
            while remaining and inventory[symbol]:
                lot = inventory[symbol][0]
                matched = min(remaining, lot["qty"])
                cost = (None if lot["cost"] is None else lot["cost"] if matched == lot["qty"]
                        else lot["cost"] * matched / lot["qty"])
                sell_fee = (None if remaining_fee is None else remaining_fee if matched == remaining
                            else remaining_fee * matched / remaining)
                if cost is None or sell_fee is None or symbol in tainted:
                    complete = False
                else:
                    component += matched * item["price"] - cost - sell_fee
                lot["qty"] -= matched
                if cost is not None:
                    lot["cost"] -= cost
                if sell_fee is not None:
                    remaining_fee -= sell_fee
                remaining -= matched
                if lot["qty"] == 0:
                    inventory[symbol].popleft()
            entry.update(matched_qty=qty - remaining, unmatched_qty=remaining,
                         known_realized_component=component,
                         realized_pnl=component if complete and remaining == 0 else None)
            realized_component += component
        fill_results.append(entry)
    positions = []
    for symbol in sorted(symbols):
        lots = inventory[symbol]
        known = symbol not in tainted and all(lot["cost"] is not None for lot in lots)
        positions.append({"symbol": symbol, "quantity": balances[symbol] if symbol not in tainted else None,
                          "observed_net_quantity": balances[symbol],
                          "tracked_long_quantity": sum((lot["qty"] for lot in lots), ZERO),
                          "cost_basis": sum((lot["cost"] for lot in lots), ZERO) if known else None,
                          "cost_basis_status": "known" if known else "unknown"})
    complete = not issues
    return {"currency": currency, "history_status": "complete" if complete else "incomplete",
            "pnl_status": "complete" if complete else "incomplete",
            "realized_pnl": realized_component if complete else None,
            "known_realized_component": realized_component,
            "fees": None if unknown_fees else known_fees, "known_fees": known_fees,
            "deposits": deposits, "withdrawals": withdrawals, "net_deposits": deposits - withdrawals,
            "positions": positions, "fills": fill_results, "issues": issues,
            "input_count": count, "duplicate_count": duplicates}
