"""Bounded public SEC retrieval. No credentials, broker APIs, social login or paid data."""
import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .inputs import digest, read_json
from .worker import save

HOSTS={'www.sec.gov','data.sec.gov'}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


class PublicSEC:
    def __init__(self,user_agent,maximum=12):
        if not user_agent or '@' not in user_agent or '\n' in user_agent or '\r' in user_agent:
            raise ValueError('A configured SEC contact user-agent is required')
        self.agent=user_agent;self.maximum=maximum;self.requests=0
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())

    def get(self,url):
        parsed=urlsplit(url)
        if parsed.scheme!='https' or parsed.hostname not in HOSTS or parsed.port not in (None,443) or parsed.username or parsed.fragment:
            raise ValueError('Outside public SEC allowlist')
        if self.requests>=self.maximum:raise ValueError('Request budget exhausted')
        self.requests+=1;time.sleep(.6)
        request=urllib.request.Request(url,method='GET',headers={'User-Agent':self.agent,'Accept-Encoding':'identity'})
        with self.opener.open(request,timeout=10) as response:
            data=response.read(8_000_001)
            if len(data)>8_000_000:raise ValueError('Oversized public response')
            return data


def parse_index(data):
    rows=[]
    for line in data.decode('utf-8',errors='replace').splitlines():
        fields=line.split('|')
        if len(fields)!=5 or fields[2] not in ('13F-HR','13F-HR/A'):continue
        cik,name,form,filed,path=fields
        if cik.isdigit() and re.fullmatch(r'edgar/data/\d+/[\d-]+\.txt',path):
            rows.append({'cik':int(cik),'name':name[:160],'form':form,'filed':filed,
                         'url':'https://www.sec.gov/Archives/'+path})
    return rows


def xml_holdings(raw):
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('XML declarations are not accepted')
    root=ET.fromstring(raw);positions={}
    def text(node,name):
        return next((item.text or '' for item in node.iter() if item.tag.split('}')[-1]==name),'')
    for table in root.iter():
        if table.tag.split('}')[-1]!='infoTable':continue
        cusip=text(table,'cusip');share_type=text(table,'sshPrnamtType');option=text(table,'putCall')
        key='|'.join((cusip,text(table,'titleOfClass'),share_type,option))
        if not re.fullmatch('[A-Za-z0-9]{9}',cusip):continue
        try:
            shares=float(text(table,'sshPrnamt'));value=float(text(table,'value'))
            if not 0<=shares<=1e16 or not 0<=value<=1e19:continue
        except ValueError:continue
        row=positions.setdefault(key,{'key':key,'issuer':text(table,'nameOfIssuer')[:160],
                                      'cusip':cusip,'share_type':share_type,'option':option,'shares':0.,'reported_value':0.})
        row['shares']+=shares;row['reported_value']+=value
        if len(positions)>20000:raise ValueError('Holdings table exceeds bounds')
    return list(positions.values())


def compare(current,previous):
    before={r['key']:r for r in previous};after={r['key']:r for r in current};changes=[]
    for key in sorted(set(before)|set(after)):
        a,b=after.get(key),before.get(key)
        if a and b and a['shares']==b['shares']:continue
        label='newly_disclosed' if not b else 'not_disclosed_this_quarter' if not a else 'increased_shares' if a['shares']>b['shares'] else 'reduced_shares'
        changes.append({'issuer':(a or b)['issuer'],'cusip':(a or b)['cusip'],'change':label,
                        'prior_shares':b['shares'] if b else None,'reported_shares':a['shares'] if a else None})
    return changes[:30]


def recent_filings(payload):
    data=payload.get('filings',{}).get('recent',{});rows=[]
    for i,form in enumerate(data.get('form',[])):
        if form not in ('13F-HR','13F-HR/A'):continue
        try:
            accession=data['accessionNumber'][i]
            if not re.fullmatch(r'\d{10}-\d{2}-\d{6}',accession):continue
            rows.append({'accession':accession,'filed':data['filingDate'][i],'period':data.get('reportDate',['']*len(data['form']))[i],'form':form})
        except (IndexError,KeyError):continue
    # A restatement must not be mistaken for an independent second quarter.
    unique={}
    for row in rows:
        if row['period'] and row['period'] not in unique:unique[row['period']]=row
    return sorted(unique.values(),key=lambda r:r['period'],reverse=True)


def holdings(api,cik,filing,cache):
    key=f"{cik}-{filing['accession']}";path=cache/(key+'.json')
    if path.exists():return read_json(path).get('positions',[])
    base=f"https://www.sec.gov/Archives/edgar/data/{cik}/{filing['accession'].replace('-','')}/"
    index=json.loads(api.get(base+'index.json'))
    candidates=[row['name'] for row in index.get('directory',{}).get('item',[])
                if re.fullmatch(r'[A-Za-z0-9_.-]+\.xml',row.get('name','')) and row['name'].lower() not in ('primary_doc.xml','filingsummary.xml')]
    # Prefer the information table, not a stylesheet or cover sheet.
    candidates.sort(key=lambda name:('info' not in name.lower(),name))
    for name in candidates[:2]:
        positions=xml_holdings(api.get(base+name))
        if positions:
            save(path,{'positions':positions,'source_url':base+name});return positions
    return []


