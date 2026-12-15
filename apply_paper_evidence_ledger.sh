#!/usr/bin/env bash
# Ponder Invest AI: paper-only decision evidence ledger
# Scope: logging/observability only. No strategy, thresholds, sizing, order, or
# real-money configuration changes.

set -euo pipefail
cd /home/ubuntu/trading-bot

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup_dir="backups/evidence_ledger_${stamp}"
mkdir -p "$backup_dir"
cp -a bot.py "$backup_dir/bot.py"

if [ -f evidence_ledger.py ]; then
  cp -a evidence_ledger.py "$backup_dir/evidence_ledger.py"
fi

printf '%s\n' \
  "Purpose: paper-only decision evidence ledger." \
  "Changes: append candidate/gate/risk decision events and preserve actual risk-block reasons." \
  "Explicitly unchanged: scanning logic, filters, thresholds, position sizing, order permissions, broker endpoint, and real-money settings." \
  > "$backup_dir/README.txt"

echo "=== BACKUP CREATED ==="
echo "Backup: $backup_dir"

echo
echo "=== CREATE EVIDENCE LEDGER MODULE ==="
cat > evidence_ledger.py <<'PY'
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
PY

echo
echo "=== APPLY VALIDATED BOT INSTRUMENTATION ==="
venv/bin/python - <<'PY'
from pathlib import Path

path = Path("bot.py")
text = path.read_text()

def replace_once(label, old, new):
    global text
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"STOP | {label}: expected exactly 1 matching block, found {count}")
    text = text.replace(old, new, 1)
    print(f"VALIDATED | {label}")

replace_once(
    "ledger import",
    "from learning_shadow import log_learning_event\n",
    "from learning_shadow import log_learning_event\nfrom evidence_ledger import log_evidence\n",
)

replace_once(
    "market gate evidence",
    '''    if market_trend != "bullish":
        log("SKIP BUY | SPY not bullish")
        set_why_not_trading(
''',
    '''    if market_trend != "bullish":
        log("SKIP BUY | SPY not bullish")
        log_evidence(
            "MARKET_GATE_BLOCKED",
            symbol="SPY",
            reason_code="SPY_NOT_BULLISH",
            reason=f"SPY trend is {market_trend}",
            market_trend=market_trend,
        )
        set_why_not_trading(
''',
)

replace_once(
    "no qualified candidates evidence",
    '''    if len(candidates) == 0:
        set_why_not_trading(
''',
    '''    if len(candidates) == 0:
        log_evidence(
            "NO_QUALIFIED_CANDIDATES",
            reason_code="NO_BULLISH_CANDIDATES",
            reason="Scanner found no bullish candidates that passed current inputs.",
            market_trend=market_trend,
            enhanced_candidate_count=len(enhanced),
        )
        set_why_not_trading(
''',
)

replace_once(
    "candidate rank and top-n evidence",
    '''    for candidate in candidates[:slots_available]:
        symbol = candidate.get("symbol")
''',
    '''    for candidate_rank, candidate in enumerate(candidates, start=1):
        if candidate_rank > slots_available:
            log_evidence(
                "TOP_N_CUTOFF",
                symbol=candidate.get("symbol", "-"),
                reason_code="NO_SLOT_FOR_LOWER_RANK",
                reason="Candidate was ranked below the number of currently available slots.",
                candidate_rank=candidate_rank,
                slots_available=slots_available,
                base_score=candidate.get("score", 0),
            )
            continue

        symbol = candidate.get("symbol")
        log_evidence(
            "QUALIFIED_AND_EVALUATED",
            symbol=symbol,
            candidate_rank=candidate_rank,
            slots_available=slots_available,
            base_score=candidate.get("score", 0),
            trend=candidate.get("trend", "unknown"),
            analyst=candidate.get("analyst", 0),
            news=candidate.get("news", 0),
        )
''',
)

