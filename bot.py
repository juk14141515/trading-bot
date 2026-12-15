from learning_shadow import log_learning_event
from evidence_ledger import log_evidence
from shadow_learning_v2 import run_shadow_learning_v2
import time
from datetime import datetime
import requests
import alpaca_trade_api as tradeapi
import yfinance as yf
import os
import json
import math
from threading import Event, Thread

def load_bot_status():
    try:
        if os.path.exists("bot_status.json"):
            with open("bot_status.json", "r") as f:
                return json.load(f)
    except Exception as e:
        print("Status read error:", e)
    return {}

def update_status(data):
    try:
        with open("bot_status.json", "w") as f:
            json.dump(data, f, indent=4)
    except Exception as e:
        print("Status write error:", e)

def set_why_not_trading(reason, detail="", state="waiting"):
    old = load_bot_status()
    status = {
        "market_trend": old.get("market_trend", "unknown"),
        "watchlist": old.get("watchlist", []),
        "top_candidates": old.get("top_candidates", []),
        "positions": old.get("positions", 0),
        "slots_available": old.get("slots_available", 0),
        "why_not_trading": reason,
        "last_skip_reason": detail or reason,
        "trading_state": state,
        "status_updated_at": datetime.now().isoformat(timespec="seconds"),
        "summary": old.get("summary", {}),
        "last_action": old.get("last_action", ""),
        "last_score": old.get("last_score"),
    }

    if state == "scanning":
        status["market_trend"] = "open"
        status["summary"] = {
            "market_summary": "Market is open.",
            "opportunity_summary": "Scanning for qualified trades.",
            "risk_summary": "Risk manager and daily guards are active.",
            "watchlist_summary": "Evaluating live candidates.",
            "full_summary": "Market open. Bot is scanning for qualified trades.",
        }

    update_status(status)

from dotenv import load_dotenv
from scoring_engine import calculate_weighted_score
from volatility import get_atr, calculate_position_size
from small_cap_scanner import get_small_cap_candidates
from rotation_manager import find_weakest_position, should_rotate
from trade_guard_v1 import should_force_exit
from rotation_tuner_v1 import approve_rotation
from exit_manager import should_exit, reset_trailing_state, sync_trailing_positions
from order_safety import build_buy_plan, require_paper_endpoint, wait_for_full_close
from pilot_integration import build_protected_pilot_plan, require_pilot_submission_current
from allocation_accounting import require_current as require_allocated_current, remaining_loss_budget, require_account_identity
from pilot_runtime import maintain as maintain_pilot, reconcile_account as reconcile_pilot_account, run_worker as run_pilot_worker
from entry_gate import entry_stop_requested, require_entry_allowed, require_approval_current, require_exit_position_current
from order_intents import OrderBlocked, OrderUncertain, submit_once
from operational_health import publish_safely as publish_operational_health
from cycle_reconcile import reconcile_cycle
from broker_transport import harden_transport
from process_lock import acquire as acquire_process_lock
from pathlib import Path
from daily_risk import check_daily_loss
from switching_tracker import record_bot_candidates
from paper_setup_router import route_entries, order_tag
from enhanced_scanner import get_enhanced_candidates

from alpaca.data.historical.news import NewsClient
from alpaca.data.requests import NewsRequest

from backtest import run_backtest
from risk_manager import can_trade
from adaptive_learning import apply_adaptive_score, get_performance_summary, get_win_loss_summary
from metrics_tracker import record_equity_snapshot
from push_alerts import important_alert

# ===== SETTINGS =====
MAX_DAILY_LOSS_PERCENT = 0.02
PILOT_NATIVE_ONLY = True
START_OF_DAY_EQUITY = None
TRADING_HALTED = False

load_dotenv()

API_KEY = os.getenv("APCA_API_KEY_ID")
SECRET_KEY = os.getenv("APCA_API_SECRET_KEY")
BASE_URL = os.getenv("BASE_URL")
require_paper_endpoint(BASE_URL)
PROCESS_LOCK = acquire_process_lock(Path(__file__).resolve().parent / '.ponder-bot.lock')

strategy = run_backtest()
print(f"Using strategy: {strategy}")

FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY")

WATCHLIST = [
    "AAPL", "AMZN", "NVDA", "MSFT", "GOOGL",
    "META", "TSLA", "AMD", "PLTR", "SOFI",
    "COIN", "RBLX", "U",
    "NFLX", "ORCL", "UBER", "SHOP", "PYPL",
    "HOOD", "AFRM",
    "NET", "DDOG", "CRWD", "PANW", "ZS",
    "MDB", "APP", "UPST",
    "DKNG", "ROKU",
    "F", "GM", "T", "DIS"
]

PAPER_ACCOUNT_SIZE = 200000

MAX_TOTAL_DEPLOYED_PERCENT = 0.30
MAX_SINGLE_TRADE_PERCENT = 0.08
MIN_TRADE_DOLLARS = 500

