"""
market_intelligence_v1.py
Ponder Invest AI — Market Intelligence orchestrator.

Calls the actual functions from each module directly.
Never places orders. Research-only.

Outputs:
  static/research/market_intelligence_latest.json
  static/research/market_intelligence_log.jsonl
"""

from __future__ import annotations

import json
import os
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

OUT_DIR = Path("static/research")
OUT_DIR.mkdir(parents=True, exist_ok=True)
LATEST_OUT = OUT_DIR / "market_intelligence_latest.json"
LOG_OUT = OUT_DIR / "market_intelligence_log.jsonl"

WATCHLIST = [
    "COIN", "TSLA", "NFLX", "UBER", "SNOW", "ADBE", "CRM", "MU",
    "MSFT", "SHOP", "GOOGL", "QCOM", "AMD", "INTC", "AMZN",
    "SPY", "QQQ", "AAPL", "NVDA", "META",
]

TRADE_READY_SCORE = 65
EXTENDED_WAIT_SCORE = 45


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def safe_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2))


def append_log(event: Dict[str, Any]) -> None:
    event.setdefault("ts", utc_now())
    with open(LOG_OUT, "a") as f:
        f.write(json.dumps(event) + "\n")


# ---------------------------------------------------------------------------
# Scanner — uses score_symbol() from market_scanner_v2
# ---------------------------------------------------------------------------
def run_scanner(symbols: List[str]) -> List[Dict]:
    try:
        from market_scanner_v2 import score_symbol
        results = []
        for sym in symbols:
            try:
                r = score_symbol(sym)
                if r:
                    results.append(r)
            except Exception as e:
                append_log({"event": "SCANNER_SYMBOL_ERROR", "symbol": sym, "msg": str(e)})
        results.sort(key=lambda x: x.get("final_score", 0), reverse=True)
        return results
    except Exception as e:
        append_log({"event": "ERROR", "label": "scanner", "msg": str(e), "tb": traceback.format_exc()})
        return []


# ---------------------------------------------------------------------------
# Sell intelligence — uses analyze_symbol() from sell_intelligence_v1
# ---------------------------------------------------------------------------
def run_sell_intelligence(symbols: List[str]) -> Dict:
    try:
        from sell_intelligence_v1 import analyze_symbol
        results = []
        for sym in symbols:
            try:
                r = analyze_symbol(sym)
                if r:
                    results.append(r)
            except Exception as e:
                append_log({"event": "SELL_SYMBOL_ERROR", "symbol": sym, "msg": str(e)})
        results.sort(key=lambda x: x.get("sell_pressure", 0), reverse=True)
        return {
            "sell_candidates": results,
            "top_exit_candidate": results[0] if results else {},
        }
    except Exception as e:
        append_log({"event": "ERROR", "label": "sell_intelligence", "msg": str(e), "tb": traceback.format_exc()})
        return {"error": str(e)}


# ---------------------------------------------------------------------------
# Overnight brief — uses get_move() + get_finnhub_news() from overnight_brief_v1
# ---------------------------------------------------------------------------
def run_overnight_brief() -> Dict:
    try:
        from overnight_brief_v1 import get_move, get_finnhub_news, risk_label, INDEXES, WATCH
        index_moves = []
        for symbol, name in INDEXES.items():
            data = get_move(symbol)
            if data:
                data["name"] = name
                index_moves.append(data)

        movers = []
        for symbol in WATCH:
            data = get_move(symbol)
            if data:
                movers.append(data)

        movers_sorted = sorted(movers, key=lambda x: x["change_1d_pct"], reverse=True)
        market_label, risk_score = risk_label(index_moves)
        news = get_finnhub_news()
        news_impact = max([x.get("impact_score", 0) for x in news], default=0)

        return {
            "market_label": market_label,
            "risk_score": risk_score,
            "index_moves": index_moves,
            "top_strength": movers_sorted[:5],
            "top_weakness": sorted(movers, key=lambda x: x["change_1d_pct"])[:5],
            "news": news,
            "news_impact": news_impact,
        }
    except Exception as e:
        append_log({"event": "ERROR", "label": "overnight_brief", "msg": str(e), "tb": traceback.format_exc()})
        return {"error": str(e), "traceback": traceback.format_exc()}


# ---------------------------------------------------------------------------
# Strategy config — load best_strategy_config_v2.json or fallback
# ---------------------------------------------------------------------------
def load_best_strategy() -> Dict:
    for path in ["best_strategy_config_v2.json", "strategy_config.json"]:
        if os.path.exists(path):
            try:
                with open(path) as f:
                    return json.load(f)
            except Exception:
                pass
    return {"name": "unknown", "params": {}, "score": None, "updated": None}


# ---------------------------------------------------------------------------
# Optimizer top — load top_10_candidates_v2.json produced by scanner
# ---------------------------------------------------------------------------
def load_optimizer_top() -> List[Dict]:
    for path in ["top_10_candidates_v2.json", "market_scanner_results_v2.csv"]:
        if os.path.exists(path):
            try:
                if path.endswith(".json"):
                    with open(path) as f:
                        data = json.load(f)
                    if isinstance(data, list):
                        return data[:10]
                else:
                    import pandas as pd
                    df = pd.read_csv(path)
                    return df.head(10).to_dict(orient="records")
            except Exception:
                pass
    return []


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    append_log({"event": "START"})
    append_log({"event": "WATCHLIST", "symbols": WATCHLIST})

    # 1. Scanner
    print("Running scanner...")
    scanner_top = run_scanner(WATCHLIST)
    append_log({"event": "SCANNER_DONE", "count": len(scanner_top)})

    # 2. Derive trade_ready and extended_wait from scanner results
    trade_ready = [
        s for s in scanner_top
        if s.get("final_score", 0) >= TRADE_READY_SCORE
        and "below" not in s.get("entry_zone", "").lower()
        and "extended" not in s.get("entry_zone", "").lower()
    ]
    extended_wait = [
        s for s in scanner_top
        if EXTENDED_WAIT_SCORE <= s.get("final_score", 0) < TRADE_READY_SCORE
    ]

    # 3. Overnight brief
    print("Running overnight brief...")
    overnight_brief = run_overnight_brief()

    # 4. Sell intelligence
    print("Running sell intelligence...")
    sell_intelligence = run_sell_intelligence(WATCHLIST)

    # 5. Strategy config + optimizer top
    best_strategy = load_best_strategy()
    optimizer_top = load_optimizer_top()
    optimizer_ran = len(optimizer_top) > 0

    payload = {
        "updated_at": utc_now(),
        "optimizer_ran": optimizer_ran,
        "scanner_top": scanner_top,
        "trade_ready": trade_ready,
        "extended_wait": extended_wait,
        "best_strategy": best_strategy,
        "optimizer_top": optimizer_top,
        "overnight_brief": overnight_brief,
        "sell_intelligence": sell_intelligence,
        "output": str(LATEST_OUT),
    }

    safe_write(LATEST_OUT, payload)

    append_log({
        "event": "DONE",
        "trade_ready": len(trade_ready),
        "extended_wait": len(extended_wait),
        "scanner_top": len(scanner_top),
        "output": str(LATEST_OUT),
    })

    print(json.dumps({
        "updated_at": payload["updated_at"],
        "scanner_top_count": len(scanner_top),
        "trade_ready": len(trade_ready),
        "extended_wait": len(extended_wait),
        "optimizer_ran": optimizer_ran,
        "overnight_brief_ok": "error" not in overnight_brief,
        "sell_intelligence_ok": "error" not in sell_intelligence,
        "output": str(LATEST_OUT),
    }, indent=2))


if __name__ == "__main__":
    main()
