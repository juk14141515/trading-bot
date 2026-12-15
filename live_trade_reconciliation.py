import csv
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent
JOURNAL = ROOT / "trade_history.csv"
OUT = ROOT / "static" / "research" / "live_trade_reconciliation_latest.json"
ENV = ROOT / ".env"

READ_ONLY_METHODS = {"list_orders", "list_positions"}
FORBIDDEN_METHOD_MARKERS = (
    "submit_order",
    "cancel_order",
    "cancel_all_orders",
    "replace_order",
    "close_position",
    "close_all_positions",
    "replace",
    "cancel",
    "submit",
    "close_",
)

MATCH_WINDOW = timedelta(hours=12)
AMBIGUOUS_WINDOW = timedelta(minutes=10)


def safe_str(value: Any) -> str:
    return "" if value is None else str(value)


def safe_float(value: Any) -> Optional[float]:
    try:
        if value in (None, ""):
            return None
        return float(value)
    except Exception:
        return None


def parse_time(value: Any) -> Optional[datetime]:
    text = safe_str(value).strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def order_value(order: Any, name: str, default=None):
    if isinstance(order, dict):
        return order.get(name, default)
    return getattr(order, name, default)


def order_to_dict(order: Any) -> Dict[str, Any]:
    return {
        "id": safe_str(order_value(order, "id")),
        "client_order_id": safe_str(order_value(order, "client_order_id")),
        "symbol": safe_str(order_value(order, "symbol")).upper(),
        "side": safe_str(order_value(order, "side")).lower(),
        "status": safe_str(order_value(order, "status")).lower(),
        "type": safe_str(order_value(order, "type")).lower(),
        "time_in_force": safe_str(order_value(order, "time_in_force")).lower(),
        "submitted_at": safe_str(order_value(order, "submitted_at")),
        "filled_at": safe_str(order_value(order, "filled_at")),
        "canceled_at": safe_str(order_value(order, "canceled_at")),
        "expired_at": safe_str(order_value(order, "expired_at")),
        "failed_at": safe_str(order_value(order, "failed_at")),
        "qty": safe_float(order_value(order, "qty")),
        "filled_qty": safe_float(order_value(order, "filled_qty")),
        "notional": safe_float(order_value(order, "notional")),
        "filled_avg_price": safe_float(order_value(order, "filled_avg_price")),
        "limit_price": safe_float(order_value(order, "limit_price")),
        "stop_price": safe_float(order_value(order, "stop_price")),
    }


def load_env() -> Dict[str, str]:
    result = {}
    for raw in ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip().strip('"').strip("'")
    return result


def endpoint_classification(base_url: str) -> str:
    if "paper-api.alpaca.markets" in safe_str(base_url):
        return "paper"
    if "api.alpaca.markets" in safe_str(base_url):
        return "live"
    return "unrecognized"


def journal_rows() -> List[Dict[str, Any]]:
    with JOURNAL.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def journal_event(row: Dict[str, Any], index: int) -> Dict[str, Any]:
    stamp = row.get("timestamp")
    return {
        "journal_index": index,
        "trade_id": safe_str(row.get("trade_id")),
        "timestamp": stamp,
        "timestamp_utc": parse_time(stamp),
        "symbol": safe_str(row.get("symbol")).upper(),
        "side": safe_str(row.get("side") or row.get("action")).lower(),
        "qty": safe_float(row.get("qty") or row.get("quantity")),
        "price": safe_float(row.get("price")),
        "pnl": safe_float(row.get("pnl")),
        "pnl_pct": safe_float(row.get("pnl_pct")),
        "reason": safe_str(row.get("reason")),
        "entry_timestamp": safe_str(row.get("entry_timestamp")),
        "exit_timestamp": safe_str(row.get("exit_timestamp")),
    }


def event_time(order: Dict[str, Any]) -> Optional[datetime]:
    return (
        parse_time(order.get("submitted_at"))
        or parse_time(order.get("filled_at"))
        or parse_time(order.get("canceled_at"))
        or parse_time(order.get("expired_at"))
        or parse_time(order.get("failed_at"))
    )


def quantity_difference(journal_qty: Optional[float], order: Dict[str, Any]) -> Optional[float]:
    broker_qty = order.get("filled_qty")
    if broker_qty is None:
        broker_qty = order.get("qty")
    if journal_qty is None or broker_qty is None:
        return None
    return abs(journal_qty - broker_qty)


