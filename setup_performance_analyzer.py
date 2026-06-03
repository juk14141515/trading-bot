"""
setup_performance_analyzer.py
Research-only setup performance analyzer for Ponder Invest AI.

Purpose:
- Read trade_history.csv.
- Group completed trades by setup label.
- Estimate win rate, average return, total PnL, trade count, and average hold time.
- Write dashboard-ready JSON.

Inputs:
- trade_history.csv

Outputs:
- static/research/setup_performance_breakdown_latest.json

Safety:
- Research-only.
- Does not place trades.
- Does not modify live trading logic.
"""

from __future__ import annotations

import csv
import json
import os
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List

TRADE_FILE = "trade_history.csv"
OUT_FILE = "static/research/setup_performance_breakdown_latest.json"


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(str(value).replace("%", "").replace(",", ""))
    except Exception:
        return default


def _parse_time(value: Any):
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(text[:26], fmt)
        except Exception:
            pass
    return None


def _extract_setup(reason: str) -> str:
    text = str(reason or "")
    marker = "setup="
    if marker in text:
        tail = text.split(marker, 1)[1]
        return tail.split("|", 1)[0].strip() or "unknown"
    if "day_trade" in text:
        return "day_trade_shadow"
    if "breakout" in text:
        return "breakout"
    if "momentum" in text:
        return "momentum"
    return "current_bot"


def load_rows(path: str = TRADE_FILE) -> List[Dict[str, Any]]:
    if not os.path.exists(path):
        return []
    with open(path, "r", newline="") as f:
        return list(csv.DictReader(f))


def analyze_setup_performance(path: str = TRADE_FILE) -> Dict[str, Any]:
    rows = load_rows(path)
    by_setup = defaultdict(list)

    for row in rows:
        side = str(row.get("side", "")).lower()
        if side != "sell":
            continue

        reason = row.get("reason", "")
        setup = _extract_setup(reason)
        pnl = _num(row.get("pnl"))
        pnl_pct = _num(row.get("pnl_pct"))
        opened = _parse_time(row.get("entry_time") or row.get("opened_at") or "")
        closed = _parse_time(row.get("timestamp") or row.get("exit_time") or "")
        hold_minutes = None
        if opened and closed:
            hold_minutes = max(0, (closed - opened).total_seconds() / 60)

        by_setup[setup].append({"pnl": pnl, "pnl_pct": pnl_pct, "hold_minutes": hold_minutes})

    breakdown = []
    for setup, trades in by_setup.items():
        count = len(trades)
        wins = [t for t in trades if t["pnl"] > 0]
        losses = [t for t in trades if t["pnl"] < 0]
        total_pnl = sum(t["pnl"] for t in trades)
        avg_pnl = total_pnl / count if count else 0
        avg_pct = sum(t["pnl_pct"] for t in trades) / count if count else 0
        holds = [t["hold_minutes"] for t in trades if t["hold_minutes"] is not None]
        avg_hold = sum(holds) / len(holds) if holds else None
        gross_win = sum(t["pnl"] for t in wins)
        gross_loss = abs(sum(t["pnl"] for t in losses))
        profit_factor = gross_win / gross_loss if gross_loss else (gross_win if gross_win else 0)

        breakdown.append({
            "setup": setup,
            "trade_count": count,
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round((len(wins) / count) * 100, 2) if count else 0,
            "total_pnl": round(total_pnl, 2),
            "avg_pnl": round(avg_pnl, 2),
            "avg_pnl_pct": round(avg_pct * 100, 2),
            "avg_hold_minutes": round(avg_hold, 2) if avg_hold is not None else None,
            "profit_factor": round(profit_factor, 2),
        })

    breakdown.sort(key=lambda x: (x["total_pnl"], x["win_rate"]), reverse=True)

    payload = {
        "research_only": True,
        "source": path,
        "setup_count": len(breakdown),
        "setups": breakdown,
    }

    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    with open(OUT_FILE, "w") as f:
        json.dump(payload, f, indent=2)
    return payload


if __name__ == "__main__":
    print(json.dumps(analyze_setup_performance(), indent=2))