STOP_LOSS_PERCENT = 0.06
TAKE_PROFIT_PERCENT = 0.12
MAX_POSITIONS = 3

os.environ['APCA_RETRY_MAX'] = '0'
api = tradeapi.REST(API_KEY, SECRET_KEY, BASE_URL)
if getattr(api, '_retry', None) != 0:
    raise RuntimeError('Broker retry configuration could not be verified; refuse startup.')
harden_transport(api)
news_client = NewsClient(api_key=API_KEY, secret_key=SECRET_KEY)

last_buy_day = None
operations_health_ok = False
reconciliation_entry_hold = True

ALERT_CACHE = {}


def log(message):
    with open("log.txt", "a") as f:
        f.write(f"{datetime.now()} | {message}\n")
def notify_discord(message):
    url = os.getenv("DISCORD_WEBHOOK_URL")

    try:
        priority = "default"
        tags = "chart_with_upwards_trend"

        upper_msg = str(message).upper()

        if "BOT ERROR" in upper_msg or "STOP_TRADING" in upper_msg or "EMERGENCY" in upper_msg:
            priority = "urgent"
            tags = "rotating_light"
        elif "BUY" in upper_msg:
            priority = "high"
            tags = "moneybag"
        elif "SELL" in upper_msg:
            priority = "high"
            tags = "warning"
        elif "ROTATION" in upper_msg:
            priority = "high"
            tags = "twisted_rightwards_arrows"
        elif "WEAK POSITION" in upper_msg:
            priority = "high"
            tags = "warning"
        elif "SCANNER" in upper_msg:
            priority = "default"
            tags = "mag"

        important_alert("Ponder Invest AI", message, priority, tags)

    except Exception as e:
        try:
            log(f"PUSH | failed | {e}")
        except Exception:
            pass

    if not url:
        log("DISCORD | missing webhook url")
        return

    try:
        requests.post(url, json={"content": message}, timeout=5)
    except Exception as e:
        log(f"DISCORD | failed | {e}")


def alert_once(key, message, cooldown_seconds=1800):
    now = time.time()
    last = ALERT_CACHE.get(key, 0)

    if now - last >= cooldown_seconds:
        ALERT_CACHE[key] = now
        notify_discord(message)


def market_is_open():
    global operations_health_ok
    try:
        clock = api.get_clock()
        operations_health_ok = publish_operational_health(Path(__file__).resolve().parent, 'market_clock',
                                   market_open=clock.is_open, clock_timestamp=clock.timestamp)
        return clock.is_open
    except Exception as e:
        print(f"ERROR | market clock | {e}")
        return False


def get_positions():
    return api.list_positions()


def already_holding(symbol):
    return any(p.symbol == symbol for p in get_positions())


def calculate_trade_dollars(score):
    account = api.get_account()
    buying_power = float(account.buying_power)

    if score >= 50:
        dollars = buying_power * 0.08
    elif score >= 35:
        dollars = buying_power * 0.06
    elif score >= 20:
        dollars = buying_power * 0.04
    elif score >= 10:
        dollars = buying_power * 0.025
    else:
        dollars = MIN_TRADE_DOLLARS

    max_single_trade = buying_power * MAX_SINGLE_TRADE_PERCENT

    dollars = min(dollars, max_single_trade)
    dollars = max(dollars, MIN_TRADE_DOLLARS)

    return round(dollars, 2)

def get_deployed_value():
    total = 0

    for p in get_positions():
        total += float(p.market_value)

    return total


def get_trend(symbol):
    data = yf.download(symbol, period="6mo", interval="1d", auto_adjust=True, progress=False)

    if data.empty:
        return "bad_data"

    data["SMA20"] = data["Close"].rolling(20).mean()
    data["SMA50"] = data["Close"].rolling(50).mean()

    latest = data.iloc[-1]

    close = float(latest["Close"].iloc[0])
    sma20 = float(latest["SMA20"].iloc[0])
    sma50 = float(latest["SMA50"].iloc[0])

    if close > sma20 > sma50:
        return "bullish"
    elif close < sma20 < sma50:
        return "bearish"
    else:
        return "neutral"


def finnhub_analyst_score(symbol):
    try:
        url = "https://finnhub.io/api/v1/stock/recommendation"
        params = {"symbol": symbol, "token": FINNHUB_API_KEY}

        response = requests.get(url, params=params, timeout=10)
        data = response.json()

        if not data:
            log(f"{symbol} | analyst_score=0 | no Finnhub data")
            return 0

        latest = data[-1]

        strong_buy = latest.get("strongBuy", 0)
        buy_count = latest.get("buy", 0)
        sell_count = latest.get("sell", 0)
        strong_sell = latest.get("strongSell", 0)

        score = (strong_buy * 2) + buy_count - sell_count - (strong_sell * 2)

        log(f"{symbol} | analyst_score={score}")
        return score

    except Exception as e:
        log(f"ERROR | finnhub {symbol} | {e}")
        return 0


