"""Broad listed-US-equity discovery with bounded, resumable historical batches.

Read-only Alpaca asset/calendar/data APIs using existing credentials. Never writes
the live scanner's candidates, imports bot.py, submits orders or changes risk.
IEX history is single-exchange coverage, not consolidated market-wide volume.
"""
import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, ProxyHandler, HTTPRedirectHandler, build_opener
from zoneinfo import ZoneInfo

NY = ZoneInfo('America/New_York')
STORE = Path('/srv/ponder-market-watch')
EXCHANGES = {'NYSE', 'NASDAQ', 'AMEX', 'ARCA', 'BATS', 'NYSEARCA'}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def write(path, value):
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value,allow_nan=False,separators=(',',':')))
    temporary.chmod(0o644);temporary.replace(path)


class SummaryIndex:
    """Compact projections of unchanged raw files, not a second scoring model.

    Device/inode/mtime/size fingerprints invalidate atomic cache replacements.
    Raw observations and price dates are never refreshed by indexing them.
    """
    def __init__(self,path):
        path=Path(path)
        if path.is_symlink():raise ValueError('Summary index symlink rejected')
        self.db=sqlite3.connect(path,timeout=3)
        self.db.execute('CREATE TABLE IF NOT EXISTS summaries(symbol TEXT PRIMARY KEY,device INTEGER,inode INTEGER,modified INTEGER,size INTEGER,payload TEXT)')
        self.db.commit()
    def __enter__(self):return self
    def __exit__(self,*args):self.db.close()
    @staticmethod
    def fingerprint(path):
        try:
            value=path.stat(follow_symlinks=False)
            return (value.st_dev,value.st_ino,value.st_mtime_ns,value.st_size) if stat.S_ISREG(value.st_mode) else None
        except OSError:return None
    def sync(self,symbol,path):
        before=self.fingerprint(path)
        if before is None:return None
        try:
            if before[-1]>2_000_000:raise ValueError('Oversized historical cache')
            with path.open('rb') as handle:raw=handle.read(2_000_001)
            if len(raw)>2_000_000:raise ValueError('Oversized historical cache')
            full=json.loads(raw)
            if not isinstance(full,dict):raise ValueError('Invalid historical report')
            value={k:v for k,v in full.items() if k not in ('graph','ohlcv')}
            if value.get('symbol')!=symbol:raise ValueError('Historical identity mismatch')
            if value.get('status')=='scored':
                if (not isinstance(value.get('scores'),dict) or not {'short','medium','long'}<=set(value['scores'])
                        or type(value.get('price')) not in (int,float) or not math.isfinite(value['price']) or value['price']<=0):raise ValueError('Invalid scored report')
                if any(value['scores'].get(h) is not None and (type(value['scores'][h]) not in (int,float) or not math.isfinite(value['scores'][h])) for h in ('short','medium','long')):raise ValueError('Invalid horizon scores')
            payload=json.dumps(value,allow_nan=False,separators=(',',':'))
        except (OSError,ValueError,TypeError):
            value={'symbol':symbol,'analysis_version':2,'status':'invalid_history','summary_source_invalid':True};payload=json.dumps(value)
        if before!=self.fingerprint(path):return None
        self.db.execute('INSERT OR REPLACE INTO summaries VALUES(?,?,?,?,?,?)',(symbol,*before,payload));return value
    def summaries(self,universe,store,asof,now,maximum_sync=500):
        rows={r[0]:r for r in self.db.execute('SELECT * FROM summaries')};reports=[];counts={};fresh=0;seen=0;pending=0;loaded=0
        for symbol in universe:
            path=store/'symbols'/(symbol+'.json');fingerprint=self.fingerprint(path)
            if fingerprint is None:continue
            seen+=1;record=rows.get(symbol);value=None
            if record and tuple(record[1:5])==fingerprint:
                try:value=json.loads(record[5])
                except (ValueError,TypeError):pass
            if value is None and loaded<maximum_sync:value=self.sync(symbol,path);loaded+=1
            if value is None:pending+=1;continue
            status=value.get('status','invalid_history')
            if value.get('analysis_version')!=2:status='previous_analysis_version'
            counts[status]=counts.get(status,0)+1
            fetched=value.get('fetched_at')
            if (value.get('analysis_version')==2 and value.get('asof')==asof and type(fetched) in (int,float)
                    and math.isfinite(fetched) and 0<=now-fetched<=172800):
                fresh+=1
                if status=='scored':reports.append(value)
        self.db.commit()
        return reports,counts,fresh,seen,{'pending':pending,'full_history_files_read':loaded,'compact_records':len(rows),'sync_limit':maximum_sync}