def collect(state,publish,user_agent,now=None,api=None):
    now=now or datetime.now(timezone.utc);state=Path(state);state.mkdir(parents=True,exist_ok=True)
    cache=state/'holdings';cache.mkdir(exist_ok=True)
    old=read_json(Path(publish)/'latest.json');registry=read_json(state/'registry.json')
    config=read_json(Path(__file__).with_name('config.json'))
    managers=registry.get('managers',{});errors=[];success=False
    if old.get('retry_after',0)>now.timestamp():return old
    api=api or PublicSEC(user_agent,config['limits']['max_requests'])
    for cik in config['sec_seed_ciks']:managers.setdefault(str(cik),{'cik':cik,'seed':True})
    discovery_date=registry.get('discovery_date')
    if discovery_date!=now.date().isoformat():
        day=now.date()-timedelta(days=1)
        while day.weekday()>=5:day-=timedelta(days=1)
        url=f"https://www.sec.gov/Archives/edgar/daily-index/{day.year}/QTR{(day.month-1)//3+1}/master.{day:%Y%m%d}.idx"
        try:
            for row in parse_index(api.get(url)):
                key=str(row['cik'])
                if key not in managers and len(managers)>=config['limits']['discovered_managers']:
                    replaceable=[(k,v) for k,v in managers.items() if not v.get('seed')]
                    if replaceable:
                        oldest=min(replaceable,key=lambda item:item[1].get('first_seen',0))[0]
                        del managers[oldest]
                managers.setdefault(key,{'cik':row['cik'],'name':row['name'],'seed':False,'first_seen':now.timestamp()})
            registry['discovery_date']=now.date().isoformat();success=True
        except Exception as error:errors.append('Public manager discovery: '+type(error).__name__)
    tracked=sorted(managers.values(),key=lambda r:(r.get('checked_at',0),not r.get('seed',False),r['cik']))[:50]
    for record in tracked:
        if api.requests>=api.maximum-2:break
        if now.timestamp()-record.get('checked_at',0)<21600:continue
        try:
            cik=record['cik'];url=f'https://data.sec.gov/submissions/CIK{cik:010d}.json'
            data=json.loads(api.get(url));filings=recent_filings(data)
            record.update(name=str(data.get('name','Unknown filer'))[:160],identity_source=url,
                          performance_status='unverified',recent_quarters=len(filings))
            if filings:
                latest=filings[0];positions=holdings(api,cik,latest,cache)
                prior=holdings(api,cik,filings[1],cache) if len(filings)>1 and api.requests<api.maximum-2 else []
                record.update(latest_filing=latest,holdings_count=len(positions),
                              top_disclosed_positions=sorted(positions,key=lambda r:r['reported_value'],reverse=True)[:10],
                              changes=compare(positions,prior) if positions and prior else [],
                              comparison_status='two_quarters_observed' if prior else 'prior_quarter_not_available',
                              filing_url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{latest['accession'].replace('-','')}/")
            record['checked_at']=now.timestamp();success=True
        except urllib.error.HTTPError as error:
            errors.append('SEC response HTTP '+str(error.code));error.close()
            if error.code in (403,429):break
        except Exception as error:errors.append('Filer collection: '+type(error).__name__)
    registry['managers']=managers;save(state/'registry.json',registry)
    displayed=[m for m in managers.values() if m.get('identity_source')]
    output={'generated_at':now.isoformat(),'last_success':now.isoformat() if success else old.get('last_success'),
            'status':'partial' if errors else 'completed','errors':errors,'requests_this_run':api.requests,
            'discovered':len(managers),'managers':displayed[:50],'performance_verified_count':0,
            'limitations':['Discovery covers sampled public US institutional filings, not all traders or all winners.',
                           'Disclosures are delayed and incomplete portfolio views; performance remains unverified.']}
    output['revision']=digest({'managers':displayed,'errors':errors})
    for old_file in sorted(cache.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[400:]:old_file.unlink()
    if errors:output['retry_after']=now.timestamp()+3600
    save(Path(publish)/'latest.json',output);return output


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--state',type=Path,required=True);parser.add_argument('--publish',type=Path,required=True)
    args=parser.parse_args();output=collect(args.state,args.publish,os.environ.get('SEC_USER_AGENT',''))
    print(json.dumps({k:output.get(k) for k in ('status','discovered','requests_this_run','errors')}))


if __name__=='__main__':main()
