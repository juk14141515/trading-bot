"""
Append-only, paper-only decision evidence for Ponder Invest AI.

This module must never alter execution or interrupt the bot. It only records
what the existing bot decided and why, so research can distinguish data,
market-gate, ranking, and risk-manager outcomes.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path("/home/ubuntu/trading-bot")
OUT_DIR = ROOT / "static" / "research"
LEDGER_FILE = OUT_DIR / "evidence_ledger.jsonl"
LATEST_FILE = OUT_DIR / "evidence_ledger_latest.json"
MAX_LATEST_EVENTS = 250


def _safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_safe(item) for item in value]
    return str(value)


def _read_tail(limit: int = MAX_LATEST_EVENTS) -> list[dict[str, Any]]:
    try:
        with LEDGER_FILE.open("r", encoding="utf-8") as handle:
            lines = handle.readlines()[-limit:]
        return [json.loads(line) for line in lines if line.strip()]
    except Exception:
        return []


def log_evidence(event: str, *, symbol: str = "-", reason_code: str = "",
                 reason: str = "", **fields: Any) -> bool:
    """Append a research-only event. Fail closed: never break the bot."""
    try:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": str(event),
            "symbol": str(symbol or "-").upper(),
            "reason_code": str(reason_code or ""),
            "reason": str(reason or ""),
            "execution_mode": "paper_only_observability",
            "changes_execution": False,
            **{str(key): _safe(value) for key, value in fields.items()},
        }
        with LEDGER_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")

        recent = _read_tail()
        counts = Counter(row.get("event", "unknown") for row in recent)
        latest = {
            "updated_at_utc": payload["timestamp_utc"],
            "status": "research_only",
            "execution_changed": False,
            "note": "Append-only observability. This file does not place or modify orders.",
            "recent_event_count": len(recent),
            "recent_event_counts": dict(sorted(counts.items())),
            "recent_events": recent[-50:],
        }
        LATEST_FILE.write_text(json.dumps(latest, indent=2, sort_keys=True), encoding="utf-8")
        return True
    except Exception:
        return False