def news_score(symbol):
    try:
        request = NewsRequest(symbols=symbol, limit=10)
        news = news_client.get_news(request)

        if not news:
            log(f"{symbol} | news_score=0 | no news")
            return 0

        bullish_words = [
            "beat", "growth", "surge", "rally", "upgrade",
            "raises", "record", "profit", "strong", "ai"
        ]

        bearish_words = [
            "miss", "lawsuit", "downgrade", "falls",
            "drop", "weak", "loss", "cuts"
        ]

        score = 0

        for article in news:
            headline = safe_headline_text(article).lower()

            for word in bullish_words:
                if word in headline:
                    score += 1

            for word in bearish_words:
                if word in headline:
                    score -= 1

        log(f"{symbol} | news_score={score}")
        return score

    except Exception as e:
        log(f"ERROR | news {symbol} | {e}")
        return 0





def safe_headline_text(item):
    """
    Handles news items that may be objects, dicts, tuples, or strings.
    Prevents: tuple object has no attribute headline.
    """
    try:
        if item is None:
            return ""
        if isinstance(item, str):
            return item
        if isinstance(item, dict):
            return str(item.get("headline") or item.get("title") or item.get("summary") or "")
        if isinstance(item, (tuple, list)):
            return " ".join(str(x) for x in item if x is not None)
        return str(
            getattr(item, "headline", None)
            or getattr(item, "title", None)
            or getattr(item, "summary", None)
            or item
        )
    except Exception:
        return ""




def classify_setup(symbol, trend, analyst, news, score, final_score, adaptive_reason=""):
    """Classify the research setup for trade memory only.

    This does not decide whether to trade. It only labels why an already-
    selected candidate looked interesting so later learning can group outcomes.
    """
    try:
        symbol = str(symbol or "").upper()
        trend = str(trend or "").lower()
        adaptive = str(adaptive_reason or "").lower()
        analyst_val = float(analyst or 0)
        news_val = float(news or 0)
        score_val = float(score or 0)
        final_val = float(final_score or 0)
    except Exception:
        return "current_bot"

    # One extra category requested: day-trade shadow.
    # This is only a research label for fast/high-confidence opportunities.
    if final_val >= 80 and ("momentum" in adaptive or news_val >= 2):
        return "day_trade_shadow"

    if trend == "bullish" and final_val >= 75 and news_val >= 1:
        return "breakout"

    if "momentum" in adaptive or (final_val >= 70 and score_val >= 60):
        return "momentum"

    if trend == "bullish" and analyst_val >= 4 and news_val == 0:
        return "pullback"

    if trend in {"neutral", "bad_data"} and analyst_val >= 4 and final_val >= 65:
        return "oversold"

    return "current_bot"

def build_entry_reason(symbol, final_score, adaptive_reason, base_score=None, setup=None):
    parts = [
        "qualified candidate passed risk checks",
        f"symbol={symbol}",
        f"final_score={final_score}",
    ]
    if base_score is not None:
        parts.append(f"base_score={base_score}")
    if setup:
        parts.append(f"setup={setup}")
    if adaptive_reason:
        parts.append(f"adaptive={adaptive_reason}")
    return " | ".join(str(p) for p in parts)

def get_momentum_score(symbol):
    """
    Safe momentum score fallback.
    Returns bounded -10 to +10 score.
    Never breaks bot if data fails.
    """
    try:
        import yfinance as yf
        data = yf.download(symbol, period="5d", interval="5m", progress=False)

        if data is None or len(data) < 10:
            return 0

        close = data["Close"].dropna()
        if len(close) < 10:
            return 0

        def _scalar_close(value):
            # yfinance may return either a scalar or a one-column Series.
            if hasattr(value, "iloc"):
                value = value.iloc[0]
            if hasattr(value, "iloc"):
                value = value.iloc[0]
            return float(value)

        first = _scalar_close(close.iloc[0])
        last = _scalar_close(close.iloc[-1])

        if first <= 0:
            return 0

        pct_change = ((last - first) / first) * 100
        score = max(-10, min(10, pct_change * 2))
        return round(score, 2)

    except Exception as e:
        try:
            log(f"ERROR | momentum {symbol} | {e}")
        except Exception:
            pass
        return 0


def prepare_buy(symbol, replacing_symbol=None):
    worker=globals().get('maintenance_thread')
    if worker is not None and not worker.is_alive():
        raise ValueError('Independent order-maintenance worker is not running')
    ownership = maintain_pilot(api, Path(__file__).resolve().parent, BASE_URL, allow_cancel=True)
    if ownership['global_entry_hold']:
        raise ValueError('Pending or unverified owned order holds new entries')
    risk = reconcile_pilot_account(api, Path(__file__).resolve().parent, ownership)
    if risk['halts']:
        raise ValueError('Allocated-capital loss halt is active')
    risk_state = require_allocated_current(Path(__file__).resolve().parent)
    price = float(api.get_latest_trade(symbol).price)
    atr = get_atr(symbol)
    account = api.get_account()
    require_account_identity(Path(__file__).resolve().parent, account)
    return build_protected_pilot_plan(symbol, price, atr, account, get_positions(),
        api.list_orders(status="open", limit=500), api.get_asset(symbol),
        replacing_symbol=replacing_symbol, allocated_nav=risk_state['last_nav'],
        max_planned_loss=remaining_loss_budget(risk_state))


