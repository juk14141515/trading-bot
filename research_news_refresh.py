"""Refresh existing Finnhub news for research; never touches bot inputs or settings."""
import json
import os
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, HTTPRedirectHandler, ProxyHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):return None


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
    report=refresh(Path('/srv/ponder-research-news/latest.json'),os.environ.get('FINNHUB_API_KEY'))
    print(json.dumps({'status':report['status'],'accepted_headlines':len(report['news'])}))
