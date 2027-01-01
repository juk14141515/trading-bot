"""Validated inputs for the existing regime formula. No network, keys or orders."""
import hashlib,importlib.util,json,math,os,re,tempfile,time
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
from news_terms import from_flags
PROJECT=Path('/home/ubuntu/trading-bot')
NEWS=Path('/srv/ponder-research-news/latest.json')
CALENDAR=Path('/srv/ponder-team-observations/calendar.json')
NEWS_TTL=900
CONTEXT_TTL=1800
PUBLICATION_WINDOW=172800
NEUTRAL_FALLBACK=45
INDEXES={'SPY','QQQ','IWM','DIA','ES=F','NQ=F','YM=F','RTY=F'}

def number(value):return float(value) if type(value) in (int,float) and math.isfinite(value) else None
def stamp(value):
    if type(value) in (int,float):return number(value)
    try:
        d=datetime.fromisoformat(str(value).replace('Z','+00:00'));return d.timestamp() if d.tzinfo else None
    except (ValueError,TypeError,OverflowError):return None
def fresh(value,now,ttl):
    value=stamp(value);return value is not None and 0<=now-value<=ttl

def snapshot(path,maximum=2_000_000):
    try:
        path=Path(path)
        if path.is_symlink():return {},None
        with path.open('rb') as handle:raw=handle.read(maximum+1)
        if len(raw)>maximum:return {},None
        value=json.loads(raw)
        return (value,hashlib.sha256(raw).hexdigest()) if isinstance(value,dict) else ({},None)
    except (OSError,ValueError):return {},None

def news_input(path=NEWS,now=None):
    now=time.time() if now is None else now;value,sha=snapshot(path);result={'usable':False,'status':'source_unavailable','source':'existing_finnhub_general',
      'snapshot_sha256':sha,'provider_observed_at':None,'publication_window_seconds':PUBLICATION_WINDOW,'items':[],'rejected':{}}
    providers=[r for r in (value.get('sources') if isinstance(value.get('sources'),list) else []) if isinstance(r,dict) and r.get('source')=='finnhub_general']
    if len(providers)!=1:return result
    provider=providers[0];observed=stamp(provider.get('fetched_at'));result['provider_observed_at']=observed
    if provider.get('status') not in ('current','no_current_headlines'):return result
    if not fresh(value.get('updated_at'),now,NEWS_TTL) or not fresh(observed,now,NEWS_TTL):result['status']='source_stale_or_future';return result
    if value.get('news_schema')!=2:result['status']='article_feed_provenance_missing';return result
    rejected={};accepted=[];seen=set()
    def reject(reason):rejected[reason]=rejected.get(reason,0)+1
    feeds=value.get('news_by_feed',{})
    rows=feeds.get('finnhub_general') if isinstance(feeds,dict) else None
    if not isinstance(rows,list):result['status']='article_feed_provenance_missing';return result
    for row in rows[:30]:
        if not isinstance(row,dict):reject('invalid_record');continue
        if not isinstance(row.get('feed_ids'),list) or 'finnhub_general' not in row['feed_ids']:reject('wrong_feed');continue
        published=number(row.get('datetime'))
        if published is None or not 0<=observed-published<=PUBLICATION_WINDOW:reject('publication_stale_future_or_invalid');continue
        headline=row.get('headline');link=row.get('url','')
        try:
            url=urlsplit(link)
            if url.scheme!='https' or not url.hostname or url.username or url.password:raise ValueError
        except (ValueError,TypeError):reject('unsafe_article_url');continue
        if not isinstance(headline,str) or not headline.strip():reject('empty_headline');continue
        if row.get('reporting_state')=='unverified_language' or re.search(r'\b(rumou?r|unconfirmed|alleged|speculation)\b',headline,re.I):reject('unverified_language');continue
        if link in seen:continue
        signal=row.get('legacy_signal',{})
        try:
            if signal.get('method')!='legacy-impact-v1':raise ValueError
            score,tags=from_flags(signal.get('flags'))
            if score!=signal.get('impact_score') or tags!=signal.get('tags'):raise ValueError
        except (ValueError,TypeError,AttributeError):reject('legacy_term_provenance_invalid');continue
        seen.add(link)
        accepted.append({'headline':' '.join(headline.split())[:240],'source':str(row.get('source',''))[:80],'url':link[:1200],
          'datetime':published,'published_at':published,'provider_observed_at':observed,'feed_ids':['finnhub_general'],'impact_score':score,'tags':tags})
    result.update(rejected=rejected,items=sorted(accepted,key=lambda r:(-r['impact_score'],-r['published_at']))[:8])
    result['usable']=bool(accepted) or provider.get('status')=='no_current_headlines'
    result['status']='validated_headlines' if accepted else 'no_current_headlines' if result['usable'] else 'no_valid_general_headlines'
    return result

