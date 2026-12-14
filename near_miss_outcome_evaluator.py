"""Research-only near miss outcome evaluator for Ponder Invest AI.

Evaluates whether near-miss/rejected candidates later became strong performers.
This module NEVER modifies live trading logic, Alpaca execution, thresholds,
or bot.py behavior.

v1.1 adds outcome maturity gates so too-new/future rows are marked pending
instead of being counted as failed near-misses.
v1.2 adds threshold pressure intelligence: safe recommendation-only diagnostics
for small threshold changes using mature rows only.
"""

from __future__ import annotations

import csv
import gzip
import json
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yfinance as yf

ROOT = Path(__file__).resolve().parent
RESEARCH_DATA = ROOT / "research_data"
STATIC_RESEARCH = ROOT / "static" / "research"

INPUT_CSV = RESEARCH_DATA / "near_miss_signals.csv"
OUTCOME_CSV = RESEARCH_DATA / "near_miss_outcomes.csv"
OUTCOME_JSON = STATIC_RESEARCH / "near_miss_outcomes_latest.json"
THRESHOLD_JSON = STATIC_RESEARCH / "threshold_pressure_latest.json"
HISTORY_DIR = RESEARCH_DATA / "history"

WINDOWS = {
    "30m": 30,
    "60m": 60,
    "1d": 1440,
    "3d": 4320,
    "5d": 7200,
}

THRESHOLDS = [70, 72, 75, 78, 80]
BASELINE_THRESHOLD = 80
WINNER_THRESHOLD = 3.0
BAD_SIGNAL_THRESHOLD = -1.0
MIN_EVALUATED_FOR_MEDIUM = 30
MIN_EVALUATED_FOR_HIGH = 100
ARCHIVE_UNAVAILABLE_30M_DAYS = 59
ARCHIVE_UNAVAILABLE_1H_DAYS = 729
ARCHIVE_UNAVAILABLE_1D_DAYS = 729
MAX_YAHOO_FETCH_ROWS_PER_RUN = 40

FIELDS = [
    "symbol",
    "timestamp",
    "score",
    "nearest_threshold",
    "near_miss_type",
    "reason",
    "future_return_30m",
    "future_return_60m",
    "future_return_1d",
    "future_return_3d",
    "future_return_5d",
    "eligible_30m",
    "eligible_60m",
    "eligible_1d",
    "eligible_3d",
    "eligible_5d",
    "mature_windows",
    "pending_windows",
    "evaluation_status",
    "max_mature_future_return",
    "became_winner",
]


def utc_now_dt() -> datetime:
    return datetime.now(timezone.utc)


def utc_now() -> str:
    return utc_now_dt().isoformat(timespec="seconds")


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in (None, ""):
            return default
        return float(value)
    except Exception:
        return default


def safe_bool(value: Any, default: bool = False) -> bool:
    """Parse CSV/JSON truth values without treating 'False' as truthy."""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes", "y", "on"}:
        return True
    if normalized in {"false", "0", "no", "n", "off", ""}:
        return False
    return default


def ensure_dirs() -> None:
    RESEARCH_DATA.mkdir(parents=True, exist_ok=True)
    STATIC_RESEARCH.mkdir(parents=True, exist_ok=True)


def read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    try:
        with path.open(newline="") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def write_csv(rows: List[Dict[str, Any]], path: Path) -> None:
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def snapshot_outcome_csv(path: Path) -> None:
    if not path.exists():
        return
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snapshot_path = HISTORY_DIR / f"near_miss_outcomes_{ts}.csv.gz"
    with path.open("rb") as src, gzip.open(snapshot_path, "wb") as dst:
        dst.write(src.read())


def row_key(row: Dict[str, Any]) -> str:
    return f"{str(row.get('symbol') or '').upper().strip()}|{str(row.get('timestamp') or '').strip()}"


