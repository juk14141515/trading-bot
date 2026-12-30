"""Small GET-only market-data watch. Screenshot symbols are observations, not buys."""
import json,os,time,math
from pathlib import Path
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler

WATCH=['IONQ','CRWD','DDOG','FTNT','PANW','CSCO','SNAP','SNOW','ARQQ','BB','RBRK','S','NTSK','OKTA','NET','DAL','AAL','ASHR','SPY','QQQ']
CYBER={'CRWD','FTNT','PANW','CSCO','ARQQ','BB','RBRK','S','NTSK','OKTA','NET'}
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None
class Data:
    def __init__(self,key,secret):
        if not key or not secret:raise ValueError('Existing feed unavailable')
        self.headers={'APCA-API-KEY-ID':key,'APCA-API-SECRET-KEY':secret,'User-Agent':'PonderMovers/1.0'}
        self.opener=build_opener(ProxyHandler({}),NoRedirect())
    def get(self,kind):
        paths={'movers':'/v1beta1/screener/stocks/movers?top=20',
               'snapshots':'/v2/stocks/snapshots?'+urlencode({'symbols':','.join(WATCH),'feed':'iex'})}
        if kind not in paths:raise ValueError('Market-data GET only')
        with self.opener.open(Request('https://data.alpaca.markets'+paths[kind],headers=self.headers,method='GET'),timeout=8) as r:raw=r.read(2_000_001)
        if len(raw)>2_000_000:raise ValueError('Oversized market data')
        return json.loads(raw)
def number(value):
    try:n=float(value);return n if math.isfinite(n) else None
    except (ValueError,TypeError):return None

def build(movers,snapshots,now=None):
    now=time.time() if now is None else now;rows=[]
    for symbol in WATCH:
        s=snapshots.get(symbol,{}) if isinstance(snapshots,dict) else {};bar=s.get('dailyBar') or {};prev=s.get('prevDailyBar') or {}
        latest=s.get('latestTrade') or {};price=number(latest.get('p'));price=price or number(bar.get('c'));base=number(prev.get('c'))
        at=latest.get('t') if number(latest.get('p')) else bar.get('t');fresh=False
        try:fresh=0<=now-datetime.fromisoformat(at.replace('Z','+00:00')).timestamp()<=900
        except (ValueError,TypeError,AttributeError):pass
        rows.append({'symbol':symbol,'price':price,'change_pct':round((price/base-1)*100,2) if price and base and base>0 else None,
                     'observed_at':at,'fresh':fresh,'source':'Alpaca IEX snapshot; single-exchange coverage',
                     'group':'Cybersecurity / security infrastructure' if symbol in CYBER else 'Quantum computing' if symbol=='IONQ' else 'Other screenshot / benchmark'})
    leaders={kind:[] for kind in ('gainers','losers')}
    for kind in leaders:
        for row in movers.get(kind,[])[:20] if isinstance(movers,dict) else []:
            symbol=row.get('symbol','');value=number(row.get('percent_change'));price=number(row.get('price'))
            if not isinstance(symbol,str) or not symbol.isascii() or not symbol.replace('.','').isalpha() or len(symbol)>10:continue
            if value is None or price is None:continue
            leaders[kind].append({'symbol':symbol,'change_pct':value,'price':price})
    return {'version':1,'updated_at':now,'market_updated_at':movers.get('last_updated') if isinstance(movers,dict) else None,
            'watch':rows,**leaders,'execution_enabled':False,'affects_live_candidates':False,
            'note':'Alpaca mover rankings and IEX watch snapshots can differ from Robinhood quotes, coverage and timestamps. Rankings may include warrants and very low-priced securities; eligibility is not verified here. A large past gain is not a buy signal.',
            'unverified_screenshot_symbols':['ANT — company identity and ticker not verified; not added automatically']}

def refresh(data,store=Path('/srv/ponder-market-movers')):
    errors=[];values={}
    for kind in ('movers','snapshots'):
        try:values[kind]=data.get(kind)
        except (OSError,ValueError,TypeError):errors.append(kind)
    r=build(values.get('movers',{}),values.get('snapshots',{}));r['unavailable_inputs']=errors
    store.mkdir(parents=True,exist_ok=True);temp=store/'latest.tmp';temp.write_text(json.dumps(r,allow_nan=False));temp.chmod(0o644);temp.replace(store/'latest.json');return r
if __name__=='__main__':
    key=next((os.environ.get(k) for k in ('APCA_API_KEY_ID','ALPACA_API_KEY','ALPACA_KEY') if os.environ.get(k)),None)
    secret=next((os.environ.get(k) for k in ('APCA_API_SECRET_KEY','ALPACA_SECRET_KEY','ALPACA_SECRET') if os.environ.get(k)),None)
    r=refresh(Data(key,secret));print(json.dumps({'watch_symbols':len(r['watch']),'unavailable_inputs':r['unavailable_inputs'],'execution_enabled':False}))