def prepare_rotation_entry(symbol, replacing_symbol, setup):
    if not operations_health_ok:
        raise ValueError('Operational reporting is unavailable; discretionary rotation held')
    if reconciliation_entry_hold:
        raise ValueError('Order reconciliation holds discretionary rotation')
    plan = prepare_buy(symbol, replacing_symbol=replacing_symbol)
    require_entry_allowed(api, BASE_URL, Path(__file__).resolve().parent,
                          symbol, setup, plan['price'], MAX_DAILY_LOSS_PERCENT)
    return plan


def buy(symbol, score, entry_reason=None, setup="current_bot"):
    entry_reason = entry_reason or f"current_bot entry | score={score}"
    try:
        plan = prepare_buy(symbol)
        if plan.get('order_class') == 'bracket':
            require_allocated_current(Path(__file__).resolve().parent)
    except Exception as error:
        log(f"SKIP BUY | {symbol} | {error}")
        set_why_not_trading(f"Entry blocked for {symbol}.", str(error), "blocked")
        return None
    price, atr, shares, dollars = (plan[key] for key in ("price", "atr", "shares", "dollars"))

    log(f"BUY {symbol} | price={price:.2f} | ATR={atr} | shares={shares} | dollars={dollars:.2f}")
    reset_trailing_state(symbol)

    try:
        allowed, reason = can_trade(symbol, score)
        if not allowed:
            raise ValueError(reason)
        if not operations_health_ok:
            raise ValueError('Operational reporting is unavailable; entry held')
        if reconciliation_entry_hold:
            raise ValueError('Order reconciliation holds new entries')
        approval = require_entry_allowed(api, BASE_URL, Path(__file__).resolve().parent,
                              symbol, setup, price, MAX_DAILY_LOSS_PERCENT)
    except Exception as error:
        log(f"FINAL ENTRY BLOCK | {symbol} | {error}")
        set_why_not_trading(f"Entry blocked for {symbol}.", str(error), "blocked")
        return None

    try:
        tag = {'trend_continuation_v1': 'ps1-tc', 'trend_pullback_v1': 'ps1-tp'}.get(setup, 'ps1-base')
        order_size = {'qty': plan['quantity']} if 'quantity' in plan else {'notional': dollars}
        order_terms = {name: plan[name] for name in ('order_class', 'stop_loss', 'take_profit', 'limit_price') if name in plan}
        final_guard = (lambda: require_pilot_submission_current(api, plan, approval, Path(__file__).resolve().parent)) if 'quantity' in plan else (lambda: require_approval_current(approval, Path(__file__).resolve().parent))
        try:
            action_handle=acquire_process_lock(Path(__file__).resolve().parent/'.pilot-order-action.lock')
        except RuntimeError:
            raise OrderBlocked('Order maintenance is active; obtain fresh entry inputs later')
        with action_handle:
            order = submit_once(api, Path(__file__).resolve().parent / 'order_intents.sqlite3',
                                symbol, 'buy', intent_tag=tag,
                                before_submit=final_guard, **order_size,
                                type=plan.get('type', 'market'), time_in_force=plan.get('time_in_force', 'day'), **order_terms)
    except (OrderBlocked, OrderUncertain) as error:
        log(f"ORDER RECONCILIATION HOLD | buy {symbol} | {type(error).__name__}")
        set_why_not_trading(f"Entry held for {symbol} pending order reconciliation.",
                            type(error).__name__, 'blocked')
        return None
    if str(getattr(order, "status", "")).lower() in {"rejected", "canceled", "expired"}:
        log(f"BUY NOT ACCEPTED | {symbol} | status={order.status}")
        return None

    print(f"BUY placed: {symbol} | ${dollars}")
    log(f"BUY | {symbol} | dollars={dollars:.2f} | score={score} | reason=order submitted")
    notify_discord(f"🟢 BUY PLACED | {symbol} | ${dollars:.2f} | score={score}")

    set_why_not_trading(
        f"Buy order submitted for {symbol}; awaiting broker fills.",
        "Submission is not a confirmed fill",
        "pending"
    )

    # Durable intent already records the submission. Only broker execution
    # reconciliation may write financial outcomes; never guess a fill here.
    return order

