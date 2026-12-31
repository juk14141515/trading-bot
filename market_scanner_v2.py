from datetime import datetime, timedelta
import fcntl
import json
import math
import os
from pathlib import Path
import re
import time
import pandas as pd
import yfinance as yf

# Scanner v1 universe: liquid large/mega-cap names
SYMBOLS = [
    "AAPL", "MSFT", "NVDA", "AMD", "AMZN", "GOOGL", "META", "TSLA",
    "AVGO", "NFLX", "COST", "ADBE", "CRM", "ORCL", "INTC", "QCOM",
    "MU", "SMCI", "PLTR", "COIN", "UBER", "SHOP", "NOW", "PANW",
    "SNOW", "CRWD", "ARM", "TSM", "ASML", "QQQ", "SPY"
]

DAYS_BACK = 20
INTERVAL = "1d"

MIN_PRICE = 5
MIN_AVG_VOLUME = 1_000_000
DISCOVERY = Path('/srv/ponder-market-watch/latest.json')
MAX_DISCOVERY = 40
MAX_LIVE_CANDIDATES = 20


def discovery_symbols(path=DISCOVERY, now=None, maximum=MAX_DISCOVERY):
    """Bounded live shortlist from the broad historical collector, not a new gate.

    Preserve fixed legacy coverage if discovery is unavailable. Unsupported
    symbols and missing/stale histories do not enter the live shortlist.
    """
    now=time.time() if now is None else now
    try:
        if path.is_symlink() or path.stat().st_size>1_000_000:raise ValueError('Invalid discovery report')
        report=json.loads(path.read_text())
        if report.get('version')!=1 or not 0<=now-report['updated_at']<=43200:raise ValueError('Stale discovery report')
        rows=[]
        for band in ('5','10','20','200'):
            for horizon in ('short','medium','long'):
                rows.extend(report.get('price_bands',{}).get(band,{}).get(horizon,[]))
        for horizon in ('short','medium','long'):rows.extend(report.get('tops',{}).get(horizon,[]))
        symbols=[]
        for row in rows:
            symbol=row.get('symbol','')
            if (not re.fullmatch(r'[A-Z]{1,5}',symbol) or symbol in symbols
                    or row.get('status')!='scored' or row.get('asof')!=report['asof']):continue
            if type(row.get('price')) not in (int,float) or not math.isfinite(row['price']) or row['price']<=0:continue
            symbols.append(symbol)
        return symbols[:maximum],dict(status='current',coverage=report.get('coverage',{}),asof=report['asof'])
    except (OSError,ValueError,KeyError,TypeError):
        return [],dict(status='unavailable_or_stale',coverage={})


