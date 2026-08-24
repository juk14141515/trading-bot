"""
market_intelligence_v1.py
Ponder Invest AI — Market Intelligence Layer

Rebuilds static/research/market_intelligence_latest.json every run.
Output keys (matches frozen Aug-7 schema):
  updated_at, optimizer_ran, scanner_top, trade_ready, extended_wait,
  best_strategy, optimizer_top, overnight_brief, sell_intelligence

Safe to run standalone or via cron/scheduler.
Never places orders. Read-only intelligence pass.
"""

from __future__ import annotations

import json
import os
import traceback
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# ── Output paths ──────────────────────────────────────────────────────────────
OUT_DIR = "static/research"
LATEST_OUT = os.path.join(OUT_DIR, "market_intelligence_latest.json")
LOG_OUT    = os.path.join(OUT_DIR, "market_intelligence_log.jsonl")

# ── Fallback watchlist (used when no live candidates file exists) ─────────────
DEFAULT_WATCHLIST = [
    "AAPL", "AMZN", "NVDA", "MSFT", "GOOGL",
    "META", "TSLA", "AMD", "PLTR", "CRWD", "DKNG",
]


# ── Helpers ───────────────────────────────────────────────────────────────────

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_read_json(path: str, default: Any = None) -> Any:
    try:
        if os.path.exists(path):
            with open(path, "r") as fh:
                return json.load(fh)
    except Exception:
        pass
    return default


def safe_write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(payload, fh, indent=2)


def append_log(event: Dict[str, Any]) -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    event.setdefault("ts", utc_now())
    with open(LOG_OUT, "a") as fh:
        fh.write(json.dumps(event) + "\n")


def _err(label: str, exc: Exception) -> Dict[str, str]:
    append_log({"event": "ERROR", "label": label, "msg": str(exc)})
    return {"error": str(exc), "traceback": traceback.format_exc(limit=4)}


# ── Symbol universe ───────────────────────────────────────────────────────────

def _extract_symbols(data: Any) -> List[str]:
    """Pull ticker strings out of various JSON shapes."""
    symbols: List[str] = []
    if isinstance(data, dict):
        data = (
            data.get("candidates")
            or data.get("top_candidates")
            or data.get("symbols")
            or []
        )
    if isinstance(data, list):
        for item in data:
            if isinstance(item, str):
                symbols.append(item.upper())
            elif isinstance(item, dict):
                sym = item.get("symbol") or item.get("ticker")
                if sym:
                    symbols.append(str(sym).upper())
    return symbols


def get_watchlist(limit: int = 20) -> List[str]:
    symbols: List[str] = []
    symbols.extend(_extract_symbols(safe_read_json("top_10_candidates_v2.json", [])))
    symbols.extend(_extract_symbols(safe_read_json("top_10_candidates_v1.json", [])))
    # pull open positions from bot_status
    status = safe_read_json("bot_status.json", {})
    for pos in (status.get("positions_detail") or status.get("open_positions") or []):
        if isinstance(pos, dict):
            sym = pos.get("symbol") or pos.get("ticker")
            if sym:
                symbols.append(str(sym).upper())
    symbols.extend(DEFAULT_WATCHLIST)
    seen: set = set()
    deduped: List[str] = []
    for s in symbols:
        s = s.strip().upper()
        if s and s not in seen:
            seen.add(s)
            deduped.append(s)
    return deduped[:limit]


# ── Intelligence modules (each wrapped so one failure can't kill the run) ─────

def _run_scanner(symbols: List[str]) -> Dict[str, Any]:
    """Top scanner picks via market_scanner_v2 (falls back to v1)."""
    try:
        try:
            from market_scanner_v2 import run_scanner
        except ImportError:
            from market_scanner_v1 import run_scanner  # type: ignore
        result = run_scanner(symbols) if symbols else run_scanner()
        if isinstance(result, list):
            return {"top": result[:10], "count": len(result)}
        if isinstance(result, dict):
            picks = result.get("top") or result.get("results") or result.get("candidates") or []
            return {"top": picks[:10], "count": len(picks), "raw": result}
        return {"top": [], "count": 0}
    except Exception as exc:
        return _err("scanner", exc)


def _run_optimizer() -> Dict[str, Any]:
    """Strategy optimizer — fast variant preferred."""
    try:
        try:
            from strategy_optimizer_v2_fast import run_optimizer
            result = run_optimizer()
            return {"ran": True, "result": result}
        except ImportError:
            pass
        from strategy_optimizer_v1 import run_optimizer as run_opt_v1  # type: ignore
        result = run_opt_v1()
        return {"ran": True, "result": result}
    except Exception as exc:
        return _err("optimizer", exc)


