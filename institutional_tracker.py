"""
institutional_tracker.py
Research-only institutional accumulation tracker for Ponder Invest AI.

This reads optional local 13F-style CSV data and creates a conservative signal.
It does not place trades.

Expected optional CSV:
    data/institutional_holdings.csv

Flexible columns:
    symbol,ticker
    manager,fund,institution
    current_value,value,market_value
    previous_value,prior_value,last_value
    change_pct,percent_change
    shares,previous_shares
    filing_date,date,period
"""

from __future__ import annotations

import csv
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List

DEFAULT_FILE = "data/institutional_holdings.csv"


def _get(row: Dict[str, Any], *names: str, default: str = "") -> str:
    lower = {str(k).lower(): v for k, v in row.items()}
    for name in names:
        if name.lower() in lower:
            return str(lower[name.lower()]).strip()
    return default


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(str(value).replace("$", "").replace(",", "").replace("%", "").strip())
    except Exception:
        return default


def _date(value: Any):
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).date()
        except Exception:
            pass
    return None


def load_rows(path: str = DEFAULT_FILE) -> List[Dict[str, Any]]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", newline="") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def get_institutional_signal(symbol: str, lookback_days: int = 180, path: str = DEFAULT_FILE) -> Dict[str, Any]:
    symbol = symbol.upper().strip()
    cutoff = datetime.utcnow().date() - timedelta(days=lookback_days)

    matched = []
    total_current = 0.0
    total_previous = 0.0
    positive_managers = 0
    negative_managers = 0
    manager_names = []

    for row in load_rows(path):
        row_symbol = _get(row, "symbol", "ticker").upper()
        if row_symbol != symbol:
            continue

        filing_date = _date(_get(row, "filing_date", "date", "period"))
        if filing_date and filing_date < cutoff:
            continue

        current_value = _num(_get(row, "current_value", "value", "market_value"))
        previous_value = _num(_get(row, "previous_value", "prior_value", "last_value"))
        change_pct = _num(_get(row, "change_pct", "percent_change"), default=None)

        if change_pct is None and previous_value > 0:
            change_pct = ((current_value - previous_value) / previous_value) * 100
        elif change_pct is None:
            change_pct = 0.0

        total_current += current_value
        total_previous += previous_value

        if change_pct > 2:
            positive_managers += 1
        elif change_pct < -2:
            negative_managers += 1

        name = _get(row, "manager", "fund", "institution", default="unknown")
        if name not in manager_names:
            manager_names.append(name)

        matched.append(row)

    if total_previous > 0:
        institutional_change_pct = ((total_current - total_previous) / total_previous) * 100
    else:
        institutional_change_pct = 0.0

    confidence = 0
    if institutional_change_pct >= 5:
        confidence += 2
    if institutional_change_pct >= 15:
        confidence += 2
    if positive_managers >= 2:
        confidence += 1
    if negative_managers > positive_managers:
        confidence -= 2

    return {
        "symbol": symbol,
        "source": "local_csv",
        "lookback_days": lookback_days,
        "institutional_change_pct": round(institutional_change_pct, 2),
        "manager_count": len(manager_names),
        "positive_managers": positive_managers,
        "negative_managers": negative_managers,
        "top_managers": manager_names[:5],
        "total_current_value": round(total_current, 2),
        "total_previous_value": round(total_previous, 2),
        "confidence": max(-5, min(5, confidence)),
        "note": "No local institutional data found" if not os.path.exists(path) else "Research-only institutional signal",
        "research_only": True,
    }
