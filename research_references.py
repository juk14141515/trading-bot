"""Bounded public exchange reference data and existing Finnhub earnings entitlement."""
import csv,gzip,io,json,os,re,time
from pathlib import Path
from datetime import datetime,timedelta,timezone
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from urllib.error import HTTPError
SYMBOL=re.compile(r'^[A-Z][A-Z.]{0,9}$')
DIRECTORIES={'nasdaq':'https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt',
             'other':'https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt'}
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None

def directory(raw,source,observed):
    if len(raw)>3_000_000:raise ValueError('Oversized directory')
    rows=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')),delimiter='|');out={};footer=None
    for i,row in enumerate(rows):
        if i>25000:raise ValueError('Directory row bound')
        symbol=(row.get('Symbol') or row.get('ACT Symbol') or '')
        if symbol.startswith('File Creation Time:'):footer=symbol;continue
        if not SYMBOL.fullmatch(symbol) or row.get('Test Issue')!='N' or row.get('ETF') not in ('Y','N'):continue
        name=str(row.get('Security Name',''))[:200]
        out[symbol]={'symbol':symbol,'security_name':name,'etf':row['ETF']=='Y','observed_at':observed,
          'source':source,'security_caution':'warrant_unit_or_preferred_name' if re.search(r'\bwarrants?\b|\bunits\b|\bpreferred\b',name,re.I) else None}
    if not out or footer is None:raise ValueError('Directory schema/footer unavailable')
    return out,footer

def earnings(value,now):
    rows=value.get('earningsCalendar') if isinstance(value,dict) else None
    if not isinstance(rows,list) or len(rows)>5000:raise ValueError('Invalid earnings schema')
    accepted=[]
    for row in rows:
        symbol=row.get('symbol','');day=row.get('date','')
        try:datetime.strptime(day,'%Y-%m-%d')
        except (ValueError,TypeError):continue
        if not SYMBOL.fullmatch(symbol):continue
        def number(x):return x if type(x) in (int,float) and __import__('math').isfinite(x) else None
        eps,revenue=number(row.get('epsActual')),number(row.get('revenueActual'))
        accepted.append({'symbol':symbol,'date':day,'hour':row.get('hour') if row.get('hour') in ('bmo','amc','dmh') else 'unknown',
          'eps_actual':eps,'revenue_actual':revenue,'reported_actuals_available':any(v is not None and v!=0 for v in (eps,revenue)),
          'observed_at':now,'verification':'vendor_reported_not_issuer_confirmed','source':'Existing Finnhub earnings calendar'})
    return accepted

def read(path):
    try:
        if path.is_symlink() or path.stat().st_size>8_000_000:return {}
        return json.loads(path.read_text())
    except (OSError,ValueError):return {}
def save(path,value):
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,allow_nan=False));temp.chmod(0o644);temp.replace(path)

def collect(store=Path('/srv/ponder-research-references'),now=None,opener=None,key=None):
    now=time.time() if now is None else now;store=Path(store);store.mkdir(parents=True,exist_ok=True)
    opener=opener or build_opener(ProxyHandler({}),NoRedirect());status=read(store/'state.json');states=status.get('sources',{})
    instruments=read(store/'instruments.json').get('instruments',{});events=read(store/'earnings.json').get('events',[])
    def get(url,private=False):
        headers={'User-Agent':'PonderResearch/1.3 reference metadata','Accept-Encoding':'gzip'}
        if private:
            if not key:raise ValueError('Existing credential missing')
            headers['X-Finnhub-Token']=key
        with opener.open(Request(url,headers=headers,method='GET'),timeout=8) as response:raw=response.read(3_000_001)
        if len(raw)>3_000_000:raise ValueError('Oversized reference response')
        if raw.startswith(b'\x1f\x8b'):
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as handle:raw=handle.read(3_000_001)
        if len(raw)>3_000_000:raise ValueError('Decompressed response bound')
        return raw
    for identity,url in DIRECTORIES.items():
        old=states.get(identity,{})
        if 0<=now-old.get('attempted_at',0)<86400:continue
        record={'attempted_at':now,'status':'unavailable'}
        try:
            values,footer=directory(get(url),url,now)
            instruments={s:r for s,r in instruments.items() if r.get('source')!=url};instruments.update(values)
            record.update(status='available',last_success_at=now,rows=len(values),source_creation_raw=footer)
        except (OSError,ValueError,EOFError) as e:
            if isinstance(e,HTTPError):record['http_status']=e.code;e.close()
        states[identity]=record
    old=states.get('earnings',{})
    if not 0<=now-old.get('attempted_at',0)<21600:
        record={'attempted_at':now,'status':'unavailable'}
        today=datetime.fromtimestamp(now,timezone.utc).date();url='https://finnhub.io/api/v1/calendar/earnings?from='+str(today-timedelta(days=7))+'&to='+str(today+timedelta(days=7))
        try:events=earnings(json.loads(get(url,True)),now);record.update(status='available',last_success_at=now,rows=len(events))
        except (OSError,ValueError,TypeError,EOFError) as e:
            if isinstance(e,HTTPError):record['http_status']=e.code;e.close()
        states['earnings']=record
    save(store/'instruments.json',{'updated_at':now,'instruments':instruments,'historical_use':'Classification available no earlier than each observed_at.'})
    save(store/'earnings.json',{'updated_at':now,'events':events,'verification':'Vendor dates/actuals, not independently confirmed issuer release timestamps.'})
    report={'version':1,'updated_at':now,'sources':states,'instruments':len(instruments),'etfs':sum(r['etf'] for r in instruments.values()),
      'earnings_events':len(events),'reported_actuals':sum(r['reported_actuals_available'] for r in events),'execution_enabled':False}
    save(store/'latest.json',report);save(store/'state.json',{'sources':states});return report
if __name__=='__main__':print(json.dumps(collect(key=os.environ.get('FINNHUB_API_KEY'))))
