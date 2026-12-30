
from flask import Flask, render_template, redirect, jsonify, request, session
import json
import csv
import sys
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv

app = Flask(__name__)
ROOT = Path(__file__).resolve().parent.parent
RESEARCH = ROOT / "static" / "research"
load_dotenv(ROOT / ".env")

def load_dashboard_secret_key():
    configured = os.getenv("PONDER_SECRET_KEY") or os.getenv("SECRET_KEY")
    if configured:
        return configured

    secret_path = ROOT / ".ponder_dashboard_secret_key"
    try:
        if secret_path.exists():
            existing = secret_path.read_text().strip()
            if existing:
                return existing

        generated = secrets.token_hex(32)
        try:
            fd = os.open(str(secret_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(generated)
            return generated
        except FileExistsError:
            existing = secret_path.read_text().strip()
            if existing:
                return existing
    except Exception:
        pass
    return secrets.token_hex(32)

if __package__:
    from .security_guard import install as install_security_guard, load_signing_key
else:
    from security_guard import install as install_security_guard, load_signing_key
app.secret_key = load_signing_key(ROOT / ".ponder_dashboard_session_key_v1")
DASHBOARD_USERNAME = os.getenv("PONDER_DASHBOARD_USERNAME") or os.getenv("DASHBOARD_USERNAME") or "admin"
DASHBOARD_PASSWORD = os.getenv("PONDER_DASHBOARD_PASSWORD") or os.getenv("DASHBOARD_PASSWORD") or "change-me-now"
DASHBOARD_ENV = (os.getenv("PONDER_DASHBOARD_ENV") or "dev").strip().lower()
DASHBOARD_HOST = os.getenv("PONDER_DASHBOARD_HOST") or os.getenv("PONDER_DEV_HOST") or "127.0.0.1"

def env_int(names, default):
    for name in names:
        value = os.getenv(name)
        if value:
            try:
                return int(value)
            except ValueError:
                return default
    return default

DASHBOARD_PORT = env_int(("PONDER_DASHBOARD_PORT", "PONDER_DEV_PORT"), 5050)

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from profit_ops_analytics import snapshot as profit_ops_snapshot
except Exception as e:
    print(f"Profit Ops analytics unavailable: {e}")
    profit_ops_snapshot = None

@app.context_processor
def inject_dashboard_environment():
    is_live = DASHBOARD_ENV == "live"
    return {
        "dashboard_env": {
            "name": "live" if is_live else "dev",
            "label": "LIVE DASHBOARD" if is_live else "DEV DASHBOARD",
            "subtitle": "Read-only dashboard / research mode" if is_live else "Research/UI sandbox - not live",
            "badge_class": "env-live" if is_live else "env-dev",
            "port": DASHBOARD_PORT,
        }
    }

def load_json(name):
    p = Path(name)
    if not p.is_absolute():
        p = RESEARCH / name
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}

def load_root_json(name):
    return load_json(ROOT / name)

def make_json_safe(value):
    """Recursively make dashboard payloads JSON-safe for Flask/Gunicorn.

    Flask may sort JSON keys internally. A nested dict with keys like None can
    crash with TypeError when Python compares None and str. This function
    converts all dictionary keys to strings and normalizes odd values.
    """
    if isinstance(value, dict):
        safe = {}
        for key, item in value.items():
            if key is None:
                safe_key = "unknown"
            else:
                safe_key = str(key)
            safe[safe_key] = make_json_safe(item)
        return safe
    if isinstance(value, (list, tuple, set)):
        return [make_json_safe(item) for item in value]
    if isinstance(value, (datetime, Path)):
        return str(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)

def safe_json_response(payload):
    data = make_json_safe(payload)
    return app.response_class(
        response=json.dumps(data, sort_keys=False, default=str),
        mimetype="application/json",
    )

def compact(value, default="unknown"):
    if value in (None, "", [], {}):
        return default
    return value

def as_float(value):
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None

def money_display(value):
    number = as_float(value)
    if number is None:
        return "-"
    return f"${number:,.2f}"

def percent_display(value):
    number = as_float(value)
    if number is None:
        return "-"
    if abs(number) <= 1:
        number *= 100
    return f"{number:.2f}%"

def safe_attr(obj, name, default=None):
    return getattr(obj, name, default)

def normalize_position(raw):
    if not isinstance(raw, dict):
        return {}
    unrealized_pl = raw.get("unrealized_pl", raw.get("open_pl", raw.get("pnl")))
    pl_number = as_float(unrealized_pl)
    if pl_number is None:
        status = "watch"
    elif pl_number > 0:
        status = "profit"
    elif pl_number < 0:
        status = "loss"
    else:
        status = "flat"

    qty = raw.get("qty", raw.get("quantity", raw.get("shares")))
    qty_number = as_float(qty)
    return {
        "symbol": raw.get("symbol", raw.get("ticker", raw.get("asset", "-"))),
        "qty": qty,
        "avg_entry_price": raw.get("avg_entry_price", raw.get("average_entry_price", raw.get("entry_price", raw.get("avg_price")))),
        "current_price": raw.get("current_price", raw.get("last_price", raw.get("price"))),
        "market_value": raw.get("market_value", raw.get("value")),
        "cost_basis": raw.get("cost_basis"),
        "unrealized_pl": unrealized_pl,
        "unrealized_plpc": raw.get("unrealized_plpc", raw.get("unrealized_pl_pct", raw.get("pnl_pct", raw.get("pl_pct")))),
        "side": raw.get("side"),
        "asset_class": raw.get("asset_class"),
        "exchange": raw.get("exchange"),
        "qty_display": f"{qty_number:g}" if qty_number is not None else compact(qty, "-"),
        "avg_entry_price_display": money_display(raw.get("avg_entry_price", raw.get("average_entry_price", raw.get("entry_price", raw.get("avg_price"))))),
        "current_price_display": money_display(raw.get("current_price", raw.get("last_price", raw.get("price")))),
        "market_value_display": money_display(raw.get("market_value", raw.get("value"))),
        "unrealized_pl_display": money_display(unrealized_pl),
        "unrealized_plpc_display": percent_display(raw.get("unrealized_plpc", raw.get("unrealized_pl_pct", raw.get("pnl_pct", raw.get("pl_pct"))))),
        "age_display": compact(raw.get("position_age", raw.get("age", raw.get("opened_at"))), "-"),
        "status": status,
        "status_label": {"profit": "Profit", "loss": "Loss", "flat": "Flat", "watch": "Watch"}.get(status, "Watch"),
    }

def build_live_positions_snapshot():
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    api_key = os.getenv("APCA_API_KEY_ID")
    secret_key = os.getenv("APCA_API_SECRET_KEY")
    base_url = os.getenv("BASE_URL")
    if not api_key or not secret_key or not base_url:
        return {
            "generated_at": generated_at,
            "updated_at": generated_at,
            "count": 0,
            "positions": [],
            "error": "Alpaca credentials are not configured for read-only positions.",
            "warning": "Positions unavailable",
        }
    try:
        import alpaca_trade_api as tradeapi
        api = tradeapi.REST(api_key, secret_key, base_url)
        rows = []
        for pos in api.list_positions():
            raw = {
                "symbol": safe_attr(pos, "symbol"),
                "qty": safe_attr(pos, "qty"),
                "avg_entry_price": safe_attr(pos, "avg_entry_price"),
                "current_price": safe_attr(pos, "current_price"),
                "market_value": safe_attr(pos, "market_value"),
                "cost_basis": safe_attr(pos, "cost_basis"),
                "unrealized_pl": safe_attr(pos, "unrealized_pl"),
                "unrealized_plpc": safe_attr(pos, "unrealized_plpc"),
                "side": safe_attr(pos, "side"),
                "asset_class": safe_attr(pos, "asset_class"),
                "exchange": safe_attr(pos, "exchange"),
            }
            normalized = normalize_position(raw)
            rows.append(normalized)
        return {
            "generated_at": generated_at,
            "updated_at": generated_at,
            "count": len(rows),
            "positions": rows,
            "error": "",
            "warning": "",
        }
    except Exception as e:
        return {
            "generated_at": generated_at,
            "updated_at": generated_at,
            "count": 0,
            "positions": [],
            "error": f"{type(e).__name__}: {str(e)[:160]}",
            "warning": "Positions unavailable",
        }

def build_positions_snapshot(feeds):
    candidate_keys = (
        "positions",
        "open_positions",
        "current_positions",
        "holdings",
        "portfolio_positions",
    )
    for source, data in feeds.items():
        if not isinstance(data, dict):
            continue
        for key in candidate_keys:
            raw_positions = data.get(key)
            if raw_positions is None:
                continue
            if isinstance(raw_positions, dict):
                raw_positions = list(raw_positions.values())
            if not isinstance(raw_positions, list):
                continue
            positions = [p for p in (normalize_position(item) for item in raw_positions) if p]
            return {
                "available": True,
                "source": source,
                "updated_at": data.get("updated_at") or data.get("generated_at") or data.get("timestamp") or "unknown",
                "count": len(positions),
                "positions": positions,
                "warning": "",
            }
    bot_positions_count = as_float((feeds.get("bot_status") or {}).get("positions") if isinstance(feeds.get("bot_status"), dict) else None)
    if bot_positions_count is not None:
        return {
            "available": False,
            "source": "bot_status",
            "updated_at": (feeds.get("bot_status") or {}).get("status_updated_at", "unknown"),
            "count": int(bot_positions_count),
            "positions": [],
            "warning": "bot_status.json exposes only the open position count, not detailed holdings.",
        }
    return {
        "available": False,
        "source": "",
        "updated_at": "unknown",
        "count": 0,
        "positions": [],
        "warning": "Current positions data not exposed to dashboard yet.",
    }

def parse_timestamp(value):
    if not value:
        return None
    try:
        clean = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(clean)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None

def build_data_quality(feeds):
    rows = []
    now = datetime.now(timezone.utc)
    for name, data in feeds.items():
        updated = ""
        status = "missing"
        warning = "Missing feed"
        if isinstance(data, dict) and data:
            updated = data.get("updated_at") or data.get("generated_at") or data.get("status_updated_at") or data.get("timestamp") or ""
            parsed = parse_timestamp(updated)
            status = "present"
            warning = "Present"
            if data.get("error"):
                status = "error"
                warning = f"Error: {data.get('error')}"
            elif parsed:
                age_minutes = int((now - parsed.astimezone(timezone.utc)).total_seconds() / 60)
                if age_minutes > 60:
                    status = "stale"
                    warning = f"Stale: {age_minutes} minutes old"
                else:
                    warning = f"Fresh: {age_minutes} minutes old"
            elif not updated:
                status = "warning"
                warning = "Present, timestamp missing"
        rows.append({
            "name": name,
            "status": status,
            "updated_at": updated or "unknown",
            "warning": warning,
        })
    return rows

def choose_market_feed():
    market = load_json("market_intelligence_latest.json")
    regime = load_json("market_regime_filter_latest.json")
    scheduler = load_json("research_scheduler_latest.json")
    system_snapshot = load_json("system_snapshot_latest.json")
    freshness = ((scheduler.get("freshness") or {}).get("market_intelligence") or {}) if isinstance(scheduler, dict) else {}
    age = freshness.get("age_minutes")

    if isinstance(age, (int, float)) and age <= 60 and market:
        return market

    rotation = load_json("rotation_engine_latest.json")
    return {
        "updated_at": regime.get("updated_at") or system_snapshot.get("updated_at") or market.get("updated_at"),
        "market_status": "stale_legacy_market_feed",
        "status": regime.get("regime") or market.get("status") or "Unknown",
        "market_open": market.get("market_open"),
        "is_open": market.get("is_open"),
        "scanner_top": market.get("scanner_top") or [],
        "regime": regime.get("regime"),
        "regime_score": regime.get("regime_score", regime.get("score")),
        "warning": "Legacy market_intelligence feed is stale; showing regime-backed status.",
        "rotation_preview": (rotation.get("rotation_suggestions") or [])[:6],
    }

def choose_alerts_feed():
    alerts = load_json("notifications_latest.json")
    updated = alerts.get("updated_at") if isinstance(alerts, dict) else ""
    parsed = parse_timestamp(updated)
    now = datetime.now(timezone.utc)

    if alerts and parsed:
        age_minutes = int((now - parsed.astimezone(timezone.utc)).total_seconds() / 60)
        if age_minutes <= 60:
            return alerts

    return {
        "updated_at": updated or "unknown",
        "status": "stale",
        "alerts": [],
        "summary": {
            "critical": 0,
            "warning": 0,
            "achievement": 0,
            "total": 0,
        },
        "warning": f"Alerts feed stale or offline. Last update: {updated or 'unknown'}",
    }

def first_value(data, keys, default=None):
    if not isinstance(data, dict):
        return default
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return default

def build_shadow_setup_rows(shadow_execution):
    summary = shadow_execution.get("summary", {}) if isinstance(shadow_execution, dict) else {}
    by_setup = summary.get("by_setup", {}) if isinstance(summary, dict) else {}
    rows = []
    if not isinstance(by_setup, dict):
        return rows
    for setup_name, setup in by_setup.items():
        if not isinstance(setup, dict):
            continue
        avg_5d = first_value(setup, ("avg_5d", "avg_5d_return", "avg_5d_return_pct", "avg_5d_pct"), 0)
        avg_score = first_value(setup, ("avg_score", "average_score", "score"), "")
        rows.append({
            "setup": setup_name,
            "count": first_value(setup, ("count", "total", "trades", "samples"), 0),
            "win_rate": first_value(setup, ("win_rate", "wins_pct"), "not ready"),
            "loss_rate": first_value(setup, ("loss_rate", "losses_pct"), "not ready"),
            "avg_5d": avg_5d,
            "avg_score": avg_score,
        })

    def sort_key(row):
        number = as_float(row.get("avg_5d"))
        return number if number is not None else -999999

    return sorted(rows, key=sort_key, reverse=True)

def build_shadow_rejection_rows(shadow_execution):
    rejected = shadow_execution.get("rejected_counts", {}) if isinstance(shadow_execution, dict) else {}
    rows = []
    if isinstance(rejected, dict):
        for reason, count in rejected.items():
            rows.append({"reason": reason, "count": count})
    elif isinstance(rejected, list):
        for item in rejected:
            if isinstance(item, dict):
                rows.append({
                    "reason": first_value(item, ("reason", "label", "name"), "unknown"),
                    "count": first_value(item, ("count", "total"), 0),
                })

    def sort_key(row):
        number = as_float(row.get("count"))
        return number if number is not None else 0

    return sorted(rows, key=sort_key, reverse=True)

def low_confidence_value(value, sample_label=""):
    if value in (None, "") and not sample_label:
        return True
    number = as_float(value)
    if number is not None:
        return number < 0.6
    label = f"{value} {sample_label}".lower()
    return any(word in label for word in ("low", "insufficient", "collecting", "not ready", "small"))

def truthy_research_flag(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on", "high"}
    return False

def build_shadow_live_actions(comparison):
    if not isinstance(comparison, dict) or not comparison:
        return [{
            "title": "Collect more data",
            "detail": "Shadow vs live comparison data is not available yet.",
            "status": "warn",
        }]

    summary = comparison.get("summary", {}) if isinstance(comparison.get("summary"), dict) else {}
    diagnostics = comparison.get("filter_diagnostics", {})
    if not isinstance(diagnostics, dict):
        diagnostics = comparison.get("diagnostics", {})
    if not isinstance(diagnostics, dict):
        diagnostics = {}
    data_quality = comparison.get("data_quality", {}) if isinstance(comparison.get("data_quality"), dict) else {}
    actions = []

    confidence = first_value(summary, ("confidence", "confidence_score", "confidence_label"), data_quality.get("confidence"))
    sample_label = first_value(summary, ("sample_label", "sample_size_label"), data_quality.get("sample_label", ""))
    if low_confidence_value(confidence, sample_label):
        actions.append({
            "title": "Collect more data",
            "detail": "Confidence is still low, so this is not an optimization signal.",
            "status": "warn",
        })

    freshness_text = " ".join(str(data_quality.get(key, "")) for key in ("freshness", "freshness_status", "status", "warning")).lower()
    if "stale" in freshness_text or "outdated" in freshness_text:
        actions.append({
            "title": "Data may be outdated",
            "detail": "Refresh the research feeds before trusting the comparison.",
            "status": "warn",
        })

    missed_winners = as_float(summary.get("missed_winners_count"))
    if missed_winners and missed_winners > 0:
        actions.append({
            "title": "Review missed setups",
            "detail": f"{int(missed_winners)} missed winners need inspection before threshold changes.",
            "status": "risk",
        })

    bad_live = as_float(summary.get("bad_live_trade_count"))
    if bad_live and bad_live > 0:
        actions.append({
            "title": "Review weak live setups",
            "detail": f"{int(bad_live)} bad live trades were flagged for research review.",
            "status": "risk",
        })

    if truthy_research_flag(diagnostics.get("possible_over_filtering")):
        actions.append({
            "title": "Bot may be too strict",
            "detail": "Over-filtering was flagged. Review rejected winners, not live logic.",
            "status": "warn",
        })

    if truthy_research_flag(diagnostics.get("possible_under_filtering")):
        actions.append({
            "title": "Bot may be too loose",
            "detail": "Under-filtering was flagged. Review weak accepted setups first.",
            "status": "warn",
        })

    if not actions:
        actions.append({
            "title": "Let data collect",
            "detail": "No high-priority comparison action is available yet.",
            "status": "neutral",
        })
    return actions[:6]

def build_shadow_live_health_rows(feeds):
    rows = build_data_quality(feeds)
    for row in rows:
        if row.get("status") == "present":
            row["pill"] = "good"
        elif row.get("status") in {"stale", "warning"}:
            row["pill"] = "warn"
        elif row.get("status") == "error":
            row["pill"] = "risk"
        else:
            row["pill"] = "neutral"
    return rows

def load_capital_history():
    capital = load_json("capital_intelligence_latest.json")
    history = capital.get("history") or []
    if history:
        return history[-120:]

    p = RESEARCH / "capital_history.csv"
    if not p.exists():
        return []
    try:
        with p.open(newline="") as f:
            return list(csv.DictReader(f))[-120:]
    except Exception:
        return []

def build_dashboard_data():
    market = choose_market_feed()
    rotation = load_json("rotation_engine_latest.json")
    sell = load_json("sell_intelligence_latest.json")
    shadow = load_json("shadow_capital_allocator_v2_latest.json")
    capital = load_json("capital_intelligence_latest.json")
    ai = load_json("ai_summary_latest.json")
    alerts = choose_alerts_feed()
    performance = load_json("rotation_performance_latest.json")
    strategy_backtest = load_json("current_strategy_backtest_latest.json")
    forward_simulations = load_json("forward_setup_simulations_latest.json")
    bot = load_root_json("bot_status.json")
    profit_ops = build_profit_ops_data()
    positions_live = build_live_positions_snapshot()
    positions_static = build_positions_snapshot({
        "market": market,
        "capital": capital,
        "profit_ops": profit_ops,
        "sell": sell,
        "shadow": shadow,
        "bot_status": bot,
    })
    positions = positions_live
    data_feeds = {
        "bot_status": bot,
        "market": market,
        "capital": capital,
        "profit_ops": profit_ops,
        "alerts": alerts,
        "rotation": rotation,
        "sell": sell,
        "shadow": shadow,
        "performance": performance,
        "strategy_backtest": strategy_backtest,
        "paper_switching": build_status(ROOT),
        "forward_simulations": forward_simulations,
        "positions_live": positions_live,
        "positions_static": positions_static if positions_static.get("available") else {},
    }
    return {
        "bot": bot,
        "ai": ai,
        "alerts": alerts,
        "market": market,
        "capital": capital,
        "profit_ops": profit_ops,
        "positions": positions,
        "positions_live": positions_live,
        "capital_history": load_capital_history(),
        "strategy_backtest": strategy_backtest,
        "forward_simulations": forward_simulations,
        "scanner_top": (market.get("scanner_top") or [])[:6],
        "top_rotation": (rotation.get("rotation_suggestions") or [{}])[0],
        "top_exit": sell.get("top_exit_candidate") or (sell.get("sell_candidates") or [{}])[0],
        "top_shadow": (shadow.get("shadow_actions") or [{}])[0],
        "data_quality": build_data_quality(data_feeds),
        "module_health": build_module_health(data_feeds),
    }

def build_profit_ops_data():
    if not profit_ops_snapshot:
        return {
            "generated_at": "",
            "latest": {},
            "equity": [],
            "metrics": {},
            "drawdown": 0,
            "health": {"score": 0, "note": "Profit analytics module is unavailable."},
            "recent_trades": [],
            "recent_logs": [],
            "logs": {"counts": {}, "decision_feed": [], "warnings": []},
        }
    try:
        return profit_ops_snapshot()
    except Exception as e:
        return {
            "generated_at": "",
            "latest": {},
            "equity": [],
            "metrics": {},
            "drawdown": 0,
            "health": {"score": 0, "note": f"Profit analytics error: {e}"},
            "recent_trades": [],
            "recent_logs": [],
            "logs": {"counts": {}, "decision_feed": [], "warnings": [str(e)]},
        }

def build_module_health(feeds):
    health = []
    for name, data in feeds.items():
        updated = data.get("updated_at") or data.get("status_updated_at") or data.get("timestamp")
        status = "online" if data else "missing"
        if data and data.get("error"):
            status = "error"
        health.append({
            "name": name,
            "status": status,
            "updated_at": compact(updated, "not reported"),
            "items": len(data) if isinstance(data, dict) else 0,
        })
    return health

def build_feature_roadmap():
    return {
        "now": [
            {"name": "Dashboard consistency", "status": "active", "detail": "Keep every page on the same modular shell."},
            {"name": "Secure access", "status": "active", "detail": "Login guard, logout, security headers, and tunnel-first access."},
            {"name": "Snapshot handoff", "status": "active", "detail": "One-click context for Codex, ChatGPT, or cloud tasks."},
            {"name": "Learning mode visibility", "status": "active", "detail": "Show why the bot is waiting and what data is still missing."},
        ],
        "next": [
            {"name": "Adaptive Capital Allocator v1", "status": "next", "detail": "Recommend sizing from confidence, utilization, and recent performance."},
            {"name": "Unused Capital Optimizer", "status": "next", "detail": "Explain whether buying power should be deployed or protected."},
            {"name": "Sell Intelligence v2", "status": "next", "detail": "Compare hold vs sell expected value and simulated trailing stops."},
            {"name": "Shadow Execution Tracker", "status": "next", "detail": "Track would-have-sold and would-have-bought outcomes before automation."},
        ],
        "later": [
            {"name": "Overnight / Premarket Edge", "status": "planned", "detail": "Gap movers, earnings, sector rotation, futures/news risk."},
            {"name": "IPO Research Lab", "status": "planned", "detail": "Track IPO calendars, early behavior, lockups, and hype separately."},
            {"name": "Day Trading Lab", "status": "planned", "detail": "Fast scanner with different entries/exits, disconnected from live trading."},
            {"name": "Crypto / ETF / Commodities Labs", "status": "planned", "detail": "Separate research feeds with separate risk rules."},
            {"name": "Social Trend Scanner", "status": "planned", "detail": "Research TikTok/social catalysts without connecting to execution."},
            {"name": "Event Impact Layer", "status": "wait", "detail": "High power module. Wait until the base system is stable."},
        ],
        "guardrails": [
            "Keep new modules research-only until enough outcomes are logged.",
            "Do not connect auto-rotation until shadow win rate and edge are proven.",
            "Paper-test threshold changes before live use.",
            "Prefer clear explanations over more signals when learning.",
        ],
    }

def build_codex_cloud_handoff():
    return {
        "title": "Ponder Invest AI dashboard continuation",
        "task_prompt": (
            "You are continuing work on Ponder Invest AI, a personal research-only trading bot dashboard. "
            "Keep the new Flask app in new_ponder_site modular and consistent. Do not change live trading logic unless explicitly requested. "
            "Prioritize secure access, reusable templates, readable research cards, module health, snapshot handoff, larger graphs, "
            "Ponder branding, colorblind accessibility, and future research-only modules."
        ),
        "repo_expectation": "For Codex Cloud, push this project to a private GitHub repository, connect GitHub to ChatGPT/Codex, then start a cloud task with this prompt plus the Snapshot JSON.",
        "safe_files_first": [
            "new_ponder_site/app.py",
            "new_ponder_site/templates/",
            "new_ponder_site/static/style.css",
            "new_ponder_site/static/site/js/app.js",
        ],
        "avoid_without_review": [
            "bot.py live order logic",
            ".env secrets",
            "Alpaca API keys",
            "automatic sell/buy execution",
        ],
    }

def build_snapshot():
    data = build_dashboard_data()
    return {
        "generated_at": __import__("datetime").datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "bot": data.get("bot"),
        "capital": data.get("capital"),
        "top_scanner": (data.get("scanner_top") or [{}])[0],
        "top_rotation": data.get("top_rotation"),
        "top_exit": data.get("top_exit"),
        "top_shadow": data.get("top_shadow"),
        "module_health": data.get("module_health"),
        "strategy_backtest": data.get("strategy_backtest"),
        "paper_switching": data.get("paper_switching"),
        "forward_simulations": data.get("forward_simulations"),
        "roadmap": build_feature_roadmap(),
        "codex_cloud_handoff": build_codex_cloud_handoff(),
        "next_build_targets": [
            "secure login and consistent UI",
            "card-based research views",
            "larger live equity/capital graphs",
            "module health and copy snapshot",
            "adaptive capital allocator v1",
            "unused capital optimizer",
            "overnight/premarket edge research",
            "IPO/day-trade/crypto research labs later, disconnected from live trading",
        ],
    }

@app.before_request
def require_login():
    from new_ponder_site.performance import public_code_request
    if public_code_request():return None
    if request.endpoint in {"ponder_dot.home", "ponder_dot.enroll", "ponder_conversation.worker_claim", "ponder_conversation.worker_result", "ponder_conversation.phone_turn"}:
        return None
    allowed = (
        request.endpoint in {"login", "static"}
        or request.path.startswith("/static/")
        or request.path in {"/health"}
    )
    if allowed:
        return None
    if not session.get("authenticated"):
        return redirect("/login")
    return None

@app.after_request
def add_security_headers(response):
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    return response

@app.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        username_ok = secrets.compare_digest(username, DASHBOARD_USERNAME)
        password_ok = secrets.compare_digest(password, DASHBOARD_PASSWORD)
        if username_ok and password_ok:
            session.clear()
            session["authenticated"] = True
            session["username"] = username
            return redirect(request.args.get("next") or "/")
        error = "Invalid username or password."
    return render_template("login.html", error=error)

@app.route("/")
def dashboard():
    ai = load_json("ai_summary_latest.json")
    alerts = choose_alerts_feed()
    dashboard_data = build_dashboard_data()
    return render_template("workspace.html", ai=ai, alerts=alerts, dashboard_data=dashboard_data)

@app.route("/profit")
def profit_ops():
    dashboard_data = build_dashboard_data()
    return render_template("profit.html", dashboard_data=dashboard_data, profit=dashboard_data.get("profit_ops", {}))

@app.route("/profit-lab")
def profit_lab():
    dashboard_data = build_dashboard_data()
    return render_template("profit_lab.html", dashboard_data=dashboard_data, profit=dashboard_data.get("profit_ops", {}))

@app.route("/profit/history")
@app.route("/history")
def history():
    dashboard_data = build_dashboard_data()
    return render_template("history.html", dashboard_data=dashboard_data, profit=dashboard_data.get("profit_ops", {}))

@app.route("/research")
def research():
    shadow_execution = load_json("shadow_execution_latest.json")
    shadow_live_comparison = load_json("shadow_live_comparison_latest.json")
    setup_outcomes = load_json("setup_outcomes_latest.json")
    shadow_strategy_research = load_json("shadow_strategy_research_latest.json")
    day_trade_shadow = load_json("day_trade_shadow_sector_latest.json")
    day_trade_outcomes = load_json("day_trade_shadow_outcomes_latest.json")
    near_miss_outcomes = load_json("near_miss_outcomes_latest.json")
    threshold_pressure = load_json("threshold_pressure_latest.json")
    learning_confidence = load_json("learning_confidence_latest.json")
    research_scheduler = load_json("research_scheduler_latest.json")
    data = {
        "ai": load_json("ai_summary_latest.json"),
        "alerts": choose_alerts_feed(),
        "market": choose_market_feed(),
        "overnight": load_json("overnight_brief_latest.json"),
        "sell": load_json("sell_intelligence_latest.json"),
        "rotation": load_json("rotation_engine_latest.json"),
        "performance": load_json("rotation_performance_latest.json"),
        "capital": load_json("capital_intelligence_latest.json"),
        "shadow": load_json("shadow_capital_allocator_v2_latest.json"),
        "regime": load_json("market_regime_filter_latest.json"),
        "strategy_backtest": load_json("current_strategy_backtest_latest.json"),
        "forward_simulations": load_json("forward_setup_simulations_latest.json"),
        "setup_performance": load_json("setup_performance_latest.json"),
        "setup_outcomes": setup_outcomes,
        "shadow_strategy_research": shadow_strategy_research,
        "shadow_execution": shadow_execution,
        "shadow_live_comparison": shadow_live_comparison,
        "shadow_live_actions": build_shadow_live_actions(shadow_live_comparison),
        "research_feed_health": build_shadow_live_health_rows({
            "shadow_live_comparison": shadow_live_comparison,
            "shadow_execution": shadow_execution,
            "setup_outcomes": setup_outcomes,
            "strategy_research": shadow_strategy_research,
        }),
        "shadow_execution_setups": build_shadow_setup_rows(shadow_execution),
        "shadow_execution_rejections": build_shadow_rejection_rows(shadow_execution),
        "day_trade_shadow": day_trade_shadow,
        "day_trade_outcomes": day_trade_outcomes,
        "near_miss_outcomes": near_miss_outcomes,
        "threshold_pressure": threshold_pressure,
        "learning_confidence": learning_confidence,
        "research_scheduler": research_scheduler,
    }
    return render_template("research.html", data=data)

@app.route("/assistant")
def assistant():
    ai = load_json("ai_summary_latest.json")
    assistant = load_json("ponder_assistant_latest.json")
    return render_template("assistant.html", ai=ai, assistant=assistant)

@app.route("/learning")
def learning():
    achievements = load_json("achievements_latest.json")
    performance = load_json("rotation_performance_latest.json")
    return render_template("learning.html", achievements=achievements, performance=performance)

@app.route("/build-plan")
def build_plan():
    return render_template("build_plan.html", roadmap=build_feature_roadmap(), handoff=build_codex_cloud_handoff())

@app.route("/settings")
def settings():
    return render_template("settings.html", module_health=build_dashboard_data().get("module_health", []))

@app.route("/health")
def health():
    return {"status": "ok", "site": "new_ponder_site"}

@app.route("/api/dashboard-data")
@app.route("/api/dashboard")
def api_dashboard_data():
    return safe_json_response(build_dashboard_data())

@app.route("/api/profit-ops")
def api_profit_ops():
    return safe_json_response(build_profit_ops_data())

@app.route("/api/positions")
def api_positions():
    return safe_json_response(build_live_positions_snapshot())

@app.route("/api/shadow-execution")
def api_shadow_execution():
    return safe_json_response(load_json("shadow_execution_latest.json"))

@app.route("/api/shadow-live-comparison")
def api_shadow_live_comparison():
    return safe_json_response(load_json("shadow_live_comparison_latest.json"))

@app.route("/api/day-trade-shadow")
def api_day_trade_shadow():
    return safe_json_response({
        "sector": load_json("day_trade_shadow_sector_latest.json"),
        "outcomes": load_json("day_trade_shadow_outcomes_latest.json"),
    })

@app.route("/api/snapshot")
def api_snapshot():
    return safe_json_response(build_snapshot())

@app.route("/debug-snapshot")
def debug_snapshot():
    return render_template("debug_snapshot.html", snapshot=build_snapshot())

@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")

from new_ponder_site.paper_switching_views import build_status, register_paper_switching

register_paper_switching(app, ROOT)

from new_ponder_site.workspace_api import create_workspace_blueprint
app.register_blueprint(create_workspace_blueprint(ROOT))

from new_ponder_site.live_proxy import bp as live_proxy_bp
app.register_blueprint(live_proxy_bp)


sys.path.insert(0, "/opt/ponder-research-control")
from remote_views import register as register_research_control
register_research_control(app)

from new_ponder_site.command_center import register as register_command_center
from remote_protocol import view as research_worker_view, enqueue as research_worker_enqueue
from monitor_protocol import view as research_monitor_view, enqueue as research_monitor_enqueue


def command_center_compute_action(action):
    if action in ('gpu_test', 'gpu_run_queue', 'gpu_stop', 'session_balanced', 'session_intensive', 'session_pause', 'session_resume', 'session_stop'):
        return research_monitor_enqueue('/srv/ponder-research-control/monitor.sqlite', action)
    return research_worker_enqueue('/srv/ponder-research-control/control.sqlite', action)


register_command_center(app, ROOT,
                        worker_view=lambda: research_worker_view('/srv/ponder-research-control/control.sqlite'),
                        sensor_view=lambda: research_monitor_view('/srv/ponder-research-control/monitor.sqlite'),
                        compute_action=command_center_compute_action)

from werkzeug.security import generate_password_hash as _security_password_hash
if not (os.getenv("PONDER_DASHBOARD_PASSWORD") or os.getenv("DASHBOARD_PASSWORD")) or DASHBOARD_PASSWORD == "change-me-now":
    raise RuntimeError("A non-default configured dashboard password is required")
install_security_guard(app, DASHBOARD_USERNAME, None,
                       ROOT / "command_center_data" / "auth",
                       password_hash=_security_password_hash(DASHBOARD_PASSWORD))

from new_ponder_site.ponder_dot_monitor import register as register_dot_monitor
register_dot_monitor(app)

from new_ponder_site.request_observability import install as install_request_observability
install_request_observability(app)

from new_ponder_site.research_team_views import register as register_research_team
register_research_team(app)

from new_ponder_site.conversation_views import register as register_conversation
register_conversation(app)

if __name__ == "__main__":
    app.run(host=DASHBOARD_HOST, port=DASHBOARD_PORT)
