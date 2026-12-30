"""Credential-free release and newsroom feeds. Research only; never a trading vote."""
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
# Newsroom channels are polled metadata feeds, not guaranteed real-time video.
NEWS_SPECS=[
 ('bbc_world','BBC','world','https://feeds.bbci.co.uk/news/world/rss.xml'),
 ('bbc_tech','BBC','technology','https://feeds.bbci.co.uk/news/technology/rss.xml'),
 ('bbc_politics','BBC','politics','https://feeds.bbci.co.uk/news/politics/rss.xml'),
 ('bbc_business','BBC','markets','https://feeds.bbci.co.uk/news/business/rss.xml'),
 ('cnbc_top','CNBC','markets','https://www.cnbc.com/id/100003114/device/rss/rss.html'),
 ('cnbc_tech','CNBC','technology','https://www.cnbc.com/id/19854910/device/rss/rss.html'),
 ('cnbc_politics','CNBC','politics','https://www.cnbc.com/id/10000113/device/rss/rss.html'),
 ('aljazeera','Al Jazeera','world','https://www.aljazeera.com/xml/rss/all.xml'),
 ('france24','France 24','world','https://www.france24.com/en/rss'),
 ('dw_world','Deutsche Welle','world','https://rss.dw.com/rdf/rss-en-all'),
 ('guardian_world','The Guardian','world','https://www.theguardian.com/world/rss'),
 ('guardian_tech','The Guardian','technology','https://www.theguardian.com/us/technology/rss'),
 ('guardian_us_politics','The Guardian','politics','https://www.theguardian.com/us-news/us-politics/rss'),
 ('techcrunch','TechCrunch','technology','https://techcrunch.com/feed/'),
 ('ars','Ars Technica','technology','https://feeds.arstechnica.com/arstechnica/index'),
 ('the_verge','The Verge','technology','https://www.theverge.com/rss/index.xml'),
 ('defense_news','Defense News','defense','https://www.defensenews.com/feed/'),
 ('un_news','United Nations','world','https://news.un.org/feed/subscribe/en/news/all/rss.xml'),
 ('un_peace','United Nations','conflict','https://news.un.org/feed/subscribe/en/news/topic/peace-and-security/feed/rss.xml'),
 ('npr_politics','NPR','politics','https://feeds.npr.org/1014/rss.xml')]
PRIMARY_IDS={spec[0] for spec in SPECS}|{'un_news','un_peace'}
SPECS+=NEWS_SPECS
NEWS_IDS={spec[0] for spec in NEWS_SPECS}-PRIMARY_IDS
LIVE_CHANNELS=[
 {'name':'Al Jazeera English','url':'https://www.aljazeera.com/video/live','coverage':'World and conflict reporting'},
 {'name':'France 24 English','url':'https://www.france24.com/en/live','coverage':'International rolling news'},
 {'name':'DW English','url':'https://www.dw.com/en/live-tv/channel-english','coverage':'International and European news'}]
TOPICS={'world':'World','politics':'Politics','technology':'Technology','conflict':'Wars & conflict','defense':'Defense',
        'markets':'Markets','macro':'Economy','energy':'Energy','medical':'Medical','filings_and_regulation':'Regulation'}

def topics_for(headline,default):
    import re
    topics={default};text=headline.lower()
    if re.search(r'\b(war|warfare|ceasefire|missile|military|invasion|troops|airstrike|airstrikes|conflict|gaza|ukraine|nato)\b',text):topics.add('conflict')
    if re.search(r'\b(election|president|congress|senate|tariff|tariffs|sanctions|minister|parliament)\b',text):topics.add('politics')
    if re.search(r'\b(ai|chips|semiconductor|semiconductors|software|cyber|nvidia|technology|robotics)\b',text):topics.add('technology')
    return sorted(topics)

REFERENCES=[{'provider':'Department of Defense','url':'https://www.defense.gov/News/Contracts/','status':'reference_adapter_not_connected'},
 {'provider':'Alpaca IEX','role':'existing price source; single-exchange volume, not consolidated market volume','status':'existing_price_adapter'},
 {'provider':'Yahoo','role':'existing adjusted daily price fallback; adjustments can differ from Alpaca','status':'existing_price_adapter'},
 {'provider':'Finnhub','role':'existing general/company news and company metrics','status':'existing_news_company_adapter'}]

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None

def parse(raw,provider):
    if raw.startswith(b"\x1f\x8b"):
        import gzip,io
        if len(raw)>1_000_000:raise ValueError("Oversized compressed feed")
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as handle:raw=handle.read(1_000_001)
    if len(raw)>1_000_000 or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsafe feed')
    root=ET.fromstring(raw);rows=[]
    def tag(node):return node.tag.rsplit('}',1)[-1].lower()
    for item in (n for n in root.iter() if tag(n) in ('item','entry')):
        fields={};link=None
        for child in item:
            name=tag(child);value=''.join(child.itertext()).strip()
            if name=='link' and child.attrib.get('rel','alternate')=='alternate':link=child.attrib.get('href') or value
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

