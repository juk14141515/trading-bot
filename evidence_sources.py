"""Credential-free primary-release adapters. Research only; never a trading vote."""
import json,time,hashlib,sqlite3,xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from urllib.error import HTTPError
from urllib.parse import urlsplit
from research_news_refresh import sanitize

# A feed is not an independent publisher. Channels from one agency share a group.
SPECS=[
 ('fed_press','Federal Reserve','macro','https://www.federalreserve.gov/feeds/press_all.xml'),
 ('fed_speeches','Federal Reserve','macro','https://www.federalreserve.gov/feeds/speeches.xml'),
 ('ecb_press','ECB','macro','https://www.ecb.europa.eu/rss/press.html'),
 ('ecb_blog','ECB','macro','https://www.ecb.europa.eu/rss/blog.html'),
 ('boe_news','Bank of England','macro','https://www.bankofengland.co.uk/rss/news'),
 ('boj_news','Bank of Japan','macro','https://www.boj.or.jp/en/rss/whatsnew.xml'),
 ('bls_jobs','BLS','macro','https://www.bls.gov/feed/empsit.rss'),
 ('bls_jolts','BLS','macro','https://www.bls.gov/feed/jolts.rss'),
 ('bls_cpi','BLS','macro','https://www.bls.gov/feed/cpi.rss'),
 ('bls_ppi','BLS','macro','https://www.bls.gov/feed/ppi.rss'),
 ('bea','BEA','macro','https://apps.bea.gov/rss/rss.xml'),
 ('eia_today','EIA','energy','https://www.eia.gov/rss/todayinenergy.xml'),
 ('eia_press','EIA','energy','https://www.eia.gov/rss/press_rss.xml'),
 ('sec_press','SEC','filings_and_regulation','https://www.sec.gov/news/pressreleases.rss'),
 ('fda_press','FDA','medical','https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml'),
 ('fda_recalls','FDA','medical','https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/recalls/rss.xml'),
 ('fda_drugs','FDA','medical','https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/drugs/rss.xml'),
 ('fda_biologics','FDA','medical','https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/biologics/rss.xml'),
 ('dol','DOL','macro','https://www.dol.gov/rss/releases.xml'),
 ('nasa','NASA','technology','https://www.nasa.gov/news-release/feed/')]
REFERENCES=[{'provider':'Department of Defense','url':'https://www.defense.gov/News/Contracts/','status':'reference_adapter_not_connected'},
 {'provider':'Alpaca IEX','role':'existing price source; single-exchange volume, not consolidated market volume','status':'existing_price_adapter'},
 {'provider':'Yahoo','role':'existing adjusted daily price fallback; adjustments can differ from Alpaca','status':'existing_price_adapter'},
 {'provider':'Finnhub','role':'existing general/company news and company metrics','status':'existing_news_company_adapter'}]

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None

def parse(raw,provider):
    if len(raw)>1_000_000 or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsafe feed')
    root=ET.fromstring(raw);rows=[]
    def tag(node):return node.tag.rsplit('}',1)[-1].lower()
    for item in (n for n in root.iter() if tag(n) in ('item','entry')):
        fields={};link=None
        for child in item:
            name=tag(child);value=''.join(child.itertext()).strip()
            if name=='link':link=child.attrib.get('href') or value
            fields.setdefault(name,value)
        date=fields.get('pubdate') or fields.get('published') or fields.get('updated') or fields.get('date')
        try:
            try:parsed=parsedate_to_datetime(date)
            except (ValueError,TypeError):parsed=datetime.fromisoformat(date.replace('Z','+00:00'))
            if parsed.tzinfo is None:continue
            when=parsed.timestamp()
        except (ValueError,TypeError,AttributeError,OverflowError):continue
        rows.append({'headline':fields.get('title',''),'url':link,'datetime':when,'source':provider})
        if len(rows)>=200:break
    if tag(root) not in ('rss','feed','rdf'):raise ValueError('Not a feed')
    return rows