class Data:
    def __init__(self, key, secret):
        if not key or not secret:raise ValueError('Existing feed credentials missing')
        self.headers={'APCA-API-KEY-ID':key,'APCA-API-SECRET-KEY':secret,'User-Agent':'PonderMarketWatch/1.0'}
        self.opener=build_opener(ProxyHandler({}),NoRedirect())

    def get(self, kind, params):
        paths={'assets':'https://paper-api.alpaca.markets/v2/assets',
               'calendar':'https://paper-api.alpaca.markets/v2/calendar',
               'bars':'https://data.alpaca.markets/v2/stocks/bars'}
        if kind not in paths:raise ValueError('Only read-only discovery endpoints are allowed')
        request=Request(paths[kind]+'?'+urlencode(params),headers=self.headers,method='GET')
        with self.opener.open(request,timeout=15) as response:raw=response.read(12_000_001)
        if len(raw)>12_000_000:raise ValueError('Oversized data response')
        return json.loads(raw)


def discover(rows):
    if not isinstance(rows,list):raise ValueError('Invalid asset list')
    return sorted({r['symbol'] for r in rows if isinstance(r,dict)
                   and r.get('class')=='us_equity' and r.get('status')=='active'
                   and r.get('tradable') is True and r.get('exchange') in EXCHANGES
                   and re.fullmatch(r'[A-Z][A-Z.]{0,9}',str(r.get('symbol','')))})


def completed_session(rows, now):
    eligible=[]
    for row in rows:
        close=datetime.fromisoformat(row['date']+'T'+row['close']).replace(tzinfo=NY)
        if close.timestamp()+7200<=now:eligible.append(row['date'])
    if not eligible:raise ValueError('No completed session beyond publication buffer')
    return max(eligible)


