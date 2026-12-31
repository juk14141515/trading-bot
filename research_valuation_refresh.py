"""Current valuation evidence from the existing Finnhub entitlement, research only.

Snapshots are timestamped when observed, never backdated to fiscal period ends.
Multiples are evidence for review, not intrinsic-value estimates or buy signals.
No orders, paid subscriptions, account changes or arbitrary URLs.
"""
import hashlib,json,math,os,re,time
from pathlib import Path
from urllib.parse import urlencode,urlsplit
from datetime import datetime,timedelta,timezone
from urllib.request import Request,ProxyHandler,HTTPRedirectHandler,build_opener
from urllib.error import HTTPError

STORE=Path('/srv/ponder-valuation')
WATCH=Path('/srv/ponder-market-watch')
FIELDS={'pe_ttm':'peTTM','price_to_book_quarterly':'pbQuarterly',
        'cash_flow_per_share_ttm':'cashFlowPerShareTTM','eps_ttm':'epsTTM',
        'operating_margin_ttm':'operatingMarginTTM','revenue_growth_ttm_yoy':'revenueGrowthTTMYoy',
        'eps_growth_ttm_yoy':'epsGrowthTTMYoy','long_term_debt_to_equity_quarterly':'longTermDebt/equityQuarterly'}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None


class Feed:
    def __init__(self,key):
        if not key:raise ValueError('Existing credential unavailable')
        self.key=key;self.opener=build_opener(ProxyHandler({}),NoRedirect())
    def get(self,kind,symbol):
        if kind not in ('profile2','metric','company-news') or not re.fullmatch(r'[A-Z][A-Z.]{0,9}',symbol):raise ValueError('Invalid read-only request')
        query={'symbol':symbol}
        if kind=='metric':query['metric']='all'
        if kind=='company-news':
            today=datetime.now(timezone.utc).date();query.update({'from':(today-timedelta(days=3)).isoformat(),'to':today.isoformat()})
        # Bounded provider rate, including other existing jobs. Never retry auth errors.
        time.sleep(1.1)
        endpoint=('stock/'+kind) if kind!='company-news' else kind
        request=Request('https://finnhub.io/api/v1/'+endpoint+'?'+urlencode(query),
                        headers={'X-Finnhub-Token':self.key,'User-Agent':'PonderResearch/1.1'},method='GET')
        with self.opener.open(request,timeout=8) as response:raw=response.read(2_000_001)
        if len(raw)>2_000_000:raise ValueError('Oversized response')
        return json.loads(raw)


def finite(value):
    return value if type(value) in (int,float) and math.isfinite(value) else None


def company_news(rows,now):
    accepted=[];seen=set()
    if not isinstance(rows,list):return []
    for row in rows[:100]:
        if not isinstance(row,dict):continue
        stamp=finite(row.get('datetime'));url=row.get('url','')
        try:
            parsed=urlsplit(url)
            if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password:continue
        except (ValueError,TypeError):continue
        if stamp is None or not 0<=now-stamp<=259200 or url in seen:continue
        headline=' '.join(str(row.get('headline','')).split())[:240]
        if not headline:continue
        seen.add(url);accepted.append(dict(headline=headline,url=url[:1200],source=str(row.get('source',''))[:80],published_at=stamp,
                                         verification='Attributable report; company/regulator confirmation may still be required.'))
    return sorted(accepted,key=lambda r:r['published_at'],reverse=True)[:8]


def valid_ipo(value):
    try:
        parsed=datetime.strptime(value,'%Y-%m-%d').date()
        return value if parsed.isoformat()==value and parsed.year>=1900 else None
    except (TypeError,ValueError):return None


def evidence(symbol,profile,payload,now):
    if not isinstance(profile,dict) or not isinstance(payload,dict):raise ValueError('Invalid vendor response')
    if profile.get('ticker') not in (None,symbol):raise ValueError('Company identity mismatch')
    metrics=payload.get('metric') or {}
    if not isinstance(metrics,dict):raise ValueError('Invalid metrics')
    clean={label:finite(metrics.get(key)) for label,key in FIELDS.items()}
    # Some vendors use a longer documented P/E label; preserve the actual field.
    if clean['pe_ttm'] is None:clean['pe_ttm']=finite(metrics.get('peBasicExclExtraTTM'))
    return dict(symbol=symbol,observed_at=now,status='metrics_available' if any(v is not None for v in clean.values()) else 'unavailable',
                company_name=str(profile.get('name',''))[:180],industry=str(profile.get('finnhubIndustry',''))[:100],
                currency=str(profile.get('currency',''))[:12],metrics=clean,
                ipo_date=valid_ipo(profile.get('ipo')),ipo_date_source='Finnhub profile2.ipo; vendor supplied',
                market_cap_vendor_units=finite(profile.get('marketCapitalization')),
                shares_outstanding_vendor_units=finite(profile.get('shareOutstanding')),
                unit_note='Market-cap/share-count vendor unit conversion is not verified; no company-size classification inferred.',
                valuation_label='unknown_intrinsic_value',potential_score=None,
                historical_use='Available no earlier than observed_at. Fiscal period dates do not establish publication availability.',
                source='Existing Finnhub profile2 and basic financials',execution_enabled=False)