def match_score(event: Dict[str, Any], order: Dict[str, Any]) -> Tuple[float, float]:
    if event["symbol"] != order["symbol"] or event["side"] != order["side"]:
        return (-1_000_000.0, float("inf"))

    journal_time = event["timestamp_utc"]
    broker_time = event_time(order)
    if not journal_time or not broker_time:
        return (-500_000.0, float("inf"))

    delta_seconds = abs((broker_time - journal_time).total_seconds())
    if delta_seconds > MATCH_WINDOW.total_seconds():
        return (-400_000.0, delta_seconds)

    score = 1000.0 - (delta_seconds / 60.0)
    diff = quantity_difference(event["qty"], order)

    if diff is not None:
        tolerance = max(0.05, abs(event["qty"] or 0) * 0.02)
        if diff <= tolerance:
            score += 250.0
        else:
            score -= min(250.0, diff * 10.0)

    status = order["status"]
    if status == "filled":
        score += 100.0
    elif status in {"partially_filled", "partially-filled"}:
        score += 40.0
    elif status in {"rejected", "canceled", "cancelled", "expired", "failed"}:
        score -= 40.0

    return score, delta_seconds


def match_event(event: Dict[str, Any], orders: List[Dict[str, Any]]) -> Dict[str, Any]:
    scored = []
    for order in orders:
        score, delta = match_score(event, order)
        if score > -100_000:
            scored.append((score, delta, order))

    scored.sort(key=lambda item: item[0], reverse=True)

    result = {
        "event": {k: v for k, v in event.items() if k != "timestamp_utc"},
        "match_status": "journal_only",
        "match_confidence": "none",
        "mismatch_reasons": [],
        "matched_order": None,
        "candidate_order_count": len(scored),
    }

    if not scored:
        result["mismatch_reasons"].append("No same-symbol/same-side broker order within 12 hours.")
        return result

    best_score, best_delta, best = scored[0]
    second_score = scored[1][0] if len(scored) > 1 else None
    ambiguous = (
        second_score is not None
        and abs(best_score - second_score) < 15
        and abs(best_delta - scored[1][1]) <= AMBIGUOUS_WINDOW.total_seconds()
    )

    result["matched_order"] = best
    result["time_delta_seconds"] = round(best_delta, 3)
    result["quantity_difference"] = quantity_difference(event["qty"], best)

    if ambiguous:
        result["match_status"] = "ambiguous_match"
        result["match_confidence"] = "low"
        result["mismatch_reasons"].append("Multiple broker orders were similarly plausible matches.")
        return result

    status = best["status"]
    filled_qty = best["filled_qty"]
    requested_qty = best["qty"]
    journal_qty = event["qty"]

    if status == "filled":
        result["match_status"] = "matched_filled"
    elif status in {"partially_filled", "partially-filled"}:
        result["match_status"] = "partial_fill"
    elif status in {"rejected", "canceled", "cancelled", "expired", "failed"}:
        result["match_status"] = f"matched_{status}"
    else:
        result["match_status"] = f"matched_{status or 'unknown_status'}"

    if best_delta <= 120 and status == "filled":
        result["match_confidence"] = "high"
    elif best_delta <= 1800:
        result["match_confidence"] = "medium"
    else:
        result["match_confidence"] = "low"

    if journal_qty is not None and filled_qty is not None:
        tolerance = max(0.05, abs(journal_qty) * 0.02)
        if abs(journal_qty - filled_qty) > tolerance:
            result["mismatch_reasons"].append(
                f"Journal qty {journal_qty} differs from broker filled_qty {filled_qty}."
            )
    elif journal_qty is not None and requested_qty is not None:
        tolerance = max(0.05, abs(journal_qty) * 0.02)
        if abs(journal_qty - requested_qty) > tolerance:
            result["mismatch_reasons"].append(
                f"Journal qty {journal_qty} differs from broker requested qty {requested_qty}."
            )

    journal_price = event["price"]
    fill_price = best["filled_avg_price"]
    if journal_price is not None and fill_price is not None:
        diff = fill_price - journal_price
        result["fill_vs_journal_price_difference"] = round(diff, 6)
        result["fill_vs_journal_price_difference_pct"] = round(
            (diff / journal_price) * 100, 6
        ) if journal_price else None

    if event["side"] == "sell":
        result["pnl_verification"] = "unverifiable_from_orders_only"
        result["mismatch_reasons"].append(
            "Broker realized P/L requires activity/ledger data; this SDK exposes order-level reconciliation only."
        )

    return result