def sell(symbol, qty, reason):
    sell_price = None
    pnl = None
    pnl_pct = None

    try:
        sell_price = float(api.get_latest_trade(symbol).price)
        for pos in get_positions():
            if pos.symbol == symbol:
                entry = float(pos.avg_entry_price)
                pnl = (sell_price - entry) * float(qty)
                pnl_pct = (sell_price - entry) / entry
                break
    except Exception as e:
        log(f"TRADE MEMORY ERROR | pre-sell calc {symbol} | {e}")

    current_positions = [position for position in get_positions() if position.symbol == symbol]
    if len(current_positions) != 1:
        raise OrderBlocked('Protective sale requires a current long position')
    actual_qty = float(current_positions[0].qty)
    requested_qty = float(qty)
    if not all(math.isfinite(value) and value > 0 for value in (actual_qty, requested_qty)):
        raise OrderBlocked('Invalid current or requested protective sale quantity')
    if any(order.symbol == symbol for order in api.list_orders(status='open', limit=500)):
        raise OrderBlocked('Symbol has a pending order; reconcile before another sale')
    qty = min(requested_qty, actual_qty)
    order = submit_once(api, Path(__file__).resolve().parent / 'order_intents.sqlite3',
                        symbol, 'sell', intent_tag='ps1-base', qty=qty,
                        before_submit=lambda: require_exit_position_current(api, symbol, qty),
                        type='market', time_in_force='day')

    print(f"SELL placed: {symbol} | {reason}")
    log_learning_event("LEARNING_SHADOW_SELL", symbol=symbol, qty=qty, reason=reason, open_pl=pnl)
    # LEARNING_SHADOW_SELL
    log(f"SELL SUBMITTED | {symbol} | reason={reason} | estimated_pretrade_pl={pnl}")
    notify_discord(f"🔴 SELL PLACED | {symbol} | qty={qty} | reason={reason}")

    # Actual exits, quantities and account P/L come from broker reconciliation.
    return order


def manage_existing_positions():
    positions = get_positions()
    try:
        sync_trailing_positions(positions)
    except Exception as error:
        log(f"TRAILING STATE ERROR | {error} | fixed protective exits remain active")

    for p in positions:
        symbol = p.symbol
        if globals().get('PILOT_NATIVE_ONLY',False) or symbol in globals().get('native_managed_symbols', frozenset()):
            log(f'NATIVE PROTECTION | {symbol} | broker bracket manages exits; no duplicate software sale')
            continue
        guard_exit = False
        # TRADE GUARD V1: conservative fast loser protection
        try:
            qty = float(p.qty)
            pnl_pct = float(p.unrealized_plpc) * 100
            guard_exit, guard_reason = should_force_exit(symbol, pnl_pct)
        except Exception as e:
            log(f"TRADE GUARD | error | {symbol} | {e}")
        if guard_exit:
            try:
                log(f"TRADE GUARD | FORCE EXIT | {symbol} | pnl_pct={pnl_pct:.2f}% | reason={guard_reason}")
                sell(symbol, qty, guard_reason)
            except Exception as error:
                try:
                    log(f"PROTECTIVE EXIT UNCERTAIN | {symbol} | {type(error).__name__}")
                except Exception:
                    pass
            continue

        qty = abs(float(p.qty))
        entry = float(p.avg_entry_price)
        current = float(p.current_price)

        change = (current - entry) / entry

        log(f"P/L | {symbol} | {change:.2%}")

        if change <= -0.04:
            alert_once(f"weak_position_{symbol}", f"⚠️ WEAK POSITION | {symbol} | P/L {change:.2%}", 3600)

        try:
            if change <= -STOP_LOSS_PERCENT:
                sell(symbol, qty, "stop loss")
            elif change >= TAKE_PROFIT_PERCENT:
                sell(symbol, qty, "take profit")
            elif get_trend(symbol) == "bearish":
                sell(symbol, qty, "trend bearish")
            else:
                exit_now, reason = should_exit(p, get_trend)
                if exit_now:
                    sell(symbol, qty, reason)
        except Exception as error:
            try:
                log(f"PROTECTIVE EXIT HOLD | {symbol} | {type(error).__name__}")
            except Exception:
                pass
            continue

def daily_loss_check():
    global START_OF_DAY_EQUITY, TRADING_HALTED

    account = api.get_account()
    state = check_daily_loss(account.equity, account.last_equity, api.get_clock().timestamp, MAX_DAILY_LOSS_PERCENT)
    START_OF_DAY_EQUITY = state['baseline_equity']
    TRADING_HALTED = state['halted']
    log(f"DAILY LOSS CHECK | session={state['session_date']} | baseline={START_OF_DAY_EQUITY} | loss={state['last_loss_fraction']:.2%} | halted={TRADING_HALTED}")
    return not TRADING_HALTED