def collect(state_dir,publish_dir,now=None,maximum=6,opener=None):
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
        cooldown=21600 if old.get('http_status') in (401,403) else (300 if identity in NEWS_IDS else 900)
        if old.get('http_status')==429:cooldown=max(900,min(21600,old.get('retry_after_seconds',900)))
        if 0<=now-old.get('attempted_at',0)<cooldown:continue
        attempted+=1;headers={'User-Agent':'PonderResearch/1.2 public release metadata','Accept-Encoding':'gzip'}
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
                if not old.get('last_success_at'):raise ValueError('304 without validated cache')
                error.close();record=dict(old,attempted_at=now,headlines=sanitize(old.get('headlines',[]),now),bytes_read=0)
            record['status']='current_releases' if record['headlines'] else 'no_recent_releases'
            record['last_success_at']=now
        except (OSError,ValueError,TypeError,EOFError,ET.ParseError) as error:
            if isinstance(error,HTTPError):
                record['http_status']=error.code
                if error.code==429:
                    try:record['retry_after_seconds']=min(21600,max(900,int(error.headers.get('Retry-After','900'))))
                    except (ValueError,TypeError,AttributeError):record['retry_after_seconds']=900
                error.close()
            record['failure_code']='SOURCE_UNAVAILABLE'
        record['attempts_count']=old.get('attempts_count',0)+1
        record['successful_collections']=old.get('successful_collections',0)+int(record['status'] in ('current_releases','no_recent_releases'))
        state[identity]=record
    rows=[];sources=[]
    for identity,provider,topic,url in SPECS:
        record=state.get(identity,{})
        for item in sanitize(record.get('headlines',[]),now):
            rows.append(dict(item,feed_id=identity,topic=topic,evidence_kind='newsroom_reporting' if identity in NEWS_IDS else 'primary_release',
                             topics=topics_for(item['headline'],topic),collected_at=record.get('last_success_at'),
                             feed_status=record.get('status','not_yet_checked')))
        sources.append({'id':identity,'provider_group':provider,'topic':topic,'url':url,
                        **{k:record.get(k) for k in ('status','attempted_at','last_success_at','newest_published_at','http_status','failure_code','attempts_count','successful_collections')},
                        'status':record.get('status','not_yet_checked'),
                        'evidence_kind':'newsroom_reporting' if identity in NEWS_IDS else 'primary_release',
                        'nominal_poll_seconds':300 if identity in NEWS_IDS else 900,
                        'check_fresh':0<=now-record.get('attempted_at',0)<=1800,
                        'current_headlines':len(sanitize(record.get('headlines',[]),now))})
    with sqlite3.connect(state_dir/'releases.sqlite3') as db:
        db.execute('CREATE TABLE IF NOT EXISTS releases(id TEXT PRIMARY KEY,published REAL,first_seen REAL,provider TEXT,payload TEXT)')
        for row in rows:
            identity=hashlib.sha256(json.dumps([row['url'],row['datetime'],row['headline']],sort_keys=True).encode()).hexdigest()
            db.execute('INSERT OR IGNORE INTO releases VALUES(?,?,?,?,?)',(identity,row['datetime'],now,row['source'],json.dumps(row)))
    dedup={}
    for row in sorted(rows,key=lambda r:r['datetime'],reverse=True):
        key=row['url']
        if key not in dedup:dedup[key]=dict(row,feed_ids=[row['feed_id']])
        else:
            dedup[key]['topics']=sorted(set(dedup[key]['topics']+row['topics']))
            if row['feed_id'] not in dedup[key]['feed_ids']:dedup[key]['feed_ids'].append(row['feed_id'])
    all_news=list(dedup.values())
    selected={row['url'] for row in all_news[:80]}
    for topic in TOPICS:
        selected.update(row['url'] for row in [r for r in all_news if topic in r['topics']][:20])
    news=[row for row in all_news if row['url'] in selected][:300]
    report={'version':2,'updated_at':now,'configured_feeds':len(SPECS),'configured_publisher_groups':len({s[1] for s in SPECS}),
            'attempted_this_run':attempted,'daily_payload_bytes':budget['bytes'],'daily_payload_budget':32_000_000,'sources':sources,'news':news,'live_channels':LIVE_CHANNELS,'topics':TOPICS,
            'configured_newsroom_feeds':len(NEWS_IDS),'configured_primary_feeds':len(PRIMARY_IDS),
            'topic_counts':{topic:sum(topic in row['topics'] for row in news) for topic in TOPICS},
            'budget_exhausted':budget['bytes']+1_000_001>32_000_000,
            'polling_note':'Polled headlines, not guaranteed real time. News targets five minutes; primary releases fifteen. Rotation, access failures and the 32 MB/day payload cap can delay updates.','references':REFERENCES,
            'validated_feeds':sum(s['status'] in ('current_releases','no_recent_releases') and s['check_fresh'] for s in sources),
            'independence_note':'Several feeds share one publisher. Repeated feeds and syndicated stories are not independent confirmation; topic tags are heuristic, not verified events or trading signals.',
            'execution_enabled':False,'affects_live_scores':False}
    def save(path,value):
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,allow_nan=False));temp.chmod(0o644);temp.replace(path)
    state['_budget']=budget
    save(state_path,state);save(publish_dir/'latest.json',report);return report

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--state',default='/var/lib/ponder-evidence-sources');parser.add_argument('--publish',default='/srv/ponder-evidence-sources');parser.add_argument('--maximum',type=int,default=6)
    args=parser.parse_args();result=collect(args.state,args.publish,maximum=min(20,max(1,args.maximum)))
    print(json.dumps({'configured':result['configured_feeds'],'validated':result['validated_feeds'],'execution_enabled':False}))
