"""High-risk intraday shadow sector for research only.

This module never imports bot.py and never calls a broker or order API.
It creates long-only intraday shadow plans from the existing scanner feed.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "static" / "research"
OUT.mkdir(parents=True, exist_ok=True)

SCANNER = OUT / "market_intelligence_latest.json"
REGIME = OUT / "market_regime_filter_latest.json"
LATEST = OUT / "day_trade_shadow_sector_latest.json"
HISTORY = ROOT / "research_data" / "day_trade_shadow_signals.jsonl"

MAX_ACTIVE_SIGNALS = 2
MIN_FINAL_SCORE = 78.0
MIN_ENTRY_SCORE = 75.0
SYMBOL_COOLDOWN_MINUTES = 120

STOP_REFERENCE_PCT = -1.25
TARGET_REFERENCE_PCT = 2.25
MAX_HOLD_MINUTES = 120


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now_utc().isoformat(timespec="seconds")


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text()) if path.exists() else default
    except Exception:
        return default


def as_float(value, default=None):
    try:
        if value in (None, "", "None"):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def market_is_open() -> bool:
    eastern = now_utc().astimezone(ZoneInfo("America/New_York"))
    if eastern.weekday() >= 5:
        return False
    minutes = eastern.hour * 60 + eastern.minute
    return (9 * 60 + 30) <= minutes < (16 * 60)


def extract_price(row):
    for key in ("price", "current_price", "last_price", "close"):
        value = as_float(row.get(key))
        if value and value > 0:
            return value
    return None


def recent_signal_symbols(records):
    cutoff = now_utc().timestamp() - (SYMBOL_COOLDOWN_MINUTES * 60)
    active = set()
    for row in records:
        if not isinstance(row, dict):
            continue
        try:
            ts = datetime.fromisoformat(str(row.get("signal_timestamp")).replace("Z", "+00:00"))
            if ts.timestamp() >= cutoff:
                active.add(str(row.get("symbol", "")).upper())
        except Exception:
            continue
    return active


def load_history():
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


def main():
    scanner = read_json(SCANNER, {})
    regime = read_json(REGIME, {})
    candidates = scanner.get("trade_ready", []) if isinstance(scanner, dict) else []
    history = load_history()
    recent_symbols = recent_signal_symbols(history)

    skipped = []
    signals = []

    if not market_is_open():
        skipped.append("Market closed. No new intraday shadow plans created.")
    else:
        for row in candidates:
            if not isinstance(row, dict):
                continue

            symbol = str(row.get("symbol") or "").upper()
            final_score = as_float(row.get("final_score"), 0.0) or 0.0
            entry_score = as_float(row.get("entry_score"), 0.0) or 0.0
            price = extract_price(row)

            if not symbol:
                continue
            if symbol in recent_symbols:
                skipped.append(f"{symbol}: symbol cooldown active")
                continue
            if final_score < MIN_FINAL_SCORE:
                skipped.append(f"{symbol}: final score {final_score} below {MIN_FINAL_SCORE}")
                continue
            if entry_score < MIN_ENTRY_SCORE:
                skipped.append(f"{symbol}: entry score {entry_score} below {MIN_ENTRY_SCORE}")
                continue
            if price is None:
                skipped.append(f"{symbol}: scanner has no usable current price")
                continue

            timestamp = now_iso()
            signal = {
                "id": f"daytrade-{symbol}-{timestamp.replace(':', '').replace('+00:00', 'Z')}",
                "signal_timestamp": timestamp,
                "sector": "high_risk_intraday_shadow",
                "symbol": symbol,
                "direction": "long_only_shadow",
                "entry_reference_price": round(price, 4),
                "final_score": round(final_score, 2),
                "entry_score": round(entry_score, 2),
                "entry_zone": row.get("entry_zone"),
                "label": row.get("label"),
                "risk_template": {
                    "reference_stop_pct": STOP_REFERENCE_PCT,
                    "reference_target_pct": TARGET_REFERENCE_PCT,
                    "max_hold_minutes": MAX_HOLD_MINUTES,
                    "evaluation_horizons_minutes": [30, 60, 120],
                },
                "status": "pending_evaluation",
                "research_only": True,
                "orders_enabled": False,
                "personal_cash_action_allowed": False,
                "why": (
                    "High-score scanner candidate captured for isolated intraday "
                    "shadow evaluation. This is not an order or allocation instruction."
                ),
            }
            signals.append(signal)
            recent_symbols.add(symbol)

            if len(signals) >= MAX_ACTIVE_SIGNALS:
                break

    if signals:
        HISTORY.parent.mkdir(parents=True, exist_ok=True)
        with HISTORY.open("a") as handle:
            for signal in signals:
                handle.write(json.dumps(signal, sort_keys=True) + "\n")

    payload = {
        "updated_at": now_iso(),
        "version": "day_trade_shadow_sector_v1",
        "status": "research_only",
        "sector": "high_risk_intraday_shadow",
        "safety": {
            "orders_enabled": False,
            "broker_api_called": False,
            "paper_orders_enabled": False,
            "real_orders_enabled": False,
            "personal_cash_action_allowed": False,
            "automatic_threshold_change_allowed": False,
            "manual_review_required": True,
        },
        "operating_limits": {
            "direction": "long_only",
            "max_new_signals_per_run": MAX_ACTIVE_SIGNALS,
            "symbol_cooldown_minutes": SYMBOL_COOLDOWN_MINUTES,
            "minimum_final_score": MIN_FINAL_SCORE,
            "minimum_entry_score": MIN_ENTRY_SCORE,
            "reference_stop_pct": STOP_REFERENCE_PCT,
            "reference_target_pct": TARGET_REFERENCE_PCT,
            "max_hold_minutes": MAX_HOLD_MINUTES,
        },
        "market_open": market_is_open(),
        "market_regime": regime.get("regime") if isinstance(regime, dict) else None,
        "scanner_trade_ready_count": len(candidates),
        "new_shadow_signals": signals,
        "skipped": skipped[:50],
        "notes": [
            "Separate high-risk intraday shadow sector.",
            "Plans are evaluated only; they cannot submit paper or real orders.",
            "Do not change the existing bot threshold or personal cash from this output.",
        ],
    }

    LATEST.write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(json.dumps(payload, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