def collect_candidate_research(market_trend, research_only=False):
    candidates = []

    try:
        enhanced = []
        small_caps = get_small_cap_candidates()
        enhanced = get_enhanced_candidates()
        small_caps = list(set(small_caps + enhanced))
    except Exception as e:
        log(f"Small-cap scanner error: {e}")
        small_caps = []
        enhanced = []

    dynamic_watchlist = list(dict.fromkeys(WATCHLIST + small_caps + enhanced))
    log(f"Dynamic watchlist: {dynamic_watchlist}")
    log(f"SCANNER | enhanced candidates={enhanced}")
    if enhanced and not research_only:
        alert_once("scanner_candidates", f"🔎 SCANNER | Enhanced candidates found: {enhanced}", 1800)

    for symbol in dynamic_watchlist:
        if symbol == "SPY":
            continue

        if already_holding(symbol):
            continue

        trend = get_trend(symbol)
        analyst = finnhub_analyst_score(symbol)
        news = news_score(symbol)

        trend_score = 100 if trend == "bullish" else 0

        total = calculate_weighted_score(
            trend_score=trend_score,
            analyst_score=analyst * 10,
            news_score=max(0, min(100, news * 10)),
            momentum_score=get_momentum_score(symbol),
            volatility_score=50,
        )

        log(f"{symbol} | trend={trend} | analyst={analyst} | news={news} | total={total}")

        if trend == "bullish" and analyst >= 3 and news >= 0:
            candidates.append({
                "symbol": symbol,
                "score": total,
                "trend": trend,
                "analyst": analyst,
                "news": news,
            })

    candidates.sort(key=lambda x: x.get("score", 0), reverse=True)
    try:
        record_bot_candidates(candidates, market_trend, get_positions(), switching_execution_enabled=not research_only)
    except Exception as error:
        log(f"SWITCHING TRACKER ERROR | {type(error).__name__}")

    # --- SHADOW LEARNING V2 (RESEARCH ONLY) ---
    try:
        run_shadow_learning_v2(
            positions=get_positions(),
            candidates=candidates,
            log_func=log
        )
    except Exception as e:
        log(f"SHADOW V2 ERROR | {e}")

    return candidates, enhanced