def analyze(symbol, rows, asof, benchmark=None, session_dates=None):
    """Fixed technical heuristics with explicit components; no fitted return odds.

    Short-term ranks need 22 completed bars, medium-term 127 and long-term 252.
    Missing longer-horizon metrics remain None rather than fabricated values.
    """
    rows=sorted(rows,key=lambda row:row['t'])
    dates=[];closes=[];highs=[];lows=[];volumes=[]
    for row in rows:
        stamp=datetime.fromisoformat(row['t'].replace('Z','+00:00'))
        if stamp.tzinfo is None:raise ValueError('Missing timezone')
        date=stamp.astimezone(NY).date().isoformat()
        if date>asof:continue
        values=[row[k] for k in ('o','h','l','c','v')]
        if any(type(v) not in (float,int) or not math.isfinite(v) for v in values):raise ValueError('Invalid OHLCV')
        opening,high,low,close,volume=values
        if not 0<low<=min(opening,close)<=max(opening,close)<=high or volume<0:raise ValueError('Invalid OHLCV')
        if dates and date<=dates[-1]:raise ValueError('Duplicate session')
        dates.append(date);closes.append(close);highs.append(high);lows.append(low);volumes.append(volume)
    basic=dict(symbol=symbol,analysis_version=2,asof=dates[-1] if dates else None,bars=len(closes),
               market_cap=None,market_cap_status='not_connected',fundamental_value_score=None,
               source='Alpaca IEX split-adjusted daily bars',horizon_scores_are='Unvalidated technical ranks, not probabilities or fundamental valuations')
    basic['graph']=[{'date':date,'close':close} for date,close in zip(dates[-300:],closes[-300:])]
    if not dates or dates[-1]!=asof:return dict(basic,status='stale_history')
    if session_dates is not None:
        expected={day for day in session_dates if dates[0]<=day<=asof}
        missing=expected-set(dates)
        if missing or set(dates)-expected:
            return dict(basic,status='insufficient_session_coverage',missing_sessions=len(missing))
    if len(closes)<22:return dict(basic,status='insufficient_history')
    p=closes[-1]
    mean=lambda n:sum(closes[-n:])/n
    sma20,sma50,sma200=mean(20),mean(50) if len(closes)>=50 else None,mean(200) if len(closes)>=200 else None
    returns={str(n):round((p/closes[-n-1]-1)*100,3) if len(closes)>n else None for n in (5,21,63,126,251)}
    tr=[max(highs[i]-lows[i],abs(highs[i]-closes[i-1]),abs(lows[i]-closes[i-1])) for i in range(1,len(closes))]
    atr=sum(tr[-14:])/14
    differences=[closes[i]-closes[i-1] for i in range(len(closes)-14,len(closes))]
    gains=sum(max(0,d) for d in differences)/14;losses=sum(max(0,-d) for d in differences)/14
    rsi=100 if losses==0 and gains>0 else 50 if losses==gains==0 else 100-100/(1+gains/losses)
    peak=closes[0];max_drawdown=0
    for value in closes:
        peak=max(peak,value);max_drawdown=min(max_drawdown,(value/peak-1)*100)
    avg_volume=sum(volumes[-20:])/20
    avg_dollar_volume=sum(c*v for c,v in zip(closes[-20:],volumes[-20:]))/20
    slope20=(sma20/(sum(closes[-25:-5])/20)-1)*100 if len(closes)>=25 else None
    relative=None
    if (benchmark and benchmark.get('status')=='scored' and benchmark['asof']==asof
            and returns['63'] is not None and benchmark['returns_pct'].get('63') is not None):
        relative=returns['63']-benchmark['returns_pct']['63']
    def score(parts):return min(100,max(0,sum(points for yes,points in parts if yes)))
    short=score([(p>sma20,25),(sma50 is not None and sma20>sma50,20),(returns['5']>0,15),(returns['21']>0,15),
                 (slope20 is not None and slope20>0,15),(35<=rsi<=70,10)])
    medium=score([(p>sma50,25),(sma20>sma50,25),(returns['63']>0,20),
                  (returns['126']>0,20),(relative is not None and relative>0,10)]) if len(closes)>=127 else None
    long=score([(p>sma200,30),(returns['126']>0,20),(returns['251']>0,25),
                (max_drawdown>-35,15),(relative is not None and relative>0,10)]) if len(closes)>=252 else None
    return dict(basic,status='scored',price=p,sma20=sma20,sma50=sma50,sma200=sma200,
                returns_pct=returns,rsi14_simple=round(rsi,2),atr14_simple_pct=round(atr/p*100,3),
                slope20_5session_pct=round(slope20,3) if slope20 is not None else None,relative_strength_63d_vs_spy_pct=relative,
                max_drawdown_available_history_pct=round(max_drawdown,3),iex_avg_volume20=round(avg_volume),
                iex_avg_dollar_volume20=round(avg_dollar_volume),
                trend=('up' if p>sma50>sma200 else 'down' if p<sma50<sma200 else 'mixed') if sma200 is not None else
                      ('above_20_session_average_short_history' if p>sma20 else 'below_20_session_average_short_history'),
                scores={'short':short,'medium':medium,'long':long},
                caution=['IEX volume is not consolidated liquidity.','No earnings, valuation or balance-sheet confirmation.',
                         'Current active listings introduce survivorship bias in retrospective comparisons.'],
                ohlcv=[r for r in rows if datetime.fromisoformat(r['t'].replace('Z','+00:00')).astimezone(NY).date().isoformat()<=asof])


