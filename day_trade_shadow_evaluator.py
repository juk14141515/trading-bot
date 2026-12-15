"""Outcome evaluator for the high-risk intraday shadow sector.

Research only. It never imports bot.py and cannot submit orders.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf
from horizon_validation import aware_time, outcome_summary, select_horizon_close

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "static" / "research"
HISTORY = ROOT / "research_data" / "day_trade_shadow_signals.jsonl"
LATEST = OUT / "day_trade_shadow_outcomes_latest.json"

HORIZONS = (30, 60, 120)
MAX_SIGNAL_EVALUATIONS_PER_RUN = 6


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now_utc().isoformat(timespec="seconds")


def parse_time(value):
    return aware_time(value)


def load_rows():
    if not HISTORY.exists():
        return []
    rows = []
    for line in HISTORY.read_text().splitlines():
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
        except Exception:
            pass
    return rows


def save_rows(rows):
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))


def price_at_or_after(symbol, due_at):
    start = (due_at - timedelta(minutes=15)).strftime("%Y-%m-%d")
    end = (now_utc() + timedelta(days=1)).strftime("%Y-%m-%d")
    try:
        df = yf.download(
            symbol,
            start=start,
            end=end,
            interval="5m",
            progress=False,
            auto_adjust=True,
            timeout=12,
        )
    except Exception:
        return None

    if df is None or df.empty:
        return None

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [col[0] if isinstance(col, tuple) else col for col in df.columns]
    if "Close" not in df.columns:
        return None

    close = df["Close"].dropna()
    if close.empty:
        return None

    bars = []
    for index, value in close.items():
        try:
            stamp = index.to_pydatetime()
            if stamp.tzinfo is None:
                continue
            else:
                stamp = stamp.astimezone(timezone.utc)
            bars.append((stamp, float(value)))
        except Exception:
            continue
    return select_horizon_close(bars, due_at, now_utc())


def classify(return_pct):
    if return_pct >= 0.40:
        return "helped"
    if return_pct <= -0.40:
        return "hurt"
    return "neutral"


def main():
    rows = load_rows()
    now = now_utc()
    evaluated_now = 0
    errors = 0
    invalid_signals = 0

    for row in rows:
        if evaluated_now >= MAX_SIGNAL_EVALUATIONS_PER_RUN:
            break

        signal_time = parse_time(row.get("signal_timestamp"))
        entry = row.get("entry_reference_price")
        try:
            entry = float(entry)
        except (TypeError, ValueError):
            invalid_signals += 1
            continue
        if signal_time is None or not math.isfinite(entry) or entry <= 0 or signal_time > now:
            invalid_signals += 1
            continue

        outcomes = row.setdefault("outcomes", {})
        for horizon in HORIZONS:
            key = f"{horizon}m"
            if key in outcomes:
                continue

            due_at = signal_time + timedelta(minutes=horizon)
            if now < due_at:
                continue

            observation = price_at_or_after(row.get("symbol"), due_at)
            if observation is None:
                errors += 1
                continue

            price = observation['price']
            return_pct = ((price - entry) / entry) * 100
            outcomes[key] = {
                "status": "evaluated",
                "outcome_definition": "bounded_5m_close_proxy",
                "bar_closed_at": observation['bar_closed_at'],
                "eligible_for_performance_tuning": False,
                "evaluated_at": now_iso(),
                "due_at": due_at.isoformat(timespec="seconds"),
                "exit_reference_price": round(price, 4),
                "entry_reference_price": entry,
                "return_pct": round(return_pct, 4),
                "outcome": classify(return_pct),
            }
            evaluated_now += 1
            if evaluated_now >= MAX_SIGNAL_EVALUATIONS_PER_RUN:
                break

        if all(f"{h}m" in outcomes for h in HORIZONS):
            row["status"] = "fully_evaluated"

    save_rows(rows)

    evaluations = []
    for row in rows:
        for horizon, detail in (row.get("outcomes") or {}).items():
            if isinstance(detail, dict) and detail.get("status") == "evaluated":
                evaluations.append({
                    "symbol": row.get("symbol"),
                    "signal_timestamp": row.get("signal_timestamp"),
                    "horizon": horizon,
                    "final_score": row.get("final_score"),
                    **detail,
                })

    quality_summary = outcome_summary(evaluations)

    payload = {
        "updated_at": now_iso(),
        "version": "day_trade_shadow_evaluator_v3_separated_outcomes",
        "eligible_for_performance_tuning": False,
        "status": "research_only",
        "safety": {
            "orders_enabled": False,
            "broker_api_called": False,
            "personal_cash_action_allowed": False,
            "automatic_threshold_change_allowed": False,
            "manual_review_required": True,
        },
        "summary": {
            "signals_logged": len(rows),
            "evaluated_outcome_records": len(evaluations),
            "evaluated_now": evaluated_now,
            "pending_signals": sum(1 for row in rows if row.get("status") != "fully_evaluated"),
            **quality_summary,
            "invalid_signals": invalid_signals,
            "errors": errors,
        },
        "evaluations": evaluations[-100:],
        "notes": [
            "Outcome labels are research observations only.",
            "Legacy outcomes remain in history but are excluded from performance summaries. New bounded closes are proxies, not fills; tuning remains disabled.",
            "No paper or real order is submitted by this evaluator.",
            "Do not tune thresholds from this sector until enough independent signals mature.",
        ],
    }

    OUT.mkdir(parents=True, exist_ok=True)
    LATEST.write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(json.dumps(payload, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
