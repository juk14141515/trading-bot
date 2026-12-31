"""GET-only IEX minute-bar sampler. Bounded coverage, never orders or execution."""
import gzip,hashlib,io,json,os,re,time
from pathlib import Path
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from urllib.parse import urlencode
NY=ZoneInfo('America/New_York');VALID=re.compile(r'^[A-Z][A-Z.]{0,9}$')
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None

def read(path,maximum=2_000_000):
    try:
        if path.is_symlink():return {}
        with path.open('rb') as f:raw=f.read(maximum+1)
        if len(raw)>maximum:return {}
        return json.loads(raw)
    except (OSError,ValueError):return {}
def save(path,value):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(value,allow_nan=False));tmp.chmod(0o644);tmp.replace(path)

class Feed:
    def __init__(self,key,secret):
        if not key or not secret:raise ValueError('Existing data credential missing')
        self.headers={'APCA-API-KEY-ID':key,'APCA-API-SECRET-KEY':secret,'User-Agent':'PonderIntradayResearch/1.0','Accept-Encoding':'gzip'}
        self.opener=build_opener(ProxyHandler({}),NoRedirect())
    def bars(self,symbols,day):
        query={'symbols':','.join(symbols),'timeframe':'1Min','start':datetime.fromisoformat(day).replace(tzinfo=NY).isoformat(),
               'end':(datetime.fromisoformat(day)+timedelta(days=1)).replace(tzinfo=NY).isoformat(),'feed':'iex','adjustment':'split','sort':'asc','limit':10000}
        with self.opener.open(Request('https://data.alpaca.markets/v2/stocks/bars?'+urlencode(query),headers=self.headers,method='GET'),timeout=10) as r:raw=r.read(2_000_001)
        size=len(raw)
        if size>2_000_000:raise ValueError('Minute response too large')
        if raw.startswith(b'\x1f\x8b'):
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:raw=f.read(6_000_001)
        if len(raw)>6_000_000:raise ValueError('Decompressed minute bound')
        value=json.loads(raw)
        if value.get('next_page_token'):raise ValueError('Minute pagination withheld; coverage incomplete')
        return value.get('bars',{}),size

def collect(feed,store=Path('/srv/ponder-research-intraday'),watch=Path('/srv/ponder-market-watch'),now=None,calendar_path=Path('/srv/ponder-team-observations/calendar.json')):
    now=time.time() if now is None else now;store=Path(store);store.mkdir(parents=True,exist_ok=True);(store/'symbols').mkdir(exist_ok=True);(store/'symbols').chmod(0o755)
    (store/'sessions').mkdir(exist_ok=True);(store/'sessions').chmod(0o755)
    state=read(store/'state.json');budget=state.get('budget',{})
    if budget.get('day')!=int(now//86400):budget={'day':int(now//86400),'bytes':0}
    universe=read(watch/'state.json').get('universe',[]);cursor=state.get('cursor',0)%max(1,len(universe));rotation=universe[cursor:cursor+4]
    movers=read(Path('/srv/ponder-market-movers/latest.json'));priority=[r['symbol'] for r in movers.get('gainers',[])[:8]]
    priority+=[r['symbol'] for r in movers.get('watch',[]) if r.get('fresh')][:8]
    symbol_list=list(dict.fromkeys([s for s in read(Path('/srv/ponder-strategy-expansion/active_intraday.json')).get('symbols',[])[:4]+rotation+priority[:4] if isinstance(s,str) and VALID.fullmatch(s)]))[:12]
    status='not_collected';size=0;attempted=now
    # Calendar comes from the existing trusted publisher; no weekday calendar is invented.
    calendar=read(calendar_path)
    sessions=[r for r in calendar.get('sessions',[]) if r.get('open',now+1)<=now]
    session=max(sessions,key=lambda r:r['open']) if sessions else None
    if not session or not 0<=now-calendar.get('fetched_at',0)<=72*3600:status='calendar_unavailable'
    elif now-session['open']>3*86400:status='awaiting_new_session'
    elif budget['bytes']+2_000_001>32_000_000:status='daily_payload_budget_paused'
    elif symbol_list:
        if now>session['close']+120:
            symbol_list=[s for s in symbol_list if read(store/'sessions'/session['date']/(s+'.json')).get('observed_at',0)<session['close']+120]
        try:
            budget['bytes']+=2_000_001  # Reserve the maximum wire read even if the response fails validation.
            bars,size=feed.bars(symbol_list,session['date']) if symbol_list else ({},0);budget['bytes']-=2_000_001-size
            session_dir=store/'sessions'/session['date'];session_dir.mkdir(parents=True,exist_ok=True);session_dir.chmod(0o755)
            for symbol in symbol_list:
                rows=bars.get(symbol,[])
                if not isinstance(rows,list) or len(rows)>1000:continue
                clean=[];previous=0
                for r in rows:
                    try:t=datetime.fromisoformat(r['t'].replace('Z','+00:00')).timestamp()
                    except (KeyError,ValueError,TypeError):continue
                    if not session['open']<=t<session['close'] or t+120>now or t<=previous:continue
                    if any(type(r.get(k)) not in (int,float) or not __import__('math').isfinite(r[k]) for k in ('o','h','l','c','v')):continue
                    if not 0<r['l']<=min(r['o'],r['c'])<=max(r['o'],r['c'])<=r['h'] or r['v']<0:continue
                    previous=t;clean.append({k:r[k] for k in ('t','o','h','l','c','v')})
                if clean:
                    value={'symbol':symbol,'observed_at':now,'session':session['date'],'bars':clean,
                      'source':'Alpaca IEX 1-minute bars','missing_minutes_not_filled':True,'partial_exchange_volume':True}
                    save(store/'symbols'/(symbol+'.json'),value);save(session_dir/(symbol+'.json'),value)
            status='collected';cursor=(cursor+len(rotation))%max(1,len(universe))
        except (OSError,ValueError,TypeError,EOFError):status='provider_unavailable'
    for folder in (store/'sessions').glob('*'):
        if folder.is_dir() and not folder.is_symlink() and folder.name<datetime.fromtimestamp(now-7*86400,NY).date().isoformat():
            for path in folder.glob('*.json'):path.unlink()
            try:folder.rmdir()
            except OSError:pass
    state.update(cursor=cursor,budget=budget);save(store/'state.json',state)
    report={'version':1,'updated_at':now,'status':status,'symbols_requested':symbol_list,'rolling_universe':len(universe),
      'daily_payload_bytes':budget['bytes'],'failure_requests_charge_maximum_reservation':True,'daily_payload_budget':32_000_000,'execution_enabled':False,
      'scope':'Bounded intraday rotation plus mover priorities; not full-market minute coverage. Missing IEX minutes remain gaps.'}
    save(store/'latest.json',report);return report
if __name__=='__main__':
    key=next((os.environ.get(k) for k in ('APCA_API_KEY_ID','ALPACA_API_KEY','ALPACA_KEY') if os.environ.get(k)),None)
    secret=next((os.environ.get(k) for k in ('APCA_API_SECRET_KEY','ALPACA_SECRET_KEY','ALPACA_SECRET') if os.environ.get(k)),None)
    print(json.dumps(collect(Feed(key,secret))))
