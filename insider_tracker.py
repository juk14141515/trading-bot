"""
insider_tracker.py
Research-only insider signal tracker for Ponder Invest AI.

This module intentionally does not place trades. It reads optional local CSV data and
returns conservative insider-buy / insider-sell signals that can be blended into the
stakeholder research layer.

Expected optional CSV path:
    data/insider_trades.csv

Supported columns, flexible names:
    symbol,ticker
    transaction_type,type,transaction
    shares,qty,quantity
    value,amount,dollars
    filing_date,date
"""

from __future__ import annotations

import csv
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List

DEFAULT_INSIDER_FILE = "data/insider_trades.csv"
BUY_WORDS = {"buy", "purchase", "p", "acquisition", "acquired"}
SELL_WORDS = {"sell", "sale", "s", "disposition", "disposed"}


def _parse_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(str(value).replace("$", "").replace(",", "").strip())
    except Exception:
        return default


def _parse_date(value: Any):
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).date()
        except Exception:
            pass
    return None


def _get(row: Dict[str, Any], *names: str, default: str = "") -> str:
    lower = {str(k).lower(): v for k, v in row.items()}
    for name in names:
        if name.lower() in lower:
            return str(lower[name.lower()]).strip()
    return default


def load_insider_rows(path: str = DEFAULT_INSIDER_FILE) -> List[Dict[str, Any]]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", newline="") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def get_insider_signal(symbol: str, lookback_days: int = 90, path: str = DEFAULT_INSIDER_FILE) -> Dict[str, Any]:
    """Return a conservative insider signal for one symbol."""
    symbol = symbol.upper().strip()
    cutoff = datetime.utcnow().date() - timedelta(days=lookback_days)

    buys = 0
    sells = 0
    buy_value = 0.0
    sell_value = 0.0
    recent_rows = []

    for row in load_insider_rows(path):
        row_symbol = _get(row, "symbol", "ticker").upper()
        if row_symbol != symbol:
            continue

        filing_date = _parse_date(_get(row, "filing_date", "date", "transaction_date"))
        if filing_date and filing_date < cutoff:
            continue

        tx_type = _get(row, "transaction_type", "type", "transaction").lower()
        value = _parse_float(_get(row, "value", "amount", "dollars"))
        if value <= 0:
            shares = _parse_float(_get(row, "shares", "qty", "quantity"))
            price = _parse_float(_get(row, "price", "transaction_price"))
            value = shares * price if shares and price else 0.0

        if any(word in tx_type for word in BUY_WORDS):
            buys += 1
            buy_value += value
            recent_rows.append(row)
        elif any(word in tx_type for word in SELL_WORDS):
            sells += 1
            sell_value += value
            recent_rows.append(row)

    insider_buy = buys > 0 and buy_value >= sell_value
    insider_sell = sells > 0 and sell_value > buy_value * 1.25

    confidence = 0
    if buy_value >= 250000:
        confidence += 2
    if buy_value >= 1000000:
        confidence += 2
    if buys >= 2:
        confidence += 1
    if insider_sell:
        confidence -= 2

    return {
        "symbol": symbol,
        "source": "local_csv",
        "lookback_days": lookback_days,
        "insider_buy": insider_buy,
        "insider_sell": insider_sell,
        "buy_count": buys,
        "sell_count": sells,
        "buy_value": round(buy_value, 2),
        "sell_value": round(sell_value, 2),
        "confidence": max(-5, min(5, confidence)),
        "note": "No local insider data found" if not os.path.exists(path) else "Research-only insider signal",
    }