def merge_with_previous_results(current_rows: List[Dict[str, Any]], previous_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    previous_map = {row_key(r): r for r in previous_rows if row_key(r) != "|"}
    current_map = {row_key(r): r for r in current_rows if row_key(r) != "|"}

    merged: List[Dict[str, Any]] = []
    all_keys = set(previous_map) | set(current_map)

    for key in all_keys:
        prev = previous_map.get(key)
        curr = current_map.get(key)

        if curr is None:
            merged.append(prev)
            continue

        if prev is None:
            merged.append(curr)
            continue

        curr_status = str(curr.get("evaluation_status") or "")
        prev_status = str(prev.get("evaluation_status") or "")

        downgrade_statuses = {"archived_unavailable_history", "deferred_fetch_budget"}
        preserve_statuses = {"fully_evaluated", "partially_evaluated"}

        if curr_status in downgrade_statuses and prev_status in preserve_statuses:
            merged.append(prev)
        else:
            merged.append(curr)

    return sorted(
        merged,
        key=lambda row: parse_timestamp(str(row.get("timestamp") or "")).timestamp(),
        reverse=True,
    )


def parse_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return utc_now_dt()


def maturity_for(ts: datetime, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return maturity flags by window.

    A near-miss should only be scored for a window once enough time has passed.
    This prevents future/current-day rows from being incorrectly scored as 0.0.
    """
    now = now or utc_now_dt()
    age_minutes = (now - ts).total_seconds() / 60
    is_future = age_minutes < 0
    flags: Dict[str, bool] = {}

    for label, minutes in WINDOWS.items():
        flags[label] = (not is_future) and age_minutes >= minutes

    mature = [label for label, ready in flags.items() if ready]
    pending = [label for label, ready in flags.items() if not ready]

    if is_future:
        status = "future_timestamp_pending"
    elif mature:
        status = "partially_evaluated" if pending else "fully_evaluated"
    else:
        status = "pending_maturity"

    return {
        "age_minutes": round(age_minutes, 2),
        "is_future_timestamp": is_future,
        "flags": flags,
        "mature_windows": mature,
        "pending_windows": pending,
        "evaluation_status": status,
    }


def fetch_candles(symbol: str, start_time: datetime, end_time: datetime, interval: str):
    try:
        ticker = yf.Ticker(symbol)
        return ticker.history(start=start_time, end=end_time, interval=interval)
    except Exception:
        return None


def fetch_future_returns(symbol: str, start_time: datetime, maturity: Dict[str, Any]) -> Dict[str, Optional[float]]:
    mature_windows = set(maturity.get("mature_windows", []))
    if not mature_windows:
        return {key: None for key in WINDOWS}

    results: Dict[str, Optional[float]] = {key: None for key in WINDOWS}

    intraday_windows = [w for w in ("30m", "60m") if w in mature_windows]
    daily_windows = [w for w in ("1d", "3d", "5d") if w in mature_windows]

    try:
        if intraday_windows:
            intraday_end = start_time + timedelta(minutes=max(WINDOWS[w] for w in intraday_windows) + 60)
            hist_30m = fetch_candles(symbol, start_time, intraday_end, "30m")
            if hist_30m is not None and not hist_30m.empty:
                base_price = safe_float(hist_30m["Close"].iloc[0])
                if base_price > 0:
                    for label in intraday_windows:
                        target = start_time + timedelta(minutes=WINDOWS[label])
                        subset = hist_30m[hist_30m.index <= target]
                        if not subset.empty:
                            max_price = safe_float(subset["High"].max())
                            results[label] = round(((max_price - base_price) / base_price) * 100, 2)

        if daily_windows:
            daily_start = (start_time - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            daily_end = (start_time + timedelta(days=max(5, max(WINDOWS[w] for w in daily_windows) // 1440 + 2))).replace(
                hour=23, minute=59, second=59, microsecond=0
            )
            hist_1d = fetch_candles(symbol, daily_start, daily_end, "1d")
            if hist_1d is not None and not hist_1d.empty:
                hist_1d = hist_1d.sort_index()
                after_start = hist_1d[hist_1d.index >= start_time]
                if not after_start.empty:
                    base_price = safe_float(after_start["Close"].iloc[0])
                    if base_price > 0:
                        for label in daily_windows:
                            target = start_time + timedelta(minutes=WINDOWS[label])
                            subset = hist_1d[hist_1d.index <= target]
                            subset = subset[subset.index >= after_start.index[0]]
                            if not subset.empty:
                                max_price = safe_float(subset["High"].max())
                                results[label] = round(((max_price - base_price) / base_price) * 100, 2)

        return results

    except Exception:
        return {key: None for key in WINDOWS}


def archive_unavailable_history(ts: datetime, maturity: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    now = now or utc_now_dt()

    if any(w in set(maturity.get("mature_windows", [])) for w in ("1d", "3d", "5d")):
        if ts >= now - timedelta(days=ARCHIVE_UNAVAILABLE_1D_DAYS):
            return False

    if "60m" in set(maturity.get("mature_windows", [])):
        if ts >= now - timedelta(days=ARCHIVE_UNAVAILABLE_1H_DAYS):
            return False

    if "30m" in set(maturity.get("mature_windows", [])):
        if ts >= now - timedelta(days=ARCHIVE_UNAVAILABLE_30M_DAYS):
            return False

    return True


def archived_row(row: Dict[str, str], ts: datetime, maturity: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "symbol": str(row.get("symbol") or "").upper().strip(),
        "timestamp": row.get("timestamp", ""),
        "score": safe_float(row.get("score")),
        "nearest_threshold": safe_float(row.get("nearest_threshold")),
        "near_miss_type": row.get("near_miss_type", "unknown"),
        "reason": (row.get("reason", "") + " | archived_unavailable_30m_history").strip(),
        "future_return_30m": "",
        "future_return_60m": "",
        "future_return_1d": "",
        "future_return_3d": "",
        "future_return_5d": "",
        "eligible_30m": False,
        "eligible_60m": False,
        "eligible_1d": False,
        "eligible_3d": False,
        "eligible_5d": False,
        "mature_windows": "",
        "pending_windows": ",".join(maturity.get("pending_windows", [])),
        "evaluation_status": "archived_unavailable_history",
        "max_mature_future_return": "",
        "became_winner": False,
    }


def max_mature_return(returns: Dict[str, Optional[float]]) -> Optional[float]:
    values = [value for value in returns.values() if value is not None]
    if not values:
        return None
    return round(max(values), 2)


def evaluate_rows(rows: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    evaluated = []
    now = utc_now_dt()
    fetches_used = 0

    # Newest rows first: each scheduled cycle advances current evidence first.
    ordered_rows = sorted(
        rows,
        key=lambda row: parse_timestamp(row.get("timestamp") or "").timestamp(),
        reverse=True,
    )

    for row in ordered_rows:
        symbol = str(row.get("symbol") or "").upper().strip()
        if not symbol:
            continue

        ts = parse_timestamp(row.get("timestamp") or utc_now())
        maturity = maturity_for(ts, now=now)

        if archive_unavailable_history(ts, maturity, now=now):
            evaluated.append(archived_row(row, ts, maturity))
            continue

        if not maturity.get("mature_windows"):
            returns = {key: None for key in WINDOWS}
        elif fetches_used >= MAX_YAHOO_FETCH_ROWS_PER_RUN:
            deferred = archived_row(row, ts, maturity)
            deferred["evaluation_status"] = "deferred_fetch_budget"
            deferred["reason"] = (
                (row.get("reason", "") + " | deferred_fetch_budget").strip()
            )
            deferred["pending_windows"] = ",".join(maturity.get("mature_windows", []))
            evaluated.append(deferred)
            continue
        else:
            returns = fetch_future_returns(symbol, ts, maturity)
            fetches_used += 1
        max_return = max_mature_return(returns)
        became_winner = bool(max_return is not None and max_return >= WINNER_THRESHOLD)

        evaluated.append({
            "symbol": symbol,
            "timestamp": row.get("timestamp", ""),
            "score": safe_float(row.get("score")),
            "nearest_threshold": safe_float(row.get("nearest_threshold")),
            "near_miss_type": row.get("near_miss_type", "unknown"),
            "reason": row.get("reason", ""),
            "future_return_30m": returns.get("30m", ""),
            "future_return_60m": returns.get("60m", ""),
            "future_return_1d": returns.get("1d", ""),
            "future_return_3d": returns.get("3d", ""),
            "future_return_5d": returns.get("5d", ""),
            "eligible_30m": maturity["flags"].get("30m", False),
            "eligible_60m": maturity["flags"].get("60m", False),
            "eligible_1d": maturity["flags"].get("1d", False),
            "eligible_3d": maturity["flags"].get("3d", False),
            "eligible_5d": maturity["flags"].get("5d", False),
            "mature_windows": ",".join(maturity["mature_windows"]),
            "pending_windows": ",".join(maturity["pending_windows"]),
            "evaluation_status": maturity["evaluation_status"],
            "max_mature_future_return": max_return if max_return is not None else "",
            "became_winner": became_winner,
        })

        # Small pause to avoid hammering yfinance when run manually/scheduled.
        if fetches_used:
            time.sleep(0.2)

    return evaluated


def mature_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [r for r in rows if r.get("max_mature_future_return") not in (None, "")]


def row_return(row: Dict[str, Any]) -> float:
    return safe_float(row.get("max_mature_future_return"), 0.0)


def event_date_key(timestamp: Any) -> str:
    return parse_timestamp(str(timestamp or "")).date().isoformat()


def event_key(row: Dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(row.get("symbol") or "").strip().upper(),
        event_date_key(row.get("timestamp")),
        str(row.get("near_miss_type") or "unknown").strip(),
    )


def event_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collapse repeated same-day snapshots into conservative research events."""
    grouped: Dict[tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for row in mature_rows(rows):
        grouped[event_key(row)].append(row)

    events: List[Dict[str, Any]] = []
    for key, group in grouped.items():
        ordered = sorted(
            group,
            key=lambda row: parse_timestamp(str(row.get("timestamp") or "")).timestamp(),
        )
        first = dict(ordered[0])
        best_return = max(row_return(row) for row in ordered)
        first["event_key"] = "|".join(key)
        first["event_rows"] = len(ordered)
        first["event_max_mature_future_return"] = round(best_return, 2)
        first["max_mature_future_return"] = round(best_return, 2)
        first["became_winner"] = any(safe_bool(row.get("became_winner")) for row in ordered)
        first["event_mature_windows"] = sorted({
            window
            for row in ordered
            for window in str(row.get("mature_windows") or "").split(",")
            if window
        })
        events.append(first)

    return sorted(
        events,
        key=lambda row: parse_timestamp(str(row.get("timestamp") or "")).timestamp(),
        reverse=True,
    )


def row_is_bad_signal(row: Dict[str, Any]) -> bool:
    return row_return(row) <= BAD_SIGNAL_THRESHOLD


def confidence_from_sample(sample_size: int) -> str:
    if sample_size >= MIN_EVALUATED_FOR_HIGH:
        return "HIGH"
    if sample_size >= MIN_EVALUATED_FOR_MEDIUM:
        return "MEDIUM"
    return "LOW"


def build_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    mature = mature_rows(rows)
    pending = [r for r in rows if r not in mature]

    if not mature:
        return {
            "total_rows": len(rows),
            "evaluated_count": 0,
            "pending_count": len(pending),
            "winner_rate": 0,
            "avg_future_return": 0,
            "strongest_rejection_reason": "none",
            "threshold_pressure": "insufficient_mature_data",
            "confidence": "LOW",
        }

    winners = [r for r in mature if safe_bool(r.get("became_winner"))]
    avg_return = sum(row_return(r) for r in mature) / max(len(mature), 1)

    reason_counts = defaultdict(int)
    for r in winners:
        reason_counts[r.get("near_miss_type") or "unknown"] += 1

    strongest_reason = max(reason_counts.items(), key=lambda x: x[1])[0] if reason_counts else "none"
    sample_size = len(mature)

    pressure = "moderate" if winners else "low"
    if winners and (len(winners) / max(sample_size, 1)) >= 0.2:
        pressure = "high"

    return {
        "total_rows": len(rows),
        "evaluated_count": sample_size,
        "pending_count": len(pending),
        "winner_rate": round((len(winners) / sample_size) * 100, 2),
        "avg_future_return": round(avg_return, 2),
        "strongest_rejection_reason": strongest_reason,
        "threshold_pressure": pressure,
        "confidence": confidence_from_sample(sample_size),
    }


def threshold_stats(rows: List[Dict[str, Any]], threshold: int) -> Dict[str, Any]:
    kept = [r for r in rows if safe_float(r["score"]) >= threshold]
    rejected = [r for r in rows if safe_float(r["score"]) < threshold]
    winners_kept = [r for r in kept if safe_bool(r.get("became_winner"))]
    bad_kept = [r for r in kept if row_is_bad_signal(r)]
    missed_winners = [r for r in rejected if safe_bool(r.get("became_winner"))]
    returns = [row_return(r) for r in kept]

    return {
        "threshold": threshold,
        "opportunities_kept": len(kept),
        "opportunities_rejected": len(rejected),
        "winner_count": len(winners_kept),
        "bad_signal_count": len(bad_kept),
        "missed_winners": len(missed_winners),
        "winner_rate": round((len(winners_kept) / max(len(kept), 1)) * 100, 2),
        "bad_signal_rate": round((len(bad_kept) / max(len(kept), 1)) * 100, 2),
        "avg_return": round(sum(returns) / max(len(returns), 1), 2),
        "mature_only": True,
        "recommendation_only": True,
    }


def threshold_delta_analysis(diagnostics: Dict[str, Dict[str, Any]], baseline: int = BASELINE_THRESHOLD) -> Dict[str, Any]:
    baseline_stats = diagnostics.get(str(baseline), {})
    out: Dict[str, Any] = {}

    for threshold in THRESHOLDS:
        stats = diagnostics.get(str(threshold), {})
        delta = baseline - threshold
        extra_opportunities = int(stats.get("opportunities_kept", 0)) - int(baseline_stats.get("opportunities_kept", 0))
        expected_extra_winners = int(stats.get("winner_count", 0)) - int(baseline_stats.get("winner_count", 0))
        expected_extra_bad_signals = int(stats.get("bad_signal_count", 0)) - int(baseline_stats.get("bad_signal_count", 0))
        avg_return_delta = round(safe_float(stats.get("avg_return")) - safe_float(baseline_stats.get("avg_return")), 2)

        if extra_opportunities <= 0:
            verdict = "same_or_stricter_than_baseline"
        elif expected_extra_winners > expected_extra_bad_signals and avg_return_delta >= -0.5:
            verdict = "promising_research_only"
        elif expected_extra_bad_signals > expected_extra_winners:
            verdict = "risk_increases_faster_than_edge"
        else:
            verdict = "inconclusive"

        out[str(threshold)] = {
            "threshold_delta_from_baseline": delta,
            "extra_opportunities_vs_baseline": extra_opportunities,
            "expected_extra_winners": expected_extra_winners,
            "expected_extra_bad_signals": expected_extra_bad_signals,
            "avg_return_delta_vs_baseline": avg_return_delta,
            "verdict": verdict,
        }

    return out


def recommendation_from_pressure(mature_count: int, deltas: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "action": "collect_validated_fixed_horizon_outcomes",
        "recommended_threshold": None,
        "confidence": "LOW",
        "reason": "Future maximum highs are favorable excursions, not executable strategy returns. Threshold tuning is quarantined.",
        "automation_allowed": False,
    }


def build_threshold_pressure(rows: List[Dict[str, Any]], runtime_ms: int = 0) -> Dict[str, Any]:
    raw_mature = mature_rows(rows)
    events = event_rows(rows)
    diagnostics = {str(threshold): threshold_stats(events, threshold) for threshold in THRESHOLDS}
    deltas = threshold_delta_analysis(diagnostics, baseline=BASELINE_THRESHOLD)
    recommendation = recommendation_from_pressure(len(events), deltas)

    payload = {
        "status": "ok",
        "version": "threshold_pressure_v4_quarantined",
        "outcome_definition": "maximum_favorable_excursion",
        "eligible_for_performance_tuning": False,
        "updated_at": utc_now(),
        "runtime_ms": runtime_ms,
        "records": len(rows),
        "mature_records": len(raw_mature),
        "event_records": len(events),
        "pending_records": max(0, len(rows) - len(raw_mature)),
        "baseline_threshold": BASELINE_THRESHOLD,
        "winner_threshold_pct": WINNER_THRESHOLD,
        "bad_signal_threshold_pct": BAD_SIGNAL_THRESHOLD,
        "source": "near_miss_outcome_evaluator",
        "thresholds": diagnostics,
        "threshold_delta_analysis": deltas,
        "recommendation": recommendation,
        "notes": [
            "Threshold pressure uses mature outcomes collapsed to one event per symbol, UTC date, and near-miss type.",
            "The earliest event snapshot supplies the score; the event maximum mature return supplies the outcome.",
            "Raw mature rows remain available for throughput monitoring but do not drive recommendations.",
            "Pending/future rows are excluded to avoid false negatives.",
            "This is recommendation-only and never changes live thresholds.",
            "automation_allowed is always false for this module.",
        ],
        "safety": {
            "read_only": True,
            "orders_enabled": False,
            "automation_allowed": False,
            "live_trading_changed": False,
        },
    }

    THRESHOLD_JSON.write_text(json.dumps(payload, indent=2, sort_keys=True))
    return payload


def _row_key(row: Dict[str, Any]) -> tuple[str, str]:
    return (
        str(row.get("symbol") or "").strip().upper(),
        str(row.get("timestamp") or "").strip(),
    )


def _is_reusable_outcome(row: Dict[str, Any]) -> bool:
    status = str(row.get("evaluation_status") or "").strip()
    if status in {
        "fully_evaluated",
        "partially_evaluated",
        "pending_maturity",
        "future_timestamp_pending",
        "archived_unavailable_history",
        "no_price_data",
    }:
        return True
    return any(
        row.get(k) not in (None, "", "null")
        for k in (
            "future_return_30m",
            "future_return_60m",
            "future_return_1d",
            "future_return_3d",
            "future_return_5d",
            "max_mature_future_return",
        )
    )


def _canonical_outcome_fields(previous_rows: List[Dict[str, Any]]) -> List[str]:
    if previous_rows:
        return list(previous_rows[0].keys())
    return [
        "symbol",
        "timestamp",
        "score",
        "nearest_threshold",
        "near_miss_type",
        "reason",
        "future_return_30m",
        "future_return_60m",
        "future_return_1d",
        "future_return_3d",
        "future_return_5d",
        "eligible_30m",
        "eligible_60m",
        "eligible_1d",
        "eligible_3d",
        "eligible_5d",
        "mature_windows",
        "pending_windows",
        "evaluation_status",
        "max_mature_future_return",
        "became_winner",
    ]


def _trim_to_fields(row: Dict[str, Any], fields: List[str]) -> Dict[str, Any]:
    return {field: row.get(field, "") for field in fields}


def main() -> Dict[str, Any]:
    start = time.time()
    ensure_dirs()

    source_rows = read_csv(INPUT_CSV)
    previous_evaluated = read_csv(OUTCOME_CSV)
    outcome_fields = _canonical_outcome_fields(previous_evaluated)
    previous_map = {_row_key(r): r for r in previous_evaluated if _row_key(r) != ("", "")}

    rows_to_evaluate = []
    reused_rows = []

    for row in source_rows:
        key = _row_key(row)
        prev = previous_map.get(key)
        if prev and _is_reusable_outcome(prev):
            reused_rows.append(_trim_to_fields(prev, outcome_fields))
        else:
            rows_to_evaluate.append(row)

    newly_evaluated = evaluate_rows(rows_to_evaluate) if rows_to_evaluate else []
    newly_evaluated = [_trim_to_fields(r, outcome_fields) for r in newly_evaluated]
    evaluated = reused_rows + newly_evaluated
    merged_evaluated = merge_with_previous_results(evaluated, previous_evaluated)
    merged_evaluated = [_trim_to_fields(r, outcome_fields) for r in merged_evaluated]
    snapshot_outcome_csv(OUTCOME_CSV)
    write_csv(merged_evaluated, OUTCOME_CSV)

    runtime_ms = int((time.time() - start) * 1000)
    raw_summary = build_summary(merged_evaluated)
    mature = mature_rows(merged_evaluated)
    events = event_rows(merged_evaluated)
    summary = build_summary(events)
    threshold_payload = build_threshold_pressure(merged_evaluated, runtime_ms=runtime_ms)

    payload = {
        "status": "ok",
        "version": "near_miss_outcome_evaluator_v1.3_event_aware",
        "updated_at": utc_now(),
        "runtime_ms": runtime_ms,
        "records": len(merged_evaluated),
        "mature_records": len(mature),
        "event_records": len(events),
        "pending_records": max(0, len(merged_evaluated) - len(mature)),
        "source": "near_miss_outcome_evaluator",
        "summary": summary,
        "raw_row_summary": raw_summary,
        "event_methodology": {
            "event_key": "symbol|utc_date|near_miss_type",
            "score_source": "earliest_snapshot",
            "outcome_source": "maximum_mature_return_across_event",
            "winner_source": "any_snapshot_reaches_winner_threshold",
        },
        "threshold_pressure_summary": {
            "baseline_threshold": BASELINE_THRESHOLD,
            "recommendation": threshold_payload.get("recommendation", {}),
            "mature_records": threshold_payload.get("mature_records", 0),
            "event_records": threshold_payload.get("event_records", 0),
        },
        "top_winners": sorted(
            mature,
            key=lambda r: safe_float(r.get("max_mature_future_return")),
            reverse=True,
        )[:15],
        "pending_examples": [
            r for r in merged_evaluated if r.get("evaluation_status") in {"pending_maturity", "future_timestamp_pending", "deferred_fetch_budget"}
        ][:15],
        "notes": [
            "Raw mature rows are retained for operations; event-collapsed observations drive research confidence and threshold pressure.",
            "Too-new/future rows are marked pending instead of scored as failures.",
            "Rows beyond the supported rolling 30m history are archived instead of fetched.",
            "Threshold pressure diagnostics are recommendation-only and never change live trading behavior.",
            "This file is research-only and never changes live trading behavior.",
        ],
        "safety": {
            "read_only": True,
            "orders_enabled": False,
            "automation_allowed": False,
            "live_trading_changed": False,
        },
    }

    OUTCOME_JSON.write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(json.dumps(payload, indent=2, sort_keys=True))
    return payload


if __name__ == "__main__":
    main()