def _best_strategy() -> Dict[str, Any]:
    """Load persisted best_strategy_config, enrich with optimizer top."""
    cfg = safe_read_json("best_strategy_config_v2.json") or safe_read_json("strategy_config.json") or {}
    if not cfg:
        return {"error": "no strategy config found"}
    return {
        "name":    cfg.get("strategy_name") or cfg.get("name", "unknown"),
        "params":  cfg.get("params") or cfg.get("best_params") or {},
        "score":   cfg.get("score") or cfg.get("best_score"),
        "updated": cfg.get("updated_at") or cfg.get("timestamp"),
    }


def _run_overnight_brief() -> Dict[str, Any]:
    try:
        from overnight_brief_v1 import build_overnight_brief
        result = build_overnight_brief()
        return result if isinstance(result, dict) else {"summary": str(result)}
    except Exception as exc:
        return _err("overnight_brief", exc)


def _run_sell_intelligence(symbols: List[str]) -> Dict[str, Any]:
    try:
        from sell_intelligence_v1 import build_sell_intelligence
        result = build_sell_intelligence(symbols)
        return result if isinstance(result, dict) else {"output": result}
    except Exception as exc:
        return _err("sell_intelligence", exc)


def _trade_ready_symbols(scanner_top: List[Any]) -> List[str]:
    """Symbols from scanner that cleared all filters (score >= threshold)."""
    ready = []
    for item in scanner_top:
        if not isinstance(item, dict):
            continue
        score = float(item.get("score") or item.get("final_score") or 0)
        trend = str(item.get("trend") or "").lower()
        if score >= 65 and trend == "bullish":
            sym = item.get("symbol") or item.get("ticker")
            if sym:
                ready.append(str(sym).upper())
    return ready


def _extended_wait_symbols(scanner_top: List[Any]) -> List[str]:
    """Symbols that scored well but not quite trade-ready — worth watching."""
    waiting = []
    for item in scanner_top:
        if not isinstance(item, dict):
            continue
        score = float(item.get("score") or item.get("final_score") or 0)
        sym   = item.get("symbol") or item.get("ticker")
        if 45 <= score < 65 and sym:
            waiting.append(str(sym).upper())
    return waiting


# ── Main ──────────────────────────────────────────────────────────────────────

def run_market_intelligence() -> Dict[str, Any]:
    append_log({"event": "START"})

    symbols = get_watchlist()
    append_log({"event": "WATCHLIST", "symbols": symbols})

    # 1. Scanner
    scanner_result  = _run_scanner(symbols)
    scanner_top     = scanner_result.get("top") or []

    # 2. Optimizer
    optimizer_result = _run_optimizer()
    optimizer_top    = []
    if isinstance(optimizer_result.get("result"), dict):
        optimizer_top = (
            optimizer_result["result"].get("top_symbols")
            or optimizer_result["result"].get("top")
            or []
        )
    elif isinstance(optimizer_result.get("result"), list):
        optimizer_top = optimizer_result["result"][:10]

    # 3. Best strategy config
    best_strategy = _best_strategy()

    # 4. Overnight brief
    overnight_brief = _run_overnight_brief()

    # 5. Sell intelligence
    sell_intelligence = _run_sell_intelligence(symbols)

    # 6. Derived lists
    trade_ready   = _trade_ready_symbols(scanner_top)
    extended_wait = _extended_wait_symbols(scanner_top)

    payload: Dict[str, Any] = {
        "updated_at":        utc_now(),
        "optimizer_ran":     optimizer_result.get("ran", False),
        "scanner_top":       scanner_top,
        "trade_ready":       trade_ready,
        "extended_wait":     extended_wait,
        "best_strategy":     best_strategy,
        "optimizer_top":     optimizer_top,
        "overnight_brief":   overnight_brief,
        "sell_intelligence": sell_intelligence,
    }

    safe_write_json(LATEST_OUT, payload)
    append_log({"event": "DONE", "trade_ready": trade_ready, "output": LATEST_OUT})

    return payload


if __name__ == "__main__":
    result = run_market_intelligence()
    print(json.dumps({
        "updated_at":    result["updated_at"],
        "trade_ready":   result["trade_ready"],
        "extended_wait": result["extended_wait"],
        "optimizer_ran": result["optimizer_ran"],
        "output":        LATEST_OUT,
    }, indent=2))