def research_symbols(asof,path=Path('/srv/ponder-research-nominations/latest.json'),now=None,maximum=4):
    """Names to re-score, never scores/exits to import or trade approvals."""
    now=time.time() if now is None else now
    if not 0<=maximum<=4:raise ValueError('At most four research slots')
    if not isinstance(asof,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',asof):return []
    try:
        if path.is_symlink() or path.stat().st_size>500_000:raise ValueError('Invalid research handoff')
        value=json.loads(path.read_text())
        if (value.get('version')!=1 or value.get('execution_enabled') is not False
                or value.get('policy')!='symbol_nomination_only' or value.get('asof')!=asof
                or not 0<=now-value['updated_at']<=1800):raise ValueError('Research handoff stale or incompatible')
        selected=[]
        for row in value.get('nominations',[])[:12]:
            symbol=row.get('symbol','')
            if (not re.fullmatch(r'[A-Z]{1,5}',symbol) or row.get('reference_session')!=asof
                    or row.get('eligibility')!='recheck_only' or row.get('strategy_deployment_approved') is not False):continue
            origins=row.get('origins',[])
            if not origins or not all(isinstance(r,dict) and r.get('eligible_for_scanner_recheck') is True
                and type(r.get('source_score')) in (int,float) and math.isfinite(r['source_score'])
                and 80<=r['source_score']<=100 and type(r.get('observed_at')) in (int,float)
                and 0<=now-r['observed_at']<=172800 and r.get('reference_session')==asof for r in origins[:6]):continue
            if symbol not in {r['symbol'] for r in selected}:selected.append(dict(row,origins=origins[:6]))
            if len(selected)>=maximum:break
        return selected if maximum else []
    except (OSError,ValueError,KeyError,TypeError):return []


def merge_research_discovery(legacy,discovery,nominations,maximum=MAX_DISCOVERY):
    """Keep legacy symbols and the total download budget unchanged."""
    names=[r['symbol'] for r in nominations if r['symbol'] not in legacy][:4]
    return list(dict.fromkeys(names+discovery))[:maximum]


def select_candidates(rows, equity='500'):
    """Ten quality leaders + up to ten affordable alternatives, same score order.

    Affordability is a discovery heuristic under the initial half-size policy.
    The live engine independently recalculates all current cash/risk limits.
    """
    try:capital=float(equity)
    except (ValueError,TypeError):capital=500
    if not math.isfinite(capital) or capital<=0:capital=500
    ordered=sorted(rows,key=lambda row:(-row['final_score'],-row['entry_score'],row['symbol']))
    selected=ordered[:10];known={r['symbol'] for r in selected}
    affordable=[r for r in ordered if r['symbol'] not in known and r['price']<=capital*.125]
    for row in affordable[:10]:selected.append(row);known.add(row['symbol'])
    for row in ordered:
        if len(selected)>=MAX_LIVE_CANDIDATES:break
        if row['symbol'] not in known:selected.append(row);known.add(row['symbol'])
    return sorted(selected,key=lambda row:(-row['final_score'],-row['entry_score'],row['symbol']))


def flatten(df):
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
    return df.dropna()


def score_symbol(symbol, explanations=None, asof=None):
    def reject(reason):
        if explanations is not None:explanations.append(dict(symbol=symbol,decision='skip',reason=reason))
        return None
    end = datetime.now()
    if asof is not None:
        day=datetime.strptime(asof,'%Y-%m-%d')
        if not 0<=(end-day).total_seconds()<=7*86400:
            return reject('Invalid completed-session date from discovery')
        end=day+timedelta(days=1)
    start = end - timedelta(days=DAYS_BACK + 10)

    df = yf.download(
        symbol,
        start=start.strftime("%Y-%m-%d"),
        end=end.strftime("%Y-%m-%d"),
        interval=INTERVAL,
        progress=False,
        auto_adjust=True,
    )

    if df.empty or len(df) < 20:
        return reject('Fewer than 20 daily bars for the existing trend rule')

    df = flatten(df)
    if len(df)<20:return reject('Fewer than 20 valid daily bars after cleaning')

    close = df["Close"].astype(float)
    volume = df["Volume"].astype(float)

    price = float(close.iloc[-1])
    avg_volume = float(volume.tail(10).mean())

    if price < MIN_PRICE or avg_volume < MIN_AVG_VOLUME:
        return reject('Below existing $5 live price floor' if price<MIN_PRICE else 'Below existing 1,000,000-share average-volume floor')

    sma5 = float(close.tail(5).mean())
    sma20 = float(close.tail(20).mean()) if len(close) >= 20 else float(close.mean())

    change_1d = float((close.iloc[-1] - close.iloc[-2]) / close.iloc[-2] * 100)
    change_5d = float((close.iloc[-1] - close.iloc[-6]) / close.iloc[-6] * 100) if len(close) >= 6 else 0
    change_20d = float((close.iloc[-1] - close.iloc[0]) / close.iloc[0] * 100)

    vol_ratio = float(volume.iloc[-1] / avg_volume) if avg_volume else 1

    pullback_from_sma5_pct = float((price - sma5) / sma5 * 100) if sma5 else 0
    extension_from_sma20_pct = float((price - sma20) / sma20 * 100) if sma20 else 0

    if pullback_from_sma5_pct < -1.0 and pullback_from_sma5_pct > -4.0 and price > sma20:
        entry_zone = "✅ Pullback Entry Zone"
        entry_score = 90
    elif pullback_from_sma5_pct >= -1.0 and pullback_from_sma5_pct <= 2.5 and price > sma20:
        entry_zone = "🟢 Healthy Entry Zone"
        entry_score = 75
    elif extension_from_sma20_pct > 12 or pullback_from_sma5_pct > 5:
        entry_zone = "⚠️ Extended / Wait"
        entry_score = 35
    elif price < sma20:
        entry_zone = "❌ Below Trend"
        entry_score = 20
    else:
        entry_zone = "👀 Watch Only"
        entry_score = 50

    trend_score = 50
    if price > sma5 > sma20:
        trend_score = 90
    elif price > sma20:
        trend_score = 70
    elif price < sma5 < sma20:
        trend_score = 25

    momentum_score = 50
    if change_5d > 8:
        momentum_score = 95
    elif change_5d > 4:
        momentum_score = 80
    elif change_5d > 1:
        momentum_score = 65
    elif change_5d < -4:
        momentum_score = 25

    volume_score = 50
    if vol_ratio > 2:
        volume_score = 90
    elif vol_ratio > 1.3:
        volume_score = 75
    elif vol_ratio < 0.7:
        volume_score = 35

    final_score = round(
        trend_score * 0.35 +
        momentum_score * 0.30 +
        volume_score * 0.15 +
        entry_score * 0.20,
        2
    )

    if final_score >= 80 and entry_score >= 70:
        label = "🔥 Trade-Ready Watch"
    elif final_score >= 75:
        label = "✅ Strong Watch"
    elif final_score >= 65:
        label = "👀 Watch Only"
    else:
        label = "Skip"

    return {
        "symbol": symbol,
        "price": round(price, 2),
        "final_score": final_score,
        "trend_score": trend_score,
        "momentum_score": momentum_score,
        "volume_score": volume_score,
        "change_1d_pct": round(change_1d, 2),
        "change_5d_pct": round(change_5d, 2),
        "change_20d_pct": round(change_20d, 2),
        "volume_ratio": round(vol_ratio, 2),
        "pullback_from_sma5_pct": round(pullback_from_sma5_pct, 2),
        "extension_from_sma20_pct": round(extension_from_sma20_pct, 2),
        "entry_score": entry_score,
        "entry_zone": entry_zone,
        "avg_volume": int(avg_volume),
        "label": label,
        "daily_bar_asof": str(df.index[-1].date()),
        "price_source": "Existing Yahoo adjusted daily close; live engine separately checks a fresh broker trade and price drift",
        "decision_reason": f"Trend {trend_score}, momentum {momentum_score}, volume {volume_score}, entry {entry_score}; {entry_zone}",
    }


def main():
    results = []
    explanations=[]
    added,discovery=discovery_symbols()
    nominations=research_symbols(discovery.get('asof')) if discovery.get('status')=='current' else []
    added=merge_research_discovery(SYMBOLS,added,nominations)
    nomination_by_symbol={r['symbol']:r for r in nominations}
    universe=list(dict.fromkeys(SYMBOLS+added))

    print("Ponder Market Scanner v2")
    print("========================")

    for symbol in universe:
        try:
            print(f"Scanning {symbol}...")
            result = score_symbol(symbol,explanations,asof=discovery.get('asof'))
            if result:
                if symbol in nomination_by_symbol:
                    result['research_nomination']=nomination_by_symbol[symbol]
                    result['decision_reason']+='; paper/shadow nomination independently re-scored; source scores do not boost this score'
                results.append(result)
        except Exception as e:
            print(f"ERROR {symbol}: {type(e).__name__}")
            explanations.append(dict(symbol=symbol,decision='skip',reason='Provider data unavailable'))

    if not results:
        print("No scanner results.")
        return

    df = pd.DataFrame(results)
    df = df.sort_values("final_score", ascending=False)

    equity='500'
    try:
        health=json.loads(Path('/home/ubuntu/ponder-live/data/health.json').read_text())
        if 0<=time.time()-health['at']<=300:equity=health['equity']
    except (OSError,ValueError,TypeError,KeyError):pass
    selected=select_candidates(results,equity)
    # Publish complete files atomically; readers never see a partial JSON write.
    df.to_csv('market_scanner_results_v2.csv.tmp',index=False)
    os.replace('market_scanner_results_v2.csv.tmp','market_scanner_results_v2.csv')
    temporary=Path('top_10_candidates_v2.json.tmp');temporary.write_text(json.dumps(selected,allow_nan=False,indent=2))
    temporary.replace('top_10_candidates_v2.json')
    for row in results:
        explanations.append(dict(symbol=row['symbol'],decision='candidate' if row['symbol'] in {r['symbol'] for r in selected} else 'watch',
                                 score=row['final_score'],entry_score=row['entry_score'],reason=row['decision_reason']))
    report=dict(updated_at=time.time(),legacy_symbols=len(SYMBOLS),discovered_symbols=len(added),symbols_attempted=len(universe),
                candidates_published=len(selected),discovery=discovery,decisions=explanations,
                research_nominations=nominations,research_influence='Symbol discovery only; independent existing scores and every live gate still apply',
                live_price_floor_unchanged=MIN_PRICE,live_volume_floor_unchanged=MIN_AVG_VOLUME,
                research_only_below_price_floor=True,valuation_and_news_scores='Research evidence; not newly weighted into live entry rules')
    target=Path('static/research/scanner_run_latest.json');target.parent.mkdir(parents=True,exist_ok=True)
    temporary=target.with_suffix('.tmp');temporary.write_text(json.dumps(report,allow_nan=False));temporary.replace(target)
    from scanner_journal import export
    try:export(report,selected,Path('research_vault'))
    except OSError:print('Scanner notes export unavailable; candidate publication completed')
    from market_review import record_observations
    try:record_observations(report,results)
    except Exception as error:print('Passive review observations unavailable: '+type(error).__name__+'; candidate publication completed')

    print("\nTOP 15 OPPORTUNITIES")
    print(df.head(15).to_string(index=False))

    print("\nSaved:")
    print("- market_scanner_results_v2.csv")
    print("- top_10_candidates_v2.json")


if __name__ == "__main__":
    Path('logs').mkdir(exist_ok=True)
    with open('logs/market_scanner_v2.lock','a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit('Scanner refresh already running')
        main()