def calendar(path,now):
    spec=importlib.util.spec_from_file_location('validated_regime_calendar',PROJECT/'deployment/ponder-live/ponder_live/maturity.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module.Calendar.load(path,now)

def context_input(project,cal,now):
    raw,sha=snapshot(Path(project)/'static/research/market_intelligence_latest.json')
    result={'usable':False,'status':'market_context_unavailable','snapshot_sha256':sha,'observed_at':stamp(raw.get('updated_at')),'reference_session':None}
    if not cal or not fresh(result['observed_at'],now,CONTEXT_TTL):return {},{},result
    # Price context uses completed daily bars, not research-outcome finality.
    reference=max((day for day,r in cal.records.items() if r['close']<=now),default='')
    intraday=max((day for day,r in cal.records.items() if r['open']<=now),default='')
    result.update(reference_session=reference,sell_reference_session=intraday)
    brief=raw.get('overnight_brief',{});moves=[];symbols=set()
    if not isinstance(brief,dict):return {},{},result
    for row in (brief.get('index_moves') if isinstance(brief.get('index_moves'),list) else [])[:16]:
        if not isinstance(row,dict):continue
        symbol=row.get('symbol')
        if symbol not in INDEXES or symbol in symbols or row.get('daily_bar_asof')!=reference or not fresh(row.get('observed_at'),now,CONTEXT_TTL):continue
        price,change=number(row.get('price')),number(row.get('change_1d_pct'))
        if price is None or price<=0 or change is None or abs(change)>100:continue
        symbols.add(symbol);moves.append({'symbol':symbol,'price':price,'change_1d_pct':change,'daily_bar_asof':reference,'observed_at':row['observed_at']})
    if not {'SPY','QQQ','IWM','DIA'}<=symbols:result['status']='dated_index_context_incomplete';return {},{},result
    # Existing risk-label boundaries, recomputed only from dated verified index rows.
    average=sum(r['change_1d_pct'] for r in moves)/len(moves)
    risk=80 if average>.8 else 65 if average>.2 else 50 if average>-.3 else 35 if average>-1 else 20
    sell=[]
    sell_context=raw.get('sell_intelligence',{})
    if not isinstance(sell_context,dict):return {},{},result
    for row in (sell_context.get('sell_candidates') if isinstance(sell_context.get('sell_candidates'),list) else [])[:40]:
        if not isinstance(row,dict):continue
        pressure=number(row.get('sell_pressure'));bar=stamp(row.get('bar_at'))
        if pressure is None or not 0<=pressure<=100 or not fresh(row.get('observed_at'),now,CONTEXT_TTL) or bar is None:continue
        if datetime.fromtimestamp(bar,ZoneInfo('America/New_York')).date().isoformat()!=intraday or bar>now:continue
        if not cal.records[intraday]['open']<=bar<cal.records[intraday]['close']:continue
        sell.append({'symbol':row.get('symbol'),'sell_pressure':pressure})
    if not sell:result['status']='dated_sell_context_missing';return {},{},result
    trade_ready=raw.get('trade_ready',[])
    if not isinstance(trade_ready,list):result['status']='scanner_context_invalid';return {},{},result
    result.update(usable=True,status='validated_daily_context',index_symbols=sorted(symbols),sell_records=len(sell),
      note='Daily reference context, not a streaming quote or independent certification of futures-session calendars.')
    return {'risk_score':risk,'index_moves':moves}, {'trade_ready':trade_ready},dict(result,sell_candidates=sell)

def clamp(n, low=0, high=100):
    return max(low, min(high, n))

def classify(overnight, scanner, sell):
    risk_score = float(overnight.get("risk_score", 50))
    news_impact = float(overnight.get("news_impact", 0) or 0)
    news_items = overnight.get("news", []) or []
    index_moves = overnight.get("index_moves", [])
    sell_candidates = sell.get("sell_candidates", [])
    trade_ready = scanner.get("trade_ready", [])

    avg_index = sum(x.get("change_1d_pct", 0) for x in index_moves) / len(index_moves) if index_moves else 0
    avg_sell = sum(x.get("sell_pressure", 0) for x in sell_candidates) / len(sell_candidates) if sell_candidates else 0

    score = 50
    reasons = []

    if risk_score >= 65:
        score += 15
        reasons.append("strong overnight risk score")
    elif risk_score <= 40:
        score -= 20
        reasons.append("weak overnight risk")

    if avg_index > 0.3:
        score += 10
        reasons.append("indices trending up")
    elif avg_index < -0.3:
        score -= 10
        reasons.append("indices trending down")

    if avg_sell > 50:
        score -= 8
        reasons.append("elevated sell pressure")

    risk_news = []
    positive_news = []

    for item in news_items:
        headline = str(item.get("headline", "")).lower()
        tags = [str(t).lower() for t in item.get("tags", [])]
        impact = float(item.get("impact_score", 0) or 0)

        if impact >= 60 and (
            "risk" in tags
            or "war" in headline
            or "tariff" in headline
            or "inflation" in headline
            or "rates" in headline
            or "fed" in headline
            or "oil" in headline
            or "china" in headline
            or "iran" in headline
        ):
            risk_news.append(item)

        if impact >= 60 and (
            "earnings" in tags
            or "ai/semis" in tags
            or "guidance" in headline
            or "beat" in headline
            or "growth" in headline
        ):
            positive_news.append(item)

    if news_impact >= 75 and risk_news:
        score -= 15
        reasons.append("high-impact risk news detected")
    elif news_impact >= 60 and risk_news:
        score -= 8
        reasons.append("moderate risk news detected")

    if news_impact >= 60 and positive_news and not risk_news:
        score += 5
        reasons.append("positive high-impact news support detected")

    if len(trade_ready) > 8:
        score += 5
        reasons.append("good opportunity flow")

    score = clamp(score)

    if score >= 68:
        regime = "Risk-On"
    elif score >= 55:
        regime = "Mild Risk-On"
    elif score >= 45:
        regime = "Neutral"
    else:
        regime = "Risk-Off"

    return score, regime, reasons

def build(project=PROJECT,news_path=NEWS,calendar_path=CALENDAR,now=None):
    now=time.time() if now is None else now;news=news_input(news_path,now)
    try:cal=calendar(calendar_path,now)
    except (OSError,ValueError,TypeError):cal=None
    try:brief,scanner,context=context_input(project,cal,now)
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        brief,scanner,context={},{},{'usable':False,'status':'market_context_invalid'}
    ready=news['usable'] and context['usable'];sell={'sell_candidates':context.pop('sell_candidates',[])}
    if ready:
        brief.update(news=news['items'],news_impact=max((r['impact_score'] for r in news['items']),default=0))
        if brief['news_impact']>=80:brief['risk_score']=max(10,brief['risk_score']-10)  # Existing overnight news-sensitive preprocessing.
        score,label,reasons=classify(brief,scanner,sell)
    else:score,label,reasons=NEUTRAL_FALLBACK,'Neutral',['Fresh validated news/market context unavailable; existing Neutral fallback, no headline inference.']
    return {'version':'validated-inputs-v1','updated_at':datetime.fromtimestamp(now,timezone.utc).isoformat(),'generated_at':now,
      'status':'current' if ready else 'data_unavailable','inputs_ready':ready,'regime':label,'regime_score':score,
      'news_impact':max((r['impact_score'] for r in news['items']),default=0) if ready else None,
      'top_news':news['items'][:5] if ready else [],'reasons':reasons,'news_input':{k:v for k,v in news.items() if k!='items'},
      'market_input':context,'legacy_standalone_brief_used':False,'affects_live_entry_gate':True,'orders_enabled':False,
      'notes':['Existing regime weights and live entry thresholds are unchanged.','Expanded RSS feeds are not live catalyst votes.',
               'Unavailable inputs use the existing Neutral score 45; that is a fallback, not a finding that news risk is absent.']}

def run(project=PROJECT,news_path=NEWS,calendar_path=CALENDAR,now=None):
    value=build(project,news_path,calendar_path,now);path=Path(project)/'static/research/market_regime_filter_latest.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,prefix='.market-regime-',delete=False) as handle:
        json.dump(value,handle,allow_nan=False,indent=2);handle.flush();os.fsync(handle.fileno());name=handle.name
    os.chmod(name,0o644);os.replace(name,path);return value

def main():
    value=run();print(json.dumps({'status':value['status'],'inputs_ready':value['inputs_ready'],'regime':value['regime'],'regime_score':value['regime_score'],'orders_enabled':False}))
if __name__=='__main__':main()
