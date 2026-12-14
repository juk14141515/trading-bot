import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent
RECON = ROOT / "static" / "research" / "live_trade_reconciliation_latest.json"
OUT = ROOT / "static" / "research" / "fill_adjusted_small_account_simulation_latest.json"

STARTING_EQUITY = 500.0
MAX_GROSS_EXPOSURE_PCT = 0.60
MAX_POSITION_PCT = 0.30
CASH_RESERVE_PCT = 0.40
MAX_CONCURRENT_POSITIONS = 2
ALLOW_FRACTIONAL_SHARES = True


def safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if value in (None, ""):
            return default
        return float(value)
    except Exception:
        return default


def parse_time(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def event_key(event: Dict[str, Any]) -> str:
    return str(event.get("trade_id") or f"{event.get('symbol')}:{event.get('timestamp')}")


def main() -> None:
    if not RECON.exists():
        raise SystemExit(f"Missing reconciliation input: {RECON}")

    recon = json.loads(RECON.read_text(encoding="utf-8"))
    if recon.get("endpoint_classification") != "paper":
        raise SystemExit("Refusing simulation: reconciliation source is not classified as paper.")
    if not recon.get("safety", {}).get("read_only"):
        raise SystemExit("Refusing simulation: reconciliation source lacks read-only safety marker.")

    matches = recon.get("journal_to_broker_matches") or []
    grouped: Dict[str, Dict[str, Dict[str, Any]]] = {}

    for item in matches:
        if item.get("match_status") != "matched_filled":
            continue
        event = item.get("event") or {}
        order = item.get("matched_order") or {}
        side = str(event.get("side") or "").lower()
        if side not in {"buy", "sell"} or not order:
            continue
        key = event_key(event)
        grouped.setdefault(key, {})[side] = {"event": event, "order": order}

    completed: List[Dict[str, Any]] = []
    open_trades: List[Dict[str, Any]] = []

    for key, pair in grouped.items():
        buy = pair.get("buy")
        sell = pair.get("sell")

        if not buy:
            continue

        buy_event, buy_order = buy["event"], buy["order"]
        entry_qty = safe_float(buy_order.get("filled_qty"))
        entry_price = safe_float(buy_order.get("filled_avg_price"))
        entry_time = parse_time(buy_order.get("filled_at") or buy_order.get("submitted_at"))

        base = {
            "trade_id": key,
            "symbol": str(buy_event.get("symbol") or "").upper(),
            "entry_timestamp": buy_event.get("timestamp"),
            "broker_entry_timestamp": buy_order.get("filled_at") or buy_order.get("submitted_at"),
            "entry_filled_qty": entry_qty,
            "entry_fill_price": entry_price,
            "journal_entry_qty": safe_float(buy_event.get("qty")),
            "journal_entry_price": safe_float(buy_event.get("price")),
            "entry_qty_difference": (
                entry_qty - safe_float(buy_event.get("qty"))
                if entry_qty is not None and safe_float(buy_event.get("qty")) is not None
                else None
            ),
            "entry_price_difference": (
                entry_price - safe_float(buy_event.get("price"))
                if entry_price is not None and safe_float(buy_event.get("price")) is not None
                else None
            ),
            "_entry_time": entry_time,
        }

        if not sell:
            current = next(
                (
                    p for p in recon.get("current_positions", [])
                    if str(p.get("symbol") or "").upper() == base["symbol"]
                ),
                {},
            )
            mark_price = safe_float(current.get("current_price"))
            mark_qty = safe_float(current.get("qty")) or entry_qty
            unrealized = (
                (mark_price - entry_price) * min(entry_qty, mark_qty)
                if mark_price is not None and entry_price is not None and entry_qty is not None and mark_qty is not None
                else None
            )
            open_trades.append({
                **{k: v for k, v in base.items() if not k.startswith("_")},
                "status": "open_paper_position",
                "current_mark_price": mark_price,
                "current_position_qty": mark_qty,
                "fill_derived_unrealized_pnl": unrealized,
            })
            continue

        sell_event, sell_order = sell["event"], sell["order"]
        exit_qty = safe_float(sell_order.get("filled_qty"))
        exit_price = safe_float(sell_order.get("filled_avg_price"))
        exit_time = parse_time(sell_order.get("filled_at") or sell_order.get("submitted_at"))
        matched_qty = min(x for x in (entry_qty, exit_qty) if x is not None) if entry_qty is not None and exit_qty is not None else None
        fill_pnl = (
            (exit_price - entry_price) * matched_qty
            if entry_price is not None and exit_price is not None and matched_qty is not None
            else None
        )
        journal_pnl = safe_float(sell_event.get("pnl"))
        completed.append({
            **{k: v for k, v in base.items() if not k.startswith("_")},
            "status": "closed_filled_paper_trade",
            "exit_timestamp": sell_event.get("timestamp"),
            "broker_exit_timestamp": sell_order.get("filled_at") or sell_order.get("submitted_at"),
            "exit_filled_qty": exit_qty,
            "exit_fill_price": exit_price,
            "journal_exit_qty": safe_float(sell_event.get("qty")),
            "journal_exit_price": safe_float(sell_event.get("price")),
            "exit_qty_difference": (
                exit_qty - safe_float(sell_event.get("qty"))
                if exit_qty is not None and safe_float(sell_event.get("qty")) is not None
                else None
            ),
            "exit_price_difference": (
                exit_price - safe_float(sell_event.get("price"))
                if exit_price is not None and safe_float(sell_event.get("price")) is not None
                else None
            ),
            "journal_pnl": journal_pnl,
            "fill_derived_gross_pnl": fill_pnl,
            "journal_vs_fill_pnl_difference": (
                fill_pnl - journal_pnl
                if fill_pnl is not None and journal_pnl is not None
                else None
            ),
            "return_pct_from_fills": (
                ((exit_price - entry_price) / entry_price) * 100
                if entry_price not in (None, 0) and exit_price is not None
                else None
            ),
            "reason": sell_event.get("reason"),
            "_entry_time": entry_time,
            "_exit_time": exit_time,
        })

    completed.sort(key=lambda row: row.get("_entry_time") or datetime.max.replace(tzinfo=timezone.utc))

    equity = STARTING_EQUITY
    peak_equity = equity
    max_drawdown_pct = 0.0
    replay = []

    for trade in completed:
        entry_time = trade.get("_entry_time")
        exit_time = trade.get("_exit_time")
        entry_price = trade.get("entry_fill_price")
        exit_price = trade.get("exit_fill_price")

        if entry_price in (None, 0) or exit_price is None:
            continue

        position_cap = equity * MAX_POSITION_PCT
        gross_cap = equity * MAX_GROSS_EXPOSURE_PCT
        deployed = min(position_cap, gross_cap)

        shares = deployed / entry_price if ALLOW_FRACTIONAL_SHARES else int(deployed / entry_price)
        entry_notional = shares * entry_price
        gross_pnl = shares * (exit_price - entry_price)
        prior_equity = equity
        equity += gross_pnl
        peak_equity = max(peak_equity, equity)
        drawdown_pct = ((equity - peak_equity) / peak_equity) * 100 if peak_equity else 0.0
        max_drawdown_pct = min(max_drawdown_pct, drawdown_pct)

        replay.append({
            "trade_id": trade["trade_id"],
            "symbol": trade["symbol"],
            "entry_timestamp": trade.get("broker_entry_timestamp"),
            "exit_timestamp": trade.get("broker_exit_timestamp"),
            "reason": trade.get("reason"),
            "equity_before": round(prior_equity, 6),
            "allocation_cap_dollars": round(position_cap, 6),
            "simulated_entry_notional": round(entry_notional, 6),
            "simulated_fractional_shares": round(shares, 10),
            "entry_fill_price": entry_price,
            "exit_fill_price": exit_price,
            "fill_return_pct": round(((exit_price - entry_price) / entry_price) * 100, 6),
            "simulated_gross_pnl": round(gross_pnl, 6),
            "equity_after": round(equity, 6),
            "drawdown_from_peak_pct": round(drawdown_pct, 6),
            "note": "Sequential replay; applies 30% current-equity allocation cap and does not model overlap, fees, spread, taxes, or market impact.",
        })

    total_fill_pnl = sum(
        safe_float(t.get("fill_derived_gross_pnl"), 0.0) or 0.0
        for t in completed
    )
    total_journal_pnl = sum(
        safe_float(t.get("journal_pnl"), 0.0) or 0.0
        for t in completed
    )
    wins = sum(1 for t in completed if (safe_float(t.get("fill_derived_gross_pnl"), 0.0) or 0.0) > 0)
    losses = sum(1 for t in completed if (safe_float(t.get("fill_derived_gross_pnl"), 0.0) or 0.0) < 0)

    report = {
        "source": "fill_adjusted_small_account_simulation",
        "version": "v1_read_only_paper_fill_replay",
        "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "status": "research_only",
        "safety": {
            "read_only": True,
            "broker_calls_made": False,
            "orders_submitted": False,
            "orders_cancelled": False,
            "orders_replaced": False,
            "positions_closed": False,
            "journal_modified": False,
            "personal_cash_action_allowed": False,
            "live_trading_changed": False,
            "manual_review_required": True,
        },
        "assumptions": {
            "starting_equity": STARTING_EQUITY,
            "max_gross_exposure_pct": MAX_GROSS_EXPOSURE_PCT,
            "max_position_pct": MAX_POSITION_PCT,
            "cash_reserve_pct": CASH_RESERVE_PCT,
            "max_concurrent_positions": MAX_CONCURRENT_POSITIONS,
            "fractional_shares_allowed": ALLOW_FRACTIONAL_SHARES,
            "replay_style": "sequential_closed_trade_replay",
            "excludes": [
                "fees",
                "bid_ask_spread",
                "market_impact",
                "taxes",
                "concurrent-position overlap",
                "future price prediction",
            ],
        },
        "fill_adjusted_completed_trades": [
            {k: v for k, v in trade.items() if not k.startswith("_")}
            for trade in completed
        ],
        "open_paper_positions": open_trades,
        "paper_fill_summary": {
            "completed_trades": len(completed),
            "wins": wins,
            "losses": losses,
            "fill_derived_gross_pnl": round(total_fill_pnl, 6),
            "journal_recorded_pnl": round(total_journal_pnl, 6),
            "fill_minus_journal_pnl": round(total_fill_pnl - total_journal_pnl, 6),
            "fill_derived_win_rate_pct": round((wins / len(completed)) * 100, 4) if completed else None,
        },
        "small_account_500_replay": {
            "starting_equity": STARTING_EQUITY,
            "ending_equity": round(equity, 6),
            "realized_gross_pnl": round(equity - STARTING_EQUITY, 6),
            "realized_return_pct": round(((equity / STARTING_EQUITY) - 1) * 100, 6),
            "max_drawdown_pct": round(max_drawdown_pct, 6),
            "completed_replay_trades": len(replay),
            "replay": replay,
        },
        "interpretation": [
            "This is a fill-adjusted paper-trade replay, not live-money performance.",
            "Small-account results assume fractional shares and fixed proportional sizing.",
            "The sequential replay does not reproduce overlapping positions or intraday capital constraints.",
            "No threshold, allocator, or trading-rule change is authorized by this artifact.",
        ],
    }

    OUT.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "saved": str(OUT),
        "completed_trades": len(completed),
        "open_paper_positions": len(open_trades),
        "paper_fill_summary": report["paper_fill_summary"],
        "small_account_500_replay": {
            key: value
            for key, value in report["small_account_500_replay"].items()
            if key != "replay"
        },
    }, indent=2))


if __name__ == "__main__":
    main()