def refresh(api, store=STORE, now=None, batch_size=100):
    live_clock=now is None
    now=time.time() if now is None else now
    if not 1<=batch_size<=100:raise ValueError('Batch must be 1..100 symbols')
    store.mkdir(parents=True,exist_ok=True);(store/'symbols').mkdir(exist_ok=True)
    state_path=store/'state.json'
    state=json.loads(state_path.read_text()) if state_path.exists() else {'cursor':0,'universe':[],'universe_at':0}
    if now-state['universe_at']>86400 or not state['universe']:
        universe=discover(api.get('assets',{'status':'active','asset_class':'us_equity'}))
        if not universe:raise ValueError('Discovery returned no supported active assets')
        previous=state['universe']
        anchor=previous[state['cursor']%len(previous)] if previous else None
        cursor=universe.index(anchor) if anchor in universe else state['cursor']%len(universe)
        state.update(universe=universe,universe_at=now,cursor=cursor)
    today=datetime.fromtimestamp(now,timezone.utc).date()
    cal=api.get('calendar',{'start':(today-timedelta(days=500)).isoformat(),'end':today.isoformat()})
    asof=completed_session(cal,now)
    cursor=state['cursor'];universe=state['universe']
    chosen=universe[cursor:cursor+batch_size]
    active=[]
    try:
        path=Path('/run/ponder-active-candidates.json')
        if path.is_symlink() or path.stat().st_size>100000 or not 0<=now-path.stat().st_mtime<=1800:
            raise ValueError('Active shortlist unavailable')
        values=json.loads(path.read_text())
        if not isinstance(values,list):raise ValueError('Invalid active shortlist')
        active=[row['symbol'] for row in values[:20] if isinstance(row,dict) and row.get('symbol') in universe]
    except (OSError,ValueError,TypeError):pass
    symbols=sorted(set(chosen+active+['SPY']))
    params={'symbols':','.join(symbols),'timeframe':'1Day','start':(today-timedelta(days=500)).isoformat()+'T00:00:00Z',
            'end':(datetime.fromisoformat(asof)+timedelta(days=1)).replace(tzinfo=NY).isoformat(),
            'limit':10000,'adjustment':'split','feed':'iex','sort':'asc'}
    bars={s:[] for s in symbols};token=None
    for page in range(6):
        page_params=dict(params)
        if token:page_params['page_token']=token
        response=api.get('bars',page_params)
        for symbol,items in (response.get('bars') or {}).items():
            if symbol not in bars:raise ValueError('Unexpected returned symbol')
            bars[symbol].extend(items)
        token=response.get('next_page_token')
        if not token:break
    if token:raise ValueError('Batch exceeded bounded pagination; cursor unchanged')
    session_dates=[row['date'] for row in cal]
    benchmark=analyze('SPY',bars['SPY'],asof,session_dates=session_dates)
    for symbol in symbols:
        try:report=analyze(symbol,bars[symbol],asof,benchmark,session_dates=session_dates)
        except (ValueError,KeyError,TypeError):report=dict(symbol=symbol,status='invalid_history',asof=None)
        report.update(fetched_at=now,requested_asof=asof,ohlcv=bars[symbol],
                      bar_sha256=hashlib.sha256(json.dumps(bars[symbol],sort_keys=True).encode()).hexdigest())
        write(store/'symbols'/(symbol+'.json'),report)
    state['cursor']=(cursor+len(chosen))%len(universe)
    write(state_path,state)
    with SummaryIndex(store/'summary-index.sqlite3') as index:
        reports,counts,fresh,seen,index_status=index.summaries(universe,store,asof,now)
    tops={h:sorted((r for r in reports if r['scores'][h] is not None),key=lambda r:(-r['scores'][h],r['symbol']))[:30] for h in ('short','medium','long')}
    # Large graphs stay in authenticated per-symbol reports; summary stays small.
    tops={h:[{k:v for k,v in row.items() if k not in {'graph','ohlcv'}} for row in rows] for h,rows in tops.items()}
    price_bands={str(cap):{h:[{k:v for k,v in row.items() if k not in {'graph','ohlcv'}} for row in
                    sorted((r for r in reports if r['price']<cap and r['scores'][h] is not None),key=lambda r:(-r['scores'][h],r['symbol']))[:10]]
                    for h in ('short','medium','long')} for cap in (5,10,20,200)}
    output=dict(version=1,analysis_version=2,updated_at=time.time() if live_clock else now,analysis_started_at=now,asof=asof,execution_enabled=False,
                summary_index=index_status,
                coverage=dict(eligible_listed_us_symbols=len(universe),seen=seen,fresh=fresh,
                              scored_current=len(reports),unscanned=len(universe)-seen,summary_index_pending=index_status['pending'],
                              status_counts=counts,cursor=state['cursor'],batch_size=len(chosen),active_shortlist_refreshed=len(active)),
                scope='Supported active tradable US exchange-listed stocks and ETFs, not every global stock or OTC security.',
                coverage_note='Rolling batches; rankings are provisional until coverage is complete. Symbols with missing history remain visible.',
                tops=tops,price_bands=price_bands)
    write(store/'latest.json',output)
    return output


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--batch-size',type=int,default=100)
    parser.add_argument('--store',type=Path,default=STORE);args=parser.parse_args()
    key=next((os.environ.get(k) for k in ('APCA_API_KEY_ID','ALPACA_API_KEY','ALPACA_KEY') if os.environ.get(k)),None)
    secret=next((os.environ.get(k) for k in ('APCA_API_SECRET_KEY','ALPACA_SECRET_KEY','ALPACA_SECRET') if os.environ.get(k)),None)
    output=refresh(Data(key,secret),args.store,batch_size=args.batch_size)
    print(json.dumps({'asof':output['asof'],'coverage':output['coverage']}))


if __name__=='__main__':main()
