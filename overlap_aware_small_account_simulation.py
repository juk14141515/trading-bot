import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent
INPUT = ROOT / "static" / "research" / "fill_adjusted_small_account_simulation_latest.json"
OUT = ROOT / "static" / "research" / "overlap_aware_small_account_simulation_latest.json"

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


def round_money(value: float) -> float:
    return round(value, 6)


def main() -> None:
    if not INPUT.exists():
        raise SystemExit(f"Missing fill-adjusted input: {INPUT}")

    source = json.loads(INPUT.read_text(encoding="utf-8"))
    if source.get("status") != "research_only":
        raise SystemExit("Refusing replay: input is not marked research_only.")
    if not source.get("safety", {}).get("read_only"):
        raise SystemExit("Refusing replay: input lacks read_only safety marker.")

    raw_trades = source.get("fill_adjusted_completed_trades") or []
    candidates: List[Dict[str, Any]] = []

    for trade in raw_trades:
        entry_time = parse_time(trade.get("broker_entry_timestamp"))
        exit_time = parse_time(trade.get("broker_exit_timestamp"))
        entry_price = safe_float(trade.get("entry_fill_price"))
        exit_price = safe_float(trade.get("exit_fill_price"))

        if not entry_time or not exit_time or exit_time <= entry_time:
            continue
        if entry_price in (None, 0) or exit_price is None:
            continue

        candidates.append({
            "trade_id": trade.get("trade_id"),
            "symbol": trade.get("symbol"),
            "reason": trade.get("reason"),
            "entry_time": entry_time,
            "exit_time": exit_time,
            "entry_price": entry_price,
            "exit_price": exit_price,
            "fill_return_pct": ((exit_price - entry_price) / entry_price) * 100,
            "source_fill_pnl": safe_float(trade.get("fill_derived_gross_pnl")),
        })

    candidates.sort(key=lambda row: row["entry_time"])

    cash = STARTING_EQUITY
    positions: Dict[str, Dict[str, Any]] = {}
    peak_equity = STARTING_EQUITY
    max_drawdown_pct = 0.0
    accepted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    timeline: List[Dict[str, Any]] = []

    def marked_equity() -> float:
        return cash + sum(position["entry_notional"] for position in positions.values())

    def release_due_positions(until: datetime) -> None:
        nonlocal cash, peak_equity, max_drawdown_pct

        due = sorted(
            (
                position for position in positions.values()
                if position["exit_time"] <= until
            ),
            key=lambda row: row["exit_time"],
        )

        for position in due:
            positions.pop(position["trade_id"], None)
            proceeds = position["shares"] * position["exit_price"]
            pnl = proceeds - position["entry_notional"]
            equity_before = marked_equity()
            cash += proceeds
            equity_after = marked_equity()

            peak_equity = max(peak_equity, equity_after)
            drawdown_pct = (
                ((equity_after - peak_equity) / peak_equity) * 100
                if peak_equity else 0.0
            )
            max_drawdown_pct = min(max_drawdown_pct, drawdown_pct)

            close_event = {
                "event": "exit",
                "timestamp": position["exit_time"].isoformat(),
                "trade_id": position["trade_id"],
                "symbol": position["symbol"],
                "reason": position["reason"],
                "entry_notional": round_money(position["entry_notional"]),
                "exit_proceeds": round_money(proceeds),
                "simulated_gross_pnl": round_money(pnl),
                "fill_return_pct": round(position["fill_return_pct"], 6),
                "cash_after": round_money(cash),
                "equity_after": round_money(equity_after),
                "open_positions_after": len(positions),
                "drawdown_from_peak_pct": round(drawdown_pct, 6),
            }
            timeline.append(close_event)

            for item in accepted:
                if item["trade_id"] == position["trade_id"]:
                    item.update({
                        "status": "closed",
                        "exit_proceeds": round_money(proceeds),
                        "simulated_gross_pnl": round_money(pnl),
                        "equity_after_exit": round_money(equity_after),
                    })
                    break

    for candidate in candidates:
        release_due_positions(candidate["entry_time"])

        equity_before = marked_equity()
        gross_exposure = sum(p["entry_notional"] for p in positions.values())
        reserve_required = equity_before * CASH_RESERVE_PCT
        max_gross_dollars = equity_before * MAX_GROSS_EXPOSURE_PCT
        max_position_dollars = equity_before * MAX_POSITION_PCT
        gross_capacity = max(0.0, max_gross_dollars - gross_exposure)
        cash_capacity = max(0.0, cash - reserve_required)
        allowed_notional = min(max_position_dollars, gross_capacity, cash_capacity)

        reasons = []
        if len(positions) >= MAX_CONCURRENT_POSITIONS:
            reasons.append("max_concurrent_positions_reached")
        if gross_capacity <= 0:
            reasons.append("max_gross_exposure_reached")
        if cash_capacity <= 0:
            reasons.append("cash_reserve_would_be_breached")
        if allowed_notional <= 0:
            reasons.append("no_positive_allocation_available")

        if reasons:
            record = {
                "trade_id": candidate["trade_id"],
                "symbol": candidate["symbol"],
                "entry_timestamp": candidate["entry_time"].isoformat(),
                "exit_timestamp": candidate["exit_time"].isoformat(),
                "reason": candidate["reason"],
                "status": "skipped",
                "skip_reasons": reasons,
                "equity_at_signal": round_money(equity_before),
                "cash_at_signal": round_money(cash),
                "open_positions_at_signal": len(positions),
                "gross_exposure_at_signal": round_money(gross_exposure),
                "allocation_available": round_money(allowed_notional),
            }
            skipped.append(record)
            timeline.append({"event": "skip", **record})
            continue

        shares = (
            allowed_notional / candidate["entry_price"]
            if ALLOW_FRACTIONAL_SHARES
            else int(allowed_notional / candidate["entry_price"])
        )
        entry_notional = shares * candidate["entry_price"]

        if entry_notional <= 0:
            record = {
                "trade_id": candidate["trade_id"],
                "symbol": candidate["symbol"],
                "entry_timestamp": candidate["entry_time"].isoformat(),
                "exit_timestamp": candidate["exit_time"].isoformat(),
                "reason": candidate["reason"],
                "status": "skipped",
                "skip_reasons": ["allocation_below_one_share_without_fractional_support"],
                "equity_at_signal": round_money(equity_before),
                "cash_at_signal": round_money(cash),
                "open_positions_at_signal": len(positions),
                "gross_exposure_at_signal": round_money(gross_exposure),
                "allocation_available": round_money(allowed_notional),
            }
            skipped.append(record)
            timeline.append({"event": "skip", **record})
            continue

        cash -= entry_notional
        position = {
            **candidate,
            "shares": shares,
            "entry_notional": entry_notional,
        }
        positions[candidate["trade_id"]] = position

        record = {
            "trade_id": candidate["trade_id"],
            "symbol": candidate["symbol"],
            "entry_timestamp": candidate["entry_time"].isoformat(),
            "exit_timestamp": candidate["exit_time"].isoformat(),
            "reason": candidate["reason"],
            "status": "opened",
            "equity_before_entry": round_money(equity_before),
            "cash_after_entry": round_money(cash),
            "entry_notional": round_money(entry_notional),
            "simulated_fractional_shares": round(shares, 10),
            "entry_fill_price": candidate["entry_price"],
            "exit_fill_price": candidate["exit_price"],
            "fill_return_pct": round(candidate["fill_return_pct"], 6),
            "open_positions_after_entry": len(positions),
            "gross_exposure_after_entry": round_money(
                sum(p["entry_notional"] for p in positions.values())
            ),
        }
        accepted.append(record)
        timeline.append({
            "event": "entry",
            "timestamp": candidate["entry_time"].isoformat(),
            **record,
        })

    release_due_positions(datetime.max.replace(tzinfo=timezone.utc))

    ending_equity = marked_equity()
    realized_pnl = ending_equity - STARTING_EQUITY
    closed_accepted = [item for item in accepted if item.get("status") == "closed"]
    wins = sum(1 for item in closed_accepted if (item.get("simulated_gross_pnl") or 0) > 0)
    losses = sum(1 for item in closed_accepted if (item.get("simulated_gross_pnl") or 0) < 0)

    report = {
        "source": "overlap_aware_small_account_simulation",
        "version": "v1_read_only_fill_adjusted_portfolio_replay",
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
            "replay_style": "overlap_aware_actual_entry_exit_timestamps",
            "excludes": [
                "fees",
                "bid_ask_spread",
                "market_impact",
                "taxes",
                "future price prediction",
                "open AMD mark-to-market",
            ],
        },
        "summary": {
            "candidate_closed_trades": len(candidates),
            "accepted_trades": len(closed_accepted),
            "skipped_trades": len(skipped),
            "wins": wins,
            "losses": losses,
            "win_rate_pct": round((wins / len(closed_accepted)) * 100, 6) if closed_accepted else None,
            "starting_equity": STARTING_EQUITY,
            "ending_equity": round_money(ending_equity),
            "realized_gross_pnl": round_money(realized_pnl),
            "realized_return_pct": round(((ending_equity / STARTING_EQUITY) - 1) * 100, 6),
            "max_drawdown_pct": round(max_drawdown_pct, 6),
            "open_positions_at_end": len(positions),
        },
        "accepted_trades": accepted,
        "skipped_trades": skipped,
        "timeline": sorted(
            timeline,
            key=lambda row: (
                row.get("timestamp")
                or row.get("entry_timestamp")
                or ""
            ),
        ),
        "interpretation": [
            "This is a fill-adjusted paper-trade portfolio replay, not live-money performance.",
            "Capital is reserved from entry until actual broker-confirmed exit time.",
            "Trades can be skipped due to max positions, gross exposure, or reserve constraints.",
            "No threshold, allocator, execution, or cash decision is authorized by this artifact.",
        ],
    }

    OUT.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "saved": str(OUT),
        "summary": report["summary"],
        "skipped_trades": [
            {
                "trade_id": item["trade_id"],
                "symbol": item["symbol"],
                "skip_reasons": item["skip_reasons"],
            }
            for item in skipped
        ],
    }, indent=2))


if __name__ == "__main__":
    main()