replace_once(
    "actual risk reason in learning log",
    '''            log_learning_event("LEARNING_SHADOW_SKIP_BUY", symbol=symbol, score=final_score if "final_score" in locals() else "", reason="skip buy")
            # LEARNING_SHADOW_SKIP_BUY
            log(f"SKIP BUY | {symbol} | {reason}")
''',
    '''            log_learning_event(
                "LEARNING_SHADOW_SKIP_BUY",
                symbol=symbol,
                score=final_score if "final_score" in locals() else "",
                reason=reason,
                candidate_rank=candidate_rank,
                slots_available=slots_available,
            )
            log_evidence(
                "RISK_BLOCKED",
                symbol=symbol,
                reason_code="RISK_MANAGER_BLOCK",
                reason=reason,
                candidate_rank=candidate_rank,
                slots_available=slots_available,
                base_score=score,
                final_score=final_score,
            )
            # LEARNING_SHADOW_SKIP_BUY
            log(f"SKIP BUY | {symbol} | {reason}")
''',
)

replace_once(
    "paper buy decision evidence",
    '''          log(f"BUY DECISION | {symbol} | score={final_score} | setup={setup}")
          buy(symbol, final_score, entry_reason=entry_reason, setup=setup)
''',
    '''          log(f"BUY DECISION | {symbol} | score={final_score} | setup={setup}")
          log_evidence(
              "PAPER_BUY_DECISION",
              symbol=symbol,
              reason_code="EXISTING_BOT_BUY_PATH",
              reason=entry_reason,
              candidate_rank=candidate_rank,
              slots_available=slots_available,
              base_score=score,
              final_score=final_score,
              setup=setup,
          )
          buy(symbol, final_score, entry_reason=entry_reason, setup=setup)
''',
)

path.write_text(text)
print("UPDATED | bot.py | observability-only instrumentation")
PY

echo
echo "=== COMPILE AND STATIC CONTRACT CHECKS ==="
venv/bin/python -m py_compile bot.py evidence_ledger.py
grep -nE 'from evidence_ledger|MARKET_GATE_BLOCKED|NO_QUALIFIED_CANDIDATES|TOP_N_CUTOFF|RISK_BLOCKED|PAPER_BUY_DECISION' bot.py
grep -nE 'reason=reason|candidate_rank' bot.py | tail -n 30

echo
echo "=== LEDGER WRITE HEALTHCHECK ==="
venv/bin/python - <<'PY'
from evidence_ledger import log_evidence
if not log_evidence(
    "LEDGER_HEALTHCHECK",
    reason_code="POST_INSTALL_VERIFY",
    reason="Installed before bot restart; no execution behavior changed.",
):
    raise SystemExit("STOP | evidence ledger healthcheck failed")
print("OK | evidence ledger writable")
PY

echo
echo "=== RESTART PAPER BOT ONLY ==="
sudo systemctl restart tradebot.service
sleep 3
systemctl is-active tradebot.service
systemctl show tradebot.service --property=MainPID --property=ExecMainStartTimestamp --no-pager

echo
echo "=== POST-INSTALL VERIFICATION ==="
venv/bin/python - <<'PY'
import json
from pathlib import Path

path = Path("static/research/evidence_ledger_latest.json")
if not path.exists():
    raise SystemExit("STOP | ledger latest file missing")
payload = json.loads(path.read_text())
print("status:", payload.get("status"))
print("execution_changed:", payload.get("execution_changed"))
print("recent_event_counts:", payload.get("recent_event_counts"))
print("latest_event:", (payload.get("recent_events") or [{}])[-1])
PY

echo
echo "=== RECENT BOT ERRORS SINCE RESTART ==="
journalctl -u tradebot.service --since "5 minutes ago" --no-pager \
  | grep -Ei 'traceback|error|exception|failed' \
  | tail -n 80 || true

echo
echo "SUCCESS: evidence ledger installed."
echo "Backup retained at: $backup_dir"
echo "No thresholds, sizing, filters, order permissions, endpoints, or real-money settings changed."
