"""
run_research_cycle.py
Research-only orchestrator for Ponder Invest AI.

Purpose:
- Refresh research intelligence outputs.
- Keep stakeholder, conviction, smart-money, and simulation layers warm.
- Never place orders.
- Never modify live execution logic.

Inputs:
- top_10_candidates_v2.json if present
- current bot/research files if present
- optional stakeholder CSVs in data/

Outputs:
- static/research/research_cycle_latest.json
- static/research/research_cycle_log.jsonl
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Dict, List

OUT_DIR = "static/research"
LATEST_OUT = os.path.join(OUT_DIR, "research_cycle_latest.json")
LOG_OUT = os.path.join(OUT_DIR, "research_cycle_log.jsonl")

DEFAULT_SYMBOLS = ["AAPL", "AMZN", "NVDA", "MSFT", "GOOGL", "META", "TSLA", "AMD", "PLTR", "CRWD", "DKNG"]


def utc_now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


def safe_read_json(path: str, default: Any = None) -> Any:
    try:
        if os.path.exists(path):
            with open(path, "r") as f:
                return json.load(f)
    except Exception:
        pass
    return default


def safe_write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(payload, f, indent=2)


def append_log(event: Dict[str, Any]) -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    event.setdefault("timestamp", utc_now())
    with open(LOG_OUT, "a") as f:
        f.write(json.dumps(event) + "\n")


def extract_symbols_from_candidates() -> List[str]:
    candidates = safe_read_json("top_10_candidates_v2.json", [])
    symbols = []

    if isinstance(candidates, dict):
        candidates = candidates.get("candidates") or candidates.get("top_candidates") or []

    if isinstance(candidates, list):
        for item in candidates:
            if isinstance(item, str):
                symbols.append(item.upper())
            elif isinstance(item, dict):
                sym = item.get("symbol") or item.get("ticker")
                if sym:
                    symbols.append(str(sym).upper())

    return symbols


def extract_symbols_from_positions() -> List[str]:
    status = safe_read_json("bot_status.json", {})
    symbols = []

    positions = status.get("positions_detail") or status.get("open_positions") or []
    if isinstance(positions, list):
        for item in positions:
            if isinstance(item, dict):
                sym = item.get("symbol") or item.get("ticker")
                if sym:
                    symbols.append(str(sym).upper())

    return symbols


def get_symbol_universe(limit: int = 25) -> List[str]:
    symbols = []
    symbols.extend(extract_symbols_from_candidates())
    symbols.extend(extract_symbols_from_positions())
    symbols.extend(DEFAULT_SYMBOLS)

    deduped = []
    seen = set()
    for sym in symbols:
        sym = str(sym).upper().strip()
        if sym and sym not in seen:
            seen.add(sym)
            deduped.append(sym)

    return deduped[:limit]


def run_symbol_research(symbol: str) -> Dict[str, Any]:
    result = {"symbol": symbol, "research_only": True}

    try:
        from stakeholder_pipeline_v2 import build_stakeholder_snapshot
        stakeholder = build_stakeholder_snapshot(symbol)
        result["stakeholder"] = stakeholder
    except Exception as e:
        result["stakeholder_error"] = str(e)

    try:
        from smart_money_cluster import build_cluster
        st = result.get("stakeholder", {})
        cluster = build_cluster(
            insider=st.get("insider", {}),
            institutional=st.get("institutional", {}),
            politician=st.get("politician", {}),
            options=st.get("options", {}),
        )
        result["smart_money_cluster"] = cluster
    except Exception as e:
        result["cluster_error"] = str(e)

    try:
        from conviction_engine_v1 import build_conviction
        stakeholder_score = float(result.get("stakeholder", {}).get("stakeholder_score", 0))
        conviction = build_conviction(stakeholder_score=stakeholder_score, setup_score=50, adaptive_bonus=0)
        result["conviction"] = conviction
    except Exception as e:
        result["conviction_error"] = str(e)

    return result


def build_leaderboard(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    board = []
    for row in results:
        stakeholder_score = row.get("stakeholder", {}).get("stakeholder_score", 0)
        conviction_score = row.get("conviction", {}).get("conviction_score", 0)
        board.append({
            "symbol": row.get("symbol"),
            "stakeholder_score": stakeholder_score,
            "conviction_score": conviction_score,
            "cluster": row.get("smart_money_cluster", {}).get("cluster_conviction", "LOW"),
        })
    board.sort(key=lambda x: (float(x.get("conviction_score") or 0), float(x.get("stakeholder_score") or 0)), reverse=True)
    return board


def run_research_cycle() -> Dict[str, Any]:
    append_log({"event": "START"})
    symbols = get_symbol_universe()
    results = []

    for symbol in symbols:
        append_log({"event": "SYMBOL_START", "symbol": symbol})
        row = run_symbol_research(symbol)
        results.append(row)
        append_log({"event": "SYMBOL_DONE", "symbol": symbol})

    leaderboard = build_leaderboard(results)

    payload = {
        "timestamp": utc_now(),
        "research_only": True,
        "symbols": symbols,
        "leaderboard": leaderboard,
        "results": results,
        "note": "Research cycle only. Does not place or modify trades.",
    }

    safe_write_json(LATEST_OUT, payload)
    safe_write_json(os.path.join(OUT_DIR, "stakeholder_research_leaderboard_latest.json"), leaderboard)
    append_log({"event": "WRITE_OUTPUTS", "count": len(results)})
    append_log({"event": "DONE"})
    return payload


if __name__ == "__main__":
    data = run_research_cycle()
    print(json.dumps({
        "research_only": True,
        "symbols_processed": len(data.get("symbols", [])),
        "top": data.get("leaderboard", [])[:5],
        "output": LATEST_OUT,
    }, indent=2))