def compare_peers(row,rows,now):
    pe=row.get('metrics',{}).get('pe_ttm')
    peers=[r['metrics']['pe_ttm'] for r in rows if r.get('symbol')!=row['symbol']
           and row.get('industry') and r.get('industry')==row['industry']
           and 0<=now-r.get('observed_at',0)<=172800 and r.get('currency')==row.get('currency')
           and r.get('metrics',{}).get('pe_ttm') is not None and r['metrics']['pe_ttm']>0]
    if pe is None or pe<=0 or len(peers)<10:
        return dict(status='insufficient_profitable_peer_coverage',peer_count=len(peers),intrinsic_value=None)
    percentile=100*sum(value<pe for value in peers)/len(peers)
    return dict(status='relative_multiple_comparison_only',peer_count=len(peers),pe_percentile=round(percentile,1),
                flag='low_relative_multiple_review' if percentile<=25 else 'high_relative_multiple_review' if percentile>=75 else 'middle_of_covered_peers',
                intrinsic_value=None,limitation='Industry labels, growth, leverage and accounting differences remain; relative cheapness is not proof of undervaluation.')


def refresh(feed,store=STORE,watch=WATCH,now=None,batch=5):
    now=time.time() if now is None else now
    if not 1<=batch<=5:raise ValueError('Maximum five companies per bounded run')
    store.mkdir(parents=True,exist_ok=True);(store/'symbols').mkdir(exist_ok=True);(store/'snapshots').mkdir(exist_ok=True)
    watch_report=json.loads((watch/'latest.json').read_text())
    if not 0<=now-watch_report['updated_at']<=172800:raise ValueError('Watch report is stale')
    priority=[]
    active=Path('/run/ponder-active-candidates.json')
    try:
        if active.is_symlink() or active.stat().st_size>100000 or not 0<=now-active.stat().st_mtime<=1800:
            raise ValueError('Stale active shortlist')
        shortlist=json.loads(active.read_text())
        if not isinstance(shortlist,list):raise ValueError('Invalid active shortlist')
        priority.extend(r['symbol'] for r in shortlist[:20] if isinstance(r,dict) and isinstance(r.get('symbol'),str))
    except (OSError,ValueError,TypeError):pass
    for cap in ('5','10','20','200'):
        for horizon in ('short','medium','long'):
            priority.extend(r['symbol'] for r in watch_report.get('price_bands',{}).get(cap,{}).get(horizon,[]))
    all_symbols=sorted(p.stem for p in (watch/'symbols').glob('*.json') if re.fullmatch(r'[A-Z][A-Z.]{0,9}',p.stem))
    try:rotation=json.loads((store/'rotation.json').read_text())
    except (OSError,ValueError):rotation={}
    cursor=int(rotation.get('cursor',0))%max(1,len(all_symbols))
    def due(symbol):
        if not re.fullmatch(r'[A-Z][A-Z.]{0,9}',symbol):return False
        path=store/'symbols'/(symbol+'.json')
        try:old=json.loads(path.read_text())
        except (OSError,ValueError):old={}
        return now-old.get('observed_at',0)>86400
    # Reserve the majority of the existing five-company budget for fair rotation.
    candidates=[s for s in dict.fromkeys(priority) if due(s)][:min(2,batch)]
    examined=0
    while examined<min(200,len(all_symbols)) and len(candidates)<batch:
        symbol=all_symbols[(cursor+examined)%len(all_symbols)];examined+=1
        if symbol not in candidates and due(symbol):candidates.append(symbol)
    rotation['cursor']=(cursor+examined)%max(1,len(all_symbols))
    rotation_path=store/'rotation.json';tmp=rotation_path.with_suffix('.tmp');tmp.write_text(json.dumps(rotation));tmp.chmod(0o644);tmp.replace(rotation_path)
    collected=[]
    for symbol in candidates[:batch]:
        try:
            row=evidence(symbol,feed.get('profile2',symbol),feed.get('metric',symbol),now)
            try:
                row['news']=company_news(feed.get('company-news',symbol),now);row['company_news_status']='collected'
            except (OSError,ValueError,TypeError):
                row['news']=[];row['company_news_status']='unavailable'
        except (OSError,ValueError,TypeError) as error:
            row=dict(symbol=symbol,observed_at=now,status='unavailable',valuation_label='unknown_intrinsic_value',
                     failure_code='AUTH_OR_ENTITLEMENT_REJECTED' if isinstance(error,HTTPError) and error.code in (401,403) else 'COLLECTION_UNAVAILABLE',execution_enabled=False)
        raw=json.dumps(row,allow_nan=False,sort_keys=True)
        digest=hashlib.sha256(raw.encode()).hexdigest()
        for target in (store/'symbols'/(symbol+'.json'),store/'snapshots'/(str(int(now))+'-'+symbol+'-'+digest[:12]+'.json')):
            temp=target.with_suffix('.tmp');temp.write_text(raw);temp.chmod(0o644);temp.replace(target)
        collected.append(row['status'])
    all_rows=[]
    for path in (store/'symbols').glob('*.json'):
        value=json.loads(path.read_text())
        all_rows.append({'status':value.get('status','unavailable')})
    report=dict(version=1,updated_at=now,companies_observed=len(all_rows),metrics_available=sum(r['status']=='metrics_available' for r in all_rows),
                latest_batch=collected,execution_enabled=False,historical_validation='Current snapshots are not point-in-time historical valuations; historical valuation backtests remain withheld.')
    path=store/'latest.json';temp=path.with_suffix('.tmp');temp.write_text(json.dumps(report));temp.chmod(0o644);temp.replace(path)
    return report


if __name__=='__main__':
    print(json.dumps(refresh(Feed(os.environ.get('FINNHUB_API_KEY')))))