def run_bot():
    global last_buy_day, reconciliation_entry_hold, native_managed_symbols

    print("\n--- Bot cycle ---")
    log("NEW CYCLE")
    ownership = maintain_pilot(api, Path(__file__).resolve().parent, BASE_URL, allow_cancel=True)
    native_managed_symbols = ownership.get('native_symbols', frozenset())
    reconciliation = reconcile_cycle(api, Path(__file__).resolve().parent / 'order_intents.sqlite3')
    reconciliation_entry_hold = ownership['global_entry_hold'] or reconciliation['global_entry_hold'] or bool(reconciliation['holds'])
    if reconciliation_entry_hold:
        log('ORDER RECONCILIATION | new entries held; protective exits remain enabled')

    try:
        account_snapshot = api.get_account()
        open_pl_snapshot = 0
        for p in get_positions():
            open_pl_snapshot += float(p.unrealized_pl)

        record_equity_snapshot(
            portfolio_value=float(account_snapshot.portfolio_value),
            buying_power=float(account_snapshot.buying_power),
            open_pl=open_pl_snapshot
        )
    except Exception as e:
        log(f"METRICS ERROR | equity snapshot | {e}")

    if not market_is_open():
        log("SKIP BUY | market closed")
        alert_once("market_closed_status", "📴 Ponder Invest AI | Market closed | bot online and waiting", 21600)

        update_status({
            "market_trend": "closed",
            "watchlist": [],
            "top_candidates": [],
            "positions": len(get_positions()),
            "slots_available": 0,
            "why_not_trading": "Market is currently closed.",
            "last_skip_reason": "Market closed",
            "trading_state": "waiting",
            "status_updated_at": datetime.now().isoformat(timespec="seconds"),
            "summary": {
                "market_summary": "Market is currently closed.",
                "opportunity_summary": "No trading opportunities while market is closed.",
                "risk_summary": "No new trade risk while bot is idle.",
                "watchlist_summary": "Scanner will resume when the market opens.",
                "full_summary": "Market closed. Bot is online, idle, and waiting for the next trading session."
            }
        })

        return

    # Manage open positions first
    manage_existing_positions()
    if entry_stop_requested(Path(__file__).resolve().parent):
        log("ENTRY STOP ACTIVE | protective position management completed; no new entries")
        set_why_not_trading("Entry stop is active; protective exits remain available.",
                            "STOP_TRADING file exists", "stopped")
        return
    set_why_not_trading("Scanning for qualified trades.", "", "scanning")

    try:
        allocated_risk = reconcile_pilot_account(api, Path(__file__).resolve().parent, ownership)
        if allocated_risk['halts']:
            set_why_not_trading('Allocated-capital loss halt is active.',
                                'Protective broker orders remain in force; review required.', 'halted')
            return
    except Exception as error:
        log('PILOT ACCOUNTING HOLD | ' + type(error).__name__)
        set_why_not_trading('Allocated-capital reconciliation is unverified.',
                            'No new entries; protective position management remains active.', 'blocked')
        return

    if not daily_loss_check():
        set_why_not_trading(
            "Daily loss limit reached.",
            "Daily loss check failed",
            "halted"
        )
        return

    today = datetime.now().date()
    log("TRADE FREQUENCY | multi-trade mode active | daily cap controlled by risk manager")

    # Buy logic can run multiple times per day.
    # Daily trade count is controlled by risk_manager.py.

    market_trend = get_trend("SPY")
    log(f"SPY trend={market_trend}")

    if market_trend == "bullish":
        set_why_not_trading(
            "Scanning for qualified trades.",
            "Scanning active",
            "scanning",
        )

    if market_trend != "bullish":
        if market_trend in ("neutral", "bearish"):
            try:
                research_candidates, _ = collect_candidate_research(market_trend, research_only=True)
                log_evidence(
                    "RESEARCH_SCAN_OBSERVED",
                    reason_code="ENTRY_GATE_REMAINS_BLOCKED",
                    market_trend=market_trend,
                    candidate_count=len(research_candidates),
                    research_only=True,
                )
            except Exception as error:
                log(f"RESEARCH CONTINUITY ERROR | {type(error).__name__}")
                log_evidence(
                    "RESEARCH_SCAN_UNAVAILABLE",
                    reason_code="RESEARCH_CALLBACK_FAILED",
                    market_trend=market_trend,
                    research_only=True,
                )
        log("SKIP BUY | SPY not bullish")
        log_evidence(
            "MARKET_GATE_BLOCKED",
            symbol="SPY",
            reason_code="SPY_NOT_BULLISH",
            reason=f"SPY trend is {market_trend}",
            market_trend=market_trend,
        )
        set_why_not_trading(
            f"SPY trend is {market_trend}; bot only buys in bullish markets.",
            f"SPY not bullish ({market_trend})",
            "waiting"
        )
        return

    positions = get_positions()
    current_positions = len(positions)
    slots_available = MAX_POSITIONS - current_positions
    rotation_mode = False
    weakest_position = None

    if slots_available <= 0:
        weakest_position = find_weakest_position(positions)
        rotation_mode = True
        log(f"ROTATION CHECK | max positions reached | weakest={weakest_position}")
        slots_available = 1

    candidates, enhanced = collect_candidate_research(market_trend)

    if len(candidates) == 0 and enhanced:
        log(f"LEARNING MODE | no scored candidates | using enhanced fallback={enhanced[:2]}")
        for fallback_symbol in enhanced[:2]:
            candidates.append({"symbol": fallback_symbol, "score": 65, "trend": "enhanced_fallback", "analyst": 0, "news": 0})

    if len(candidates) == 0:
        log_evidence(
            "NO_QUALIFIED_CANDIDATES",
            reason_code="NO_BULLISH_CANDIDATES",
            reason="Scanner found no bullish candidates that passed current inputs.",
            market_trend=market_trend,
            enhanced_candidate_count=len(enhanced),
        )
        set_why_not_trading(
            "No qualified candidates found this cycle.",
            "Scanner found no bullish candidates that passed score inputs",
            "waiting"
        )
        return

    try:
        routing = route_entries(candidates, market_trend, api, BASE_URL)
        log(f"PAPER SETUP ROUTER | selected={routing['selected']} | reason={routing['reason']}")
    except Exception as error:
        log(f"PAPER SETUP ROUTER ERROR | {type(error).__name__} | new entries blocked")
        return
    allowed_symbols = set(routing['allowed_symbols'])
    candidates = [candidate for candidate in candidates if candidate.get('symbol') in allowed_symbols]
    if not candidates:
        set_why_not_trading("Paper setup router is waiting.", routing['reason'], "waiting")
        return

    for candidate_rank, candidate in enumerate(candidates, start=1):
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
        score = candidate.get("score", 0)
        trend = candidate.get("trend", "unknown")
        analyst = candidate.get("analyst", 0)
        news = candidate.get("news", 0)
        final_score, adaptive_reason = score, 'Pilot uses fixed scanner score; legacy submission-based learning is not applied.'
        log(f"ADAPTIVE | {symbol} | {adaptive_reason}")
        log(f"CONFIDENCE | {symbol} | base_score={score} | final_score={final_score}")

        if final_score >= 75:
            alert_once(
                f"high_confidence_{symbol}",
                f"🔥 HIGH CONFIDENCE | {symbol} | score={final_score}",
                1800
            )

        if rotation_mode:
            rotate_ok, rotate_reason = should_rotate(weakest_position, final_score)
            if not rotate_ok:
                log(f"NO ROTATION | candidate={symbol} | reason={rotate_reason}")
                set_why_not_trading(
                    f"Rotation blocked for {symbol}.",
                    rotate_reason,
                    "blocked"
                )
                continue

            allowed, reason = can_trade(symbol, final_score)
            if not allowed:
                log(f"ROTATION BLOCKED BY RISK | candidate={symbol} | reason={reason}")
                set_why_not_trading(
                    f"Rotation blocked for {symbol}.",
                    reason,
                    "blocked"
                )
                continue

            try:
                prepare_rotation_entry(symbol, weakest_position["symbol"], routing['selected'])
            except Exception as error:
                log(f"ROTATION BLOCKED BEFORE SALE | {symbol} | {error}")
                continue
            log(f"ROTATION APPROVED | replacing={weakest_position['symbol']} | new={symbol} | score={final_score} | reason={rotate_reason}")
            sale = sell(weakest_position["symbol"], weakest_position["qty"], f"rotation into {symbol}")
            if not wait_for_full_close(api, sale, weakest_position["symbol"]):
                log(f"ROTATION WAIT | {symbol} | source sale not confirmed fully closed; replacement deferred")
                return
            reset_trailing_state(weakest_position["symbol"])
            replacement = buy(symbol, final_score, setup=routing['selected'])
            if replacement is None:
                log(f"ROTATION INCOMPLETE | {symbol} | source closed but replacement blocked; holding cash")
            else:
                notify_discord(f"ROTATION | source close confirmed; replacement order submitted for {symbol}")
            return

        allowed, reason = can_trade(symbol, final_score)
        if not allowed:
            log_learning_event(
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
            notify_discord(f"⏩ SKIP BUY | {symbol} | {reason}")
            set_why_not_trading(
                f"Best candidate {symbol} blocked by risk manager.",
                reason,
                "blocked"
            )
            continue

        setup = routing['selected']
        entry_reason = build_entry_reason(symbol, final_score, adaptive_reason, base_score=score, setup=setup)
        log_learning_event("LEARNING_SHADOW_BUY_DECISION", symbol=symbol, score=final_score, reason=entry_reason, setup=setup)
        # LEARNING_SHADOW_BUY_DECISION
        log(f"BUY DECISION | {symbol} | score={final_score} | setup={setup} | reason={entry_reason}")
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
        order = buy(symbol, final_score, entry_reason=entry_reason, setup=setup)
        if order is None:
            continue
        status = load_bot_status()
        positions_after = len(get_positions())
        status = {
             "market_trend": status.get("market_trend", "open"),
             "watchlist": status.get("watchlist", []),
             "top_candidates": status.get("top_candidates", []),
             "positions": positions_after,
             "slots_available": max(0, MAX_POSITIONS - positions_after),
             "why_not_trading": f"Buy order submitted for {symbol}; awaiting broker fills.",
             "last_skip_reason": "Buy order submitted",
             "trading_state": "pending",
             "status_updated_at": datetime.now().isoformat(timespec="seconds"),
             "summary": {
                 "market_summary": "Market is open.",
                 "opportunity_summary": f"Buy order submitted for {symbol}.",
                 "risk_summary": "Risk manager approved the entry.",
                 "watchlist_summary": "Monitoring open positions and remaining candidates.",
                 "full_summary": f"Market open. Buy submitted for {symbol}; fill and protection reconciliation pending.",
             },
             "last_action": f"BUY {symbol}",
             "last_score": final_score,
        }
        update_status(status)

    last_buy_day = today


def report_pilot_maintenance(report):
    global native_managed_symbols
    if 'native_symbols' in report:
        native_managed_symbols = report['native_symbols']
    management = report.get('management', {})
    if (report.get('error') not in (None,'PILOT_MAINTENANCE_BUSY')) or any(row.get('urgent') for row in management.get('results', [])):
        previous_notice=ALERT_CACHE.get('pilot_protection_fault',0)
        alert_once('pilot_protection_fault', 'Ponder paper pilot: order protection needs review; new entries are held.', 600)
        if ALERT_CACHE.get('pilot_protection_fault',0)!=previous_notice:
            important_alert('Ponder paper protection hold',
                'Owned-order protection is unverified. New entries are held; review Ponder.',
                priority='high',tags='warning')
    return report


print("Paper pilot scans every 5 minutes; owned-order maintenance every 15 seconds...")
notify_discord("✅ AI trading bot started/restarted and is running.")

maintenance_stop=Event()
def maintenance_api_factory():
    require_paper_endpoint(BASE_URL)
    return harden_transport(tradeapi.REST(API_KEY,SECRET_KEY,BASE_URL))
maintenance_thread=Thread(target=run_pilot_worker,
    args=(maintenance_api_factory,Path(__file__).resolve().parent,BASE_URL,maintenance_stop),
    kwargs={'interval':15,'on_report':report_pilot_maintenance},daemon=True,name='paper-order-maintenance')
maintenance_thread.start()
next_scan = 0.0
while True:
    try:
        if time.monotonic() >= next_scan:
            operations_health_ok = publish_operational_health(Path(__file__).resolve().parent, 'cycle_started')
            run_bot()
            operations_health_ok = publish_operational_health(Path(__file__).resolve().parent, 'cycle_finished')
            next_scan = time.monotonic() + 300
        else:
            if not maintenance_thread.is_alive():
                report_pilot_maintenance({'error':'PILOT_WORKER_STOPPED'})
                raise RuntimeError('Paper order-maintenance worker stopped; entries must remain held')
    except Exception as e:
        try:
            operations_health_ok = publish_operational_health(Path(__file__).resolve().parent, 'cycle_error')
        except Exception:
            pass
        print("Bot error:", e)
        log(f"ERROR | {e}")
        notify_discord(f"🚨 BOT ERROR | {e}")

        next_scan = time.monotonic() + 300
    time.sleep(15)