def collect(state_dir,publish_dir,now=None,maximum=4,opener=None):
    now=time.time() if now is None else now;state_dir=Path(state_dir);publish_dir=Path(publish_dir)
    state_dir.mkdir(parents=True,exist_ok=True);publish_dir.mkdir(parents=True,exist_ok=True)
    state_path=state_dir/'sources.json'
    try:state=json.loads(state_path.read_text())
    except (OSError,ValueError):state={}
    opener=opener or build_opener(ProxyHandler({}),NoRedirect())
    budget=state.get('_budget',{})
    if budget.get('day')!=int(now//86400):budget={'day':int(now//86400),'bytes':0}
    attempted=0
    for identity,provider,topic,url in sorted(SPECS,key=lambda s:state.get(s[0],{}).get('attempted_at',0)):
        if attempted>=maximum or budget['bytes']+1_000_001>32_000_000:break
        old=state.get(identity,{})
        cooldown=21600 if old.get('http_status')==403 else 900
        if 0<=now-old.get('attempted_at',0)<cooldown:continue
        attempted+=1;headers={'User-Agent':'PonderResearch/1.2 public release metadata'}
        if old.get('etag'):headers['If-None-Match']=old['etag']
        if old.get('last_modified'):headers['If-Modified-Since']=old['last_modified']
        record={'attempted_at':now,'provider':provider,'topic':topic,'url':url,'status':'unavailable','headlines':[]}
        try:
            assert url in {s[3] for s in SPECS} and urlsplit(url).scheme=='https'
            try:
                with opener.open(Request(url,headers=headers,method='GET'),timeout=6) as response:
                    raw=response.read(1_000_001);budget['bytes']+=len(raw);record.update(etag=response.headers.get('ETag'),last_modified=response.headers.get('Last-Modified'))
                rows=parse(raw,provider);record['newest_published_at']=max((r['datetime'] for r in rows),default=None)
                record['response_sha256']=hashlib.sha256(raw).hexdigest();record['headlines']=sanitize(rows,now)
                record['bytes_read']=len(raw)
            except HTTPError as error:
                if error.code!=304:raise
                error.close();record=dict(old,attempted_at=now,headlines=sanitize(old.get('headlines',[]),now),bytes_read=0)
            record['status']='current_releases' if record['headlines'] else 'no_recent_releases'
            record['last_success_at']=now
        except (OSError,ValueError,TypeError,ET.ParseError) as error:
            if isinstance(error,HTTPError):record['http_status']=error.code;error.close()
            record['failure_code']='SOURCE_UNAVAILABLE'
        record['attempts_count']=old.get('attempts_count',0)+1
        record['successful_collections']=old.get('successful_collections',0)+int(record['status'] in ('current_releases','no_recent_releases'))
        state[identity]=record
    rows=[];sources=[]
    for identity,provider,topic,url in SPECS:
        record=state.get(identity,{})
        rows.extend(record.get('headlines',[]))
        sources.append({'id':identity,'provider_group':provider,'topic':topic,'url':url,
                        **{k:record.get(k) for k in ('status','attempted_at','last_success_at','newest_published_at','http_status','failure_code','attempts_count','successful_collections')},
                        'status':record.get('status','not_yet_checked')})
    with sqlite3.connect(state_dir/'releases.sqlite3') as db:
        db.execute('CREATE TABLE IF NOT EXISTS releases(id TEXT PRIMARY KEY,published REAL,first_seen REAL,provider TEXT,payload TEXT)')
        for row in sanitize(rows,now):
            identity=hashlib.sha256(json.dumps([row['url'],row['datetime'],row['headline']],sort_keys=True).encode()).hexdigest()
            db.execute('INSERT OR IGNORE INTO releases VALUES(?,?,?,?,?)',(identity,row['datetime'],now,row['source'],json.dumps(row)))
    report={'version':1,'updated_at':now,'configured_feeds':len(SPECS),'configured_publisher_groups':len({s[1] for s in SPECS}),
            'attempted_this_run':attempted,'daily_payload_bytes':budget['bytes'],'daily_payload_budget':32_000_000,'sources':sources,'news':sanitize(rows,now),'references':REFERENCES,
            'validated_feeds':sum(s['status'] in ('current_releases','no_recent_releases') for s in sources),
            'independence_note':'Several feeds share one publisher. This is not 20 independent price providers or 20 corroborating votes.',
            'execution_enabled':False,'affects_live_scores':False}
    def save(path,value):
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,allow_nan=False));temp.chmod(0o644);temp.replace(path)
    state['_budget']=budget
    save(state_path,state);save(publish_dir/'latest.json',report);return report

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--state',default='/var/lib/ponder-evidence-sources');parser.add_argument('--publish',default='/srv/ponder-evidence-sources');parser.add_argument('--maximum',type=int,default=4)
    args=parser.parse_args();result=collect(args.state,args.publish,maximum=min(20,max(1,args.maximum)))
    print(json.dumps({'configured':result['configured_feeds'],'validated':result['validated_feeds'],'execution_enabled':False}))