def main() -> None:
    if not JOURNAL.exists():
        raise SystemExit(f"Missing journal: {JOURNAL}")
    if not ENV.exists():
        raise SystemExit(f"Missing environment file: {ENV}")

    env = load_env()
    endpoint = endpoint_classification(env.get("BASE_URL", ""))
    if endpoint != "paper":
        raise SystemExit(
            f"Refusing reconciliation because endpoint classification is {endpoint!r}, not 'paper'."
        )

    import alpaca_trade_api as tradeapi

    api_key = (
        env.get("APCA_API_KEY_ID")
        or env.get("API_KEY")
        or env.get("ALPACA_API_KEY")
    )
    secret_key = (
        env.get("APCA_API_SECRET_KEY")
        or env.get("SECRET_KEY")
        or env.get("ALPACA_SECRET_KEY")
    )

    if not api_key or not secret_key:
        raise SystemExit(
            "Missing supported Alpaca credential names in .env. "
            "Expected APCA_API_KEY_ID/APCA_API_SECRET_KEY or API_KEY/SECRET_KEY."
        )

    api = tradeapi.REST(
        api_key,
        secret_key,
        env.get("BASE_URL"),
    )

    for method in READ_ONLY_METHODS:
        if not hasattr(api, method):
            raise SystemExit(f"Required read-only API method unavailable: {method}")

    start = "2026-08-24T00:00:00Z"
    until = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")

    raw_orders = api.list_orders(
        status="all",
        limit=500,
        after=start,
        until=until,
        direction="asc",
        nested=True,
    )
    orders = [order_to_dict(order) for order in raw_orders]

    raw_positions = api.list_positions()
    positions = []
    for pos in raw_positions:
        positions.append({
            "symbol": safe_str(order_value(pos, "symbol")).upper(),
            "qty": safe_float(order_value(pos, "qty")),
            "avg_entry_price": safe_float(order_value(pos, "avg_entry_price")),
            "current_price": safe_float(order_value(pos, "current_price")),
            "market_value": safe_float(order_value(pos, "market_value")),
            "unrealized_pl": safe_float(order_value(pos, "unrealized_pl")),
            "unrealized_plpc": safe_float(order_value(pos, "unrealized_plpc")),
        })

    rows = journal_rows()
    events = [journal_event(row, i) for i, row in enumerate(rows)]
    matches = [match_event(event, orders) for event in events]

    matched_ids = {
        match["matched_order"]["id"]
        for match in matches
        if match.get("matched_order") and match["matched_order"].get("id")
    }

    journal_symbols = sorted({event["symbol"] for event in events if event["symbol"]})
    broker_only_orders = [
        order for order in orders
        if order["symbol"] in journal_symbols and order["id"] not in matched_ids
    ]

    open_journal = {}
    for event in events:
        trade_id = event["trade_id"] or f"{event['symbol']}:{event['timestamp']}"
        if event["side"] == "buy":
            open_journal[trade_id] = event
        elif event["side"] == "sell":
            open_journal.pop(trade_id, None)

    positions_by_symbol = {pos["symbol"]: pos for pos in positions}
    open_journal_status = []
    for trade_id, event in open_journal.items():
        position = positions_by_symbol.get(event["symbol"])
        open_journal_status.append({
            "trade_id": trade_id,
            "symbol": event["symbol"],
            "journal_entry_timestamp": event["timestamp"],
            "journal_qty": event["qty"],
            "current_position": position,
            "status": "position_present" if position else "journal_open_but_no_current_position",
        })

    counts: Dict[str, int] = {}
    for match in matches:
        status = match["match_status"]
        counts[status] = counts.get(status, 0) + 1

    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    report = {
        "source": "live_trade_reconciliation",
        "version": "v1_order_level_read_only",
        "updated_at": now,
        "status": "ok",
        "endpoint_classification": "paper",
        "safety": {
            "read_only": True,
            "broker_methods_used": sorted(READ_ONLY_METHODS),
            "forbidden_write_methods": list(FORBIDDEN_METHOD_MARKERS),
            "orders_submitted": False,
            "orders_cancelled": False,
            "orders_replaced": False,
            "positions_closed": False,
            "journal_modified": False,
        },
        "scope": {
            "journal_rows": len(rows),
            "broker_orders_retrieved": len(orders),
            "current_positions_retrieved": len(positions),
            "order_query_after": start,
            "order_query_until": until,
            "matching_window_hours": MATCH_WINDOW.total_seconds() / 3600,
            "note": (
                "Historic journal rows do not contain broker order IDs; "
                "matches are heuristic by symbol, side, timestamp, and quantity."
            ),
        },
        "summary": {
            "match_status_counts": counts,
            "journal_open_trade_count": len(open_journal_status),
            "broker_only_order_count": len(broker_only_orders),
            "current_position_count": len(positions),
        },
        "journal_to_broker_matches": matches,
        "journal_open_trade_status": open_journal_status,
        "current_positions": positions,
        "broker_only_orders": broker_only_orders,
        "notes": [
            "This report is read-only with respect to Alpaca paper trading.",
            "Order records can validate status, quantity, price, and timing but not definitive realized P/L.",
            "Future trade rows should store broker order_id and client_order_id at submission, then broker-confirmed filled fields after a terminal status.",
        ],
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    print(json.dumps({
        "saved": str(OUT),
        "journal_rows": len(rows),
        "broker_orders_retrieved": len(orders),
        "current_positions": len(positions),
        "match_status_counts": counts,
        "journal_open_trade_status": open_journal_status,
        "broker_only_order_count": len(broker_only_orders),
    }, indent=2, default=str))


if __name__ == "__main__":
    main()
