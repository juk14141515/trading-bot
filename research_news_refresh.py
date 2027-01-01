"""Publish existing Finnhub metadata for research and the validated legacy regime; no orders or settings."""
import json
import os
from pathlib import Path
import time
import re
import hashlib
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, HTTPRedirectHandler, ProxyHandler, build_opener
from news_terms import derive as legacy_terms


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):return None


PUBLIC_FEEDS = {
    'Federal Reserve': 'https://www.federalreserve.gov/feeds/press_all.xml',
    'European Central Bank': 'https://www.ecb.europa.eu/rss/press.html',
}


def parse_rss(raw, source):
    # Bounded input; never resolve external entities or follow article links.
    if len(raw)>2_000_000 or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('Unsafe or oversized XML')
    root=ET.fromstring(raw);rows=[]
    for item in root.findall('.//item')[:200]:
        stamp=item.findtext('pubDate')
        try:
            date=parsedate_to_datetime(stamp)
            if date.tzinfo is None:continue
            published=date.timestamp()
        except (ValueError,TypeError,AttributeError):continue
        rows.append(dict(headline=item.findtext('title') or '',url=item.findtext('link') or '',
                         datetime=published,source=source))
    return rows


def importance(row, now):
    """Transparent attention score, NOT bullishness, verified truth or return odds."""
    text=row['headline'].lower()
    terms=('earnings','guidance','merger','acquisition','rates','inflation','tariff',
           'sanction','export','contract','regulatory','recall','bankruptcy')
    score=min(100,20+15*sum(bool(re.search(r'\b'+word+r'\b',text)) for word in terms)
              +(20 if now-row['datetime']<=3600 else 0))
    unverified=any(word in text for word in ('rumor','rumour','unconfirmed','alleged','speculation'))
    return dict(row,importance_score=score,importance_note='Attention priority only; no directional trade recommendation.',
                reporting_state='unverified_language' if unverified else 'attributed_report_not_independently_verified',
                story_key=hashlib.sha256(re.sub(r'\W+',' ',text).strip().encode()).hexdigest()[:20])


def refresh_multiple(path, key, opener=None, now=None):
    live_clock=now is None
    now=time.time() if now is None else now
    opener=opener or build_opener(ProxyHandler({}),NoRedirect())
    sources=[('finnhub_'+category,'https://finnhub.io/api/v1/news?'+urlencode({'category':category}), 'json')
             for category in ('general','forex','merger')]
    sources.extend((source,url,'rss') for source,url in PUBLIC_FEEDS.items())
    def collect(item):
        source,url,kind=item
        result={'source':source,'fetched_at':now,'status':'unavailable','accepted':0}
        try:
            if kind=='json' and not key:raise ValueError('Missing existing feed credential')
            headers={'User-Agent':'PonderResearch/1.1'}
            if kind=='json':headers['X-Finnhub-Token']=key
            with opener.open(Request(url,headers=headers),timeout=8) as response:raw=response.read(2_000_001)
            if len(raw)>2_000_000:raise ValueError('Oversized response')
            observed=time.time() if live_clock else now
            original=json.loads(raw) if kind=='json' else parse_rss(raw,source)
            rows=sanitize(original,observed)
            signals={}
            if source=='finnhub_general':
                for item in original[:200]:
                    if not isinstance(item,dict) or not isinstance(item.get('headline'),str):continue
                    identity=(item.get('url'),item.get('datetime'),' '.join(item['headline'].split())[:240])
                    signals.setdefault(identity,legacy_terms(item['headline'],item.get('summary',''),item.get('related','')))
            rows=[dict(row,**({'legacy_signal':signals[(row['url'],row['datetime'],row['headline'])]} if source=='finnhub_general' and (row['url'],row['datetime'],row['headline']) in signals else {})) for row in rows]
            result.update(fetched_at=observed,status='current' if rows else 'no_current_headlines' if original==[] else 'no_valid_headlines',accepted=len(rows))
            return result,[dict(row,feed_ids=[source],provider_observed_at=observed) for row in rows]
        except (OSError,ValueError,TypeError,ET.ParseError) as error:
            result['failure_code']='FEED_AUTH_REJECTED' if isinstance(error,HTTPError) and error.code in (401,403) else 'FEED_COLLECTION_UNAVAILABLE'
            return result,[]
    with ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(collect,sources))
    # Reapply age checks and URL dedup across feeds. Syndication is not independent corroboration.
    by_url={}
    for _,batch in results:
        for row in batch:
            old=by_url.get(row['url'])
            if old is None or row['datetime']>old['datetime']:by_url[row['url']]=dict(row)
            elif row['datetime']==old['datetime'] and row['headline']==old['headline']:
                old['feed_ids']=sorted(set(old['feed_ids']+row['feed_ids']))
    published=time.time() if live_clock else now
    rows=sorted(by_url.values(),key=lambda row:row['datetime'],reverse=True)[:30]
    report=dict(updated_at=published,news_schema=2,status='current' if rows else 'no_current_headlines',
                provider='existing_finnhub_and_free_official_rss',news=[importance(row,published) for row in rows],
                news_by_feed={status['source']:[importance(row,published) for row in batch] for status,batch in results},
                sources=[status for status,_ in results],coverage_note='General, FX and merger reporting plus US/EU central-bank releases; not complete worldwide breaking-news coverage.',
                execution_enabled=False)
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(report,allow_nan=False));temporary.replace(path)
    return report


def sanitize(rows, now):
    accepted=[];seen=set()
    if not isinstance(rows,list):raise ValueError('Invalid news envelope')
    for row in rows[:200]:
        if not isinstance(row,dict):continue
        stamp=row.get('datetime');link=row.get('url','')
        try:
            host=urlsplit(link)
            valid=host.scheme=='https' and bool(host.hostname) and host.username is None and host.password is None
        except (ValueError,TypeError):valid=False
        if type(stamp) not in (int,float) or not 0<=now-stamp<=172800 or not valid:continue
        headline=row.get('headline')
        if not isinstance(headline,str) or not headline.strip() or link in seen:continue
        seen.add(link)
        accepted.append({'headline':' '.join(headline.split())[:240],'source':str(row.get('source',''))[:80],
                         'url':link[:1200],'datetime':stamp})
    return sorted(accepted,key=lambda row:row['datetime'],reverse=True)[:30]


def refresh(path, key, opener=None, now=None):
    now=time.time() if now is None else now
    report={'updated_at':now,'status':'unavailable','news':[],'provider':'existing_finnhub_feed'}
    opener=opener or build_opener(ProxyHandler({}),NoRedirect())
    try:
        if not key:raise ValueError('Feed not configured')
        request=Request('https://finnhub.io/api/v1/news?'+urlencode({'category':'general','token':key}),headers={'User-Agent':'PonderResearch/1.0'})
        with opener.open(request,timeout=12) as response:raw=response.read(2_000_001)
        if len(raw)>2_000_000:raise ValueError('Oversized feed')
        report['news']=sanitize(json.loads(raw),now)
        report['status']='current' if report['news'] else 'no_current_headlines'
    except (OSError,ValueError,TypeError) as error:
        report['failure_code']='FEED_AUTH_REJECTED' if isinstance(error,HTTPError) and error.code in (401,403) else 'FEED_COLLECTION_UNAVAILABLE'
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(report,allow_nan=False));temporary.replace(path)
    return report


if __name__=='__main__':
    report=refresh_multiple(Path('/srv/ponder-research-news/latest.json'),os.environ.get('FINNHUB_API_KEY'))
    print(json.dumps({'status':report['status'],'accepted_headlines':len(report['news'])}))
