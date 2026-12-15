"""Bounded strategy discovery on completed bars, never an execution engine."""

import hashlib
import json
import math
import sqlite3
import statistics
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


VERSION = "strategy-lab-v1"
ASSUMPTIONS = {"fee_bps_per_side": 1, "slippage_bps_per_side": 10,
               "simulated_initial_cash": 10000, "allocation_fraction": 0.2,
               "minimum_validation_trades": 3, "automatic_promotion": False}
CANDIDATES = [
    {"id": "trend-" + str(fast) + "-" + str(slow), "family": "trend", "fast": fast, "slow": slow}
    for fast, slow in ((5, 20), (10, 30), (10, 40))
] + [
    {"id": "breakout-" + str(window), "family": "breakout", "window": window}
    for window in (10, 20, 40)
] + [
    {"id": "reversion-" + str(window), "family": "reversion", "window": window, "band": 0.02}
    for window in (10, 20, 40)
]


def packed(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


def aware(value):
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("Aware timestamps required")
    return stamp.astimezone(timezone.utc)


def numeric(value):
    if isinstance(value, bool):
        raise ValueError("Explicit numeric data required")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError("Positive finite prices required")
    return result


def validate_dataset(dataset, now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Aware current time required")
    required = {"schema", "symbol", "provider", "feed", "adjustment", "availability_basis", "bars"}
    if not isinstance(dataset, dict) or set(dataset) != required or type(dataset["schema"]) is not int or dataset["schema"] != 1:
        raise ValueError("Unexpected dataset schema")
    for key in ("symbol", "provider", "feed", "adjustment"):
        if not isinstance(dataset[key], str) or not 1 <= len(dataset[key]) <= 80:
            raise ValueError("Explicit bounded source metadata required")
    if dataset["availability_basis"] not in ("historical_bar_close_assumption", "recorded_availability"):
        raise ValueError("Explicit availability basis required")
    bars = dataset["bars"]
    if not isinstance(bars, list) or not 240 <= len(bars) <= 50000:
        raise ValueError("240 to 50000 completed bars required")
    result, previous_close = [], None
    for row in bars:
        if not isinstance(row, dict) or set(row) != {"open_time", "close_time", "available_at", "open", "high", "low", "close"}:
            raise ValueError("Explicit OHLC and availability times required")
        start, end, available = (aware(row[key]) for key in ("open_time", "close_time", "available_at"))
        if not start < end <= available <= now or (previous_close is not None and start < previous_close):
            raise ValueError("Incomplete, overlapping, future or reordered bars")
        prices = {key: numeric(row[key]) for key in ("open", "high", "low", "close")}
        if not prices["low"] <= min(prices["open"], prices["close"]) <= max(prices["open"], prices["close"]) <= prices["high"]:
            raise ValueError("Inconsistent OHLC")
        result.append(dict(prices, open_time=start.isoformat(), close_time=end.isoformat(), available_at=available.isoformat()))
        previous_close = end
    return dict(dataset, bars=result)


def signal(history, candidate):
    closes = [row["close"] for row in history]
    if candidate["family"] == "trend":
        fast, slow = candidate["fast"], candidate["slow"]
        return len(closes) >= slow and closes[-1] > statistics.fmean(closes[-fast:]) > statistics.fmean(closes[-slow:])
    window = candidate["window"]
    if len(history) < window + 1:
        return False
    if candidate["family"] == "breakout":
        return closes[-1] > max(row["high"] for row in history[-window - 1:-1])
    return closes[-1] < statistics.fmean(closes[-window:]) * (1 - candidate["band"])


def regime(history):
    if len(history) < 21:
        return "insufficient_history"
    closes = [row["close"] for row in history[-21:]]
    returns = [later / earlier - 1 for earlier, later in zip(closes, closes[1:])]
    volatility = statistics.pstdev(returns)
    movement = closes[-1] / closes[0] - 1
    direction = "uptrend" if movement > 0.02 else "downtrend" if movement < -0.02 else "range"
    return direction + ("_volatile" if volatility > 0.02 else "_calm")


def simulate(bars, start, end, candidate, *, cost_multiplier=1):
    if not 0 <= start < end <= len(bars):
        raise ValueError("Invalid chronological slice")
    cash, quantity = float(ASSUMPTIONS["simulated_initial_cash"]), 0.0
    peak, maximum_drawdown, entry = cash, 0.0, None
    trades, condition_counts = [], {}
    fee = ASSUMPTIONS["fee_bps_per_side"] / 10000 * cost_multiplier
    slip = ASSUMPTIONS["slippage_bps_per_side"] / 10000 * cost_multiplier

    def close_position(price, stamp, reason):
        nonlocal cash, quantity, entry
        proceeds = quantity * price * (1 - fee)
        cash += proceeds
        trades.append({"entry_at": entry["at"], "exit_at": stamp,
                       "entry_cost": entry["cost"], "exit_proceeds": proceeds,
                       "simulated_net_pnl": proceeds - entry["cost"],
                       "entry_condition": entry["condition"], "exit_reason": reason})
        quantity, entry = 0.0, None

    for index in range(start, end):
        bar = bars[index]
        history = [row for row in bars[max(0, index - 80):index] if row["available_at"] <= bar["open_time"]]
        condition = regime(history)
        condition_counts[condition] = condition_counts.get(condition, 0) + 1
        wanted = signal(history, candidate)
        if quantity and not wanted:
            close_position(bar["open"] * (1 - slip), bar["open_time"], "next_bar_signal_exit")
        elif not quantity and wanted:
            cost = cash * ASSUMPTIONS["allocation_fraction"]
            quantity = cost / (bar["open"] * (1 + slip) * (1 + fee))
            cash -= cost
            entry = {"at": bar["open_time"], "cost": cost, "condition": condition}
        nav = cash + quantity * bar["close"]
        peak = max(peak, nav)
        maximum_drawdown = max(maximum_drawdown, (peak - nav) / peak)
    if quantity:
        close_position(bars[end - 1]["close"] * (1 - slip), bars[end - 1]["close_time"], "modeled_terminal_liquidation")
        maximum_drawdown = max(maximum_drawdown, (peak - cash) / peak)
    conditions = {}
    for trade in trades:
        summary = conditions.setdefault(trade["entry_condition"], {"trades": 0, "losses": 0, "simulated_net_pnl": 0.0})
        summary["trades"] += 1
        summary["losses"] += int(trade["simulated_net_pnl"] < 0)
        summary["simulated_net_pnl"] += trade["simulated_net_pnl"]
    return {"simulated_return_pct": (cash / ASSUMPTIONS["simulated_initial_cash"] - 1) * 100,
            "sampled_max_drawdown_pct": maximum_drawdown * 100,
            "closed_trades": len(trades), "trades": trades[:100],
            "trade_details_truncated": len(trades) > 100,
            "condition_bar_counts": condition_counts, "condition_results": conditions}


def build_report(dataset, now=None):
    now = now or datetime.now(timezone.utc)
    dataset = validate_dataset(dataset, now)
    bars, count = dataset["bars"], len(dataset["bars"])
    training_end, validation_end = int(count * 0.6), int(count * 0.8)
    evaluated = []
    for candidate in CANDIDATES:
        training = simulate(bars, 0, training_end, candidate)
        validation = simulate(bars, training_end, validation_end, candidate)
        score = validation["simulated_return_pct"] - validation["sampled_max_drawdown_pct"]
        eligible = validation["closed_trades"] >= ASSUMPTIONS["minimum_validation_trades"]
        evaluated.append({"candidate": candidate, "training": training, "validation": validation,
                          "selection_score": score, "eligible": eligible})
    eligible = [row for row in evaluated if row["eligible"]]
    selected = max(eligible, key=lambda row: (row["selection_score"], row["candidate"]["id"])) if eligible else None
    holdout = simulate(bars, validation_end, count, selected["candidate"]) if selected else None
    stress = simulate(bars, validation_end, count, selected["candidate"], cost_multiplier=2) if selected else None
    notes = []
    for trade in (holdout or {}).get("trades", []):
        if trade["simulated_net_pnl"] < 0:
            notes.append({"recorded_at": now.isoformat(), "category": "simulated_holdout_loss",
                          "candidate": selected["candidate"]["id"], "evidence": trade,
                          "uncertainty": "One modeled trade does not identify causality or a general rule.",
                          "next_experiment": "Test the condition filter on a new, disjoint future holdout.",
                          "automatic_change": False})
    return {"schema": 1, "version": VERSION, "observed_at": now.isoformat(),
            "status": "REVIEW_REQUIRED" if selected else "INSUFFICIENT_VALIDATION_TRADES",
            "symbol": dataset["symbol"], "dataset_sha256": digest(dataset),
            "source": {key: dataset[key] for key in ("provider", "feed", "adjustment", "availability_basis")},
            "split": {"training_bars": training_end, "validation_bars": validation_end - training_end,
                      "holdout_bars": count - validation_end, "holdout_start": bars[validation_end]["open_time"],
                      "holdout_end": bars[-1]["close_time"]},
            "assumptions": ASSUMPTIONS, "candidates": evaluated,
            "selected_for_review": selected["candidate"] if selected else None,
            "holdout": holdout, "double_cost_stress": stress, "learning_notes": notes,
            "execution_enabled": False, "automatic_promotion": False,
            "limitations": ["Retrospective simulation, not reconciled broker performance.",
                            "No claim of a statistically significant edge or future profitability.",
                            "Survivorship, corporate actions and historical availability require source review.",
                            "Drawdown is sampled at bar closes; gaps and intrabar losses can be larger.",
                            "No shorting, margin, news causality model or external AI provider.",
                            "Terminal liquidation is a modeling convention, not a historical fill."]}


def run_once(dataset, database, now=None):
    normalized = validate_dataset(dataset, now)
    dataset_hash = digest(normalized)
    policy_hash = digest({"version": VERSION, "assumptions": ASSUMPTIONS, "candidates": CANDIDATES})
    path = Path(database)
    if path.is_symlink():
        raise ValueError("Research database must not be a symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=2)) as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS experiments (dataset TEXT PRIMARY KEY, policy TEXT NOT NULL, symbol TEXT NOT NULL, holdout_start TEXT NOT NULL, holdout_end TEXT NOT NULL, report TEXT NOT NULL)")
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        try:
            existing = connection.execute("SELECT policy,report FROM experiments WHERE dataset=?", (dataset_hash,)).fetchone()
            if existing:
                if existing[0] != policy_hash:
                    raise ValueError("Holdout already exposed under a different experiment policy")
                connection.rollback()
                return dict(json.loads(existing[1]), cached=True)
            bars = normalized["bars"]
            start, end = bars[int(len(bars) * 0.8)]["open_time"], bars[-1]["close_time"]
            overlap = connection.execute("SELECT 1 FROM experiments WHERE symbol=? AND holdout_start<=? AND holdout_end>=?", (normalized["symbol"], end, start)).fetchone()
            if overlap:
                raise ValueError("New experiment overlaps an already exposed holdout for this symbol")
            report = build_report(normalized, now)
            connection.execute("INSERT INTO experiments VALUES (?,?,?,?,?,?)", (dataset_hash, policy_hash, normalized["symbol"], start, end, packed(report)))
            connection.commit()
            return dict(report, cached=False)
        except Exception:
            connection.rollback()
            raise
