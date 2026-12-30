"""Owner-authorized live-fill and market-feed notices. No broker credentials/APIs.

Confirmation means a positive fill in the live engine's recorded terminal-order
ledger. Delivery acceptance is not proof of phone display. Routine notices wait
through 21:00-07:00 Phoenix; existing urgent live protection alerts are separate.
"""
import fcntl,hashlib,json,os,re,time
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
from .worker import read,write
from .delivery import send_ntfy,send_discord

ZONE=ZoneInfo('America/Phoenix')
REVIEW='https://dashboard.ponderinvestai.com/command/review'


def numeric(value):
    try:
        result=Decimal(str(value))
        return result if result.is_finite() else None
    except (ValueError,ArithmeticError):return None


def fresh(value,key,now,age):
    stamp=numeric(value.get(key))
    return stamp is not None and 0<=Decimal(str(now))-stamp<=age


def enqueue(state,key,kind,message,now,condition=None):
    if key in state.get('event_ids',[]):return True
    if len(state.setdefault('outbox',[]))>=100:return False
    state.setdefault('event_ids',[]).append(key);state['event_ids']=state['event_ids'][-2000:]
    state['outbox'].append(dict(id=key,kind=kind,message=message[:1600],created_at=now,condition=condition,channels={}))
    return True


def conditions(source,now):
    issues={}
    if not fresh(source['watch'],'updated_at',now,900):issues['broad_scanner']='Broad-market collection is stale or unavailable.'
    if not fresh(source['news'],'updated_at',now,900):issues['news']='News collection is stale or unavailable.'
    elif source['news'].get('status')=='unavailable' or any(r.get('failure_code') for r in source['news'].get('sources',[]) if isinstance(r,dict)):
        issues['news']='One or more news sources are unavailable; review source coverage.'
    if not fresh(source['valuation'],'updated_at',now,1200):issues['valuation']='Company-metric collection is stale or unavailable.'
    if not fresh(source['fills'],'observed_at',now,180) or source['fills'].get('status')!='available':
        issues['fill_telemetry']='Confirmed-fill telemetry is unavailable; this does not by itself establish an engine failure.'
    cal=source['calendar']
    if not fresh(cal,'generated_at',now,14400):issues['session_calendar']='Session-calendar publication is stale; scanner-session checks are unavailable.'
    else:
        openings=[r.get('open') for r in cal.get('sessions',[]) if type(r.get('open')) in (int,float)
                  and type(r.get('close')) in (int,float) and r['open']<=now<r['close']]
        if openings and now-max(openings)>900 and not fresh(source['scanner'],'updated_at',now,1200):
            issues['live_scanner']='The live scanner has not published a fresh report during the regular session.'
    return issues


def tick(source,state,now):
    if not state.get('activated_at'):
        state['activated_at']=now
        enqueue(state,'activation','activation',
                'Scanner and decision-review alerts are enabled: confirmed LIVE fills, persistent feed failures and recovery. '
                'One combined weekday recap remains at 4:15pm Arizona; routine quiet hours are 9pm-7am. '
                'Paper notifications are paused. Trading limits and fractional status are unchanged.\n'+REVIEW,now)
    fills=source['fills'];valid=fills.get('status')=='available' and fills.get('source')=='live_engine_fill_ledger' and fresh(fills,'observed_at',now,180)
    seen=state.setdefault('fill_seen',{})
    if valid:
        records=fills.get('records',[])
        if not isinstance(records,list):records=[];valid=False
        records=records[:500]
        bootstrap=not state.get('fill_baselined')
        for record in records:
            if not isinstance(record,dict):continue
            identifier=record.get('id','');symbol=record.get('symbol','');q=numeric(record.get('qty'));price=numeric(record.get('price'))
            if not isinstance(identifier,str) or not isinstance(symbol,str) or not re.fullmatch(r'[0-9a-f]{64}',identifier) or not re.fullmatch(r'[A-Z]{1,6}',symbol) or record.get('side') not in ('buy','sell') or q is None or not 0<q<=10**9 or price is None or not 0<price<=10**9:continue
            prior=numeric(seen.get(identifier,{}).get('qty','0'))
            if prior is None:continue
            if q<prior:continue         # never turn a correction into a new sell
            stamp=numeric(record.get('filled_at'))
            if record.get('filled_at') is not None and (stamp is None or not 0<stamp<=Decimal(str(now))+1):continue
            historical=stamp is not None and stamp<Decimal(str(state['activated_at']))
            if not bootstrap and not historical and q>prior:
                key='fill:'+identifier+':'+str(q)
                plan=record.get('plan') if isinstance(record.get('plan'),dict) else {}
                reason=('Recorded plan: final score '+str(plan.get('score'))+', entry score '+str(plan.get('entry_score'))
                        +', stop '+str(plan.get('stop'))+', target '+str(plan.get('take'))+'.') if record['side']=='buy' and plan else (
                        'Recorded exit classification: '+str(record.get('kind','unattributed'))+'.')
                message=(f"Confirmed LIVE {record['side'].upper()} fill: {symbol}. Additional recorded shares {q-prior}; cumulative {q}; cumulative average price ${price}. "
                         +(f"Broker fill time {datetime.fromtimestamp(float(stamp),ZONE).isoformat()}. " if stamp is not None else 'Broker fill time unavailable; newly observed in the live ledger. ')
                         +reason+'\n'+REVIEW+'?symbol='+symbol)
                if not enqueue(state,key,'fill',message,now):continue
            seen[identifier]={'qty':str(q),'at':now}
        if valid:state['fill_baselined']=True
        if len(seen)>2000:state['fill_seen']=dict(sorted(seen.items(),key=lambda item:item[1]['at'])[-2000:])
    current=conditions(source,now)
    for key in set(state.setdefault('issues',{}))|set(current):
        item=state['issues'].setdefault(key,{'since':now,'notified':False})
        if key in current:
            if not item.get('active'):item.update(active=True,since=now)
            if now-item['since']>=180 and not item.get('notified'):
                enqueue(state,'failure:'+key+':'+str(item['since']),'failure',current[key]+' Live risk/protection controls remain separate.\n'+REVIEW,now,key)
                item['notified']=True
        elif item.get('active'):
            item['active']=False
            # Do not deliver a now-obsolete failure after recovery.
            for event in state.get('outbox',[]):
                if event.get('condition')==key and event['kind']=='failure':event['obsolete']=True
            if item.get('notified'):
                enqueue(state,'recovery:'+key+':'+str(item['since']),'recovery','Recovered market-data input: '+key.replace('_',' ')+'.\n'+REVIEW,now)
            item['notified']=False
    return state


def digest_lines(source):
    c=source['watch'].get('coverage',{});v=source['valuation'];learning=source.get('learning',{})
    lesson='Review recorded fills and pending opportunities; missing maturity data never gets a win/loss label.'
    if learning:
        actual=learning.get('actual',{});opportunities=learning.get('opportunities',[])
        lesson=f"Learning: {actual.get('completed_episodes','unknown')} completed live episodes; {sum(r.get('pending_or_unavailable',0) for r in opportunities)} pending/unavailable scanner cohorts. No automatic parameter changes."
    return [f"Market coverage: {c.get('seen','unknown')}/{c.get('eligible_listed_us_symbols','unknown')} listings observed; {c.get('scored_current','unknown')} currently scored. Partial coverage is not the entire market.",
            f"Company metrics: {v.get('metrics_available','unknown')} available of {v.get('companies_observed','unknown')} observed; news collection: {source['news'].get('status','unavailable')}.",
            lesson,REVIEW]


def run(inputs,state_dir,publish_dir,now=None,senders=None,environ=None):
    now=time.time() if now is None else now;senders=senders or {'ntfy':send_ntfy,'discord':send_discord};environ=os.environ if environ is None else environ
    state_dir.mkdir(parents=True,exist_ok=True);publish_dir.mkdir(parents=True,exist_ok=True)
    with (state_dir/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:state=read(state_dir/'state.json',2_000_000)
        except FileNotFoundError:state={}
        source={}
        for key,name in [('watch','watch.json'),('news','news.json'),('valuation','valuation.json'),('fills','fills.json'),('scanner','scanner.json'),('calendar','calendar.json'),('learning','learning.json')]:
            try:source[key]=read(inputs/name)
            except (OSError,ValueError):source[key]={}
        if not fresh(source.get('learning',{}),'generated_at',now,3600):source['learning']={}
        tick(source,state,now);write(state_dir/'state.json',state)
        quiet=datetime.fromtimestamp(now,ZONE).hour<7 or datetime.fromtimestamp(now,ZONE).hour>=21
        delivered=0
        for event in list(state.get('outbox',[])):
            if event.get('obsolete'):
                state['outbox'].remove(event);continue
            if quiet or delivered>=2:break
            for channel,key in [('ntfy','NTFY_TOPIC'),('discord','DISCORD_WEBHOOK_URL')]:
                receipt=event['channels'].get(channel,{})
                if receipt.get('status')=='server_accepted' or receipt.get('attempts',0)>=3 or now-receipt.get('at',-10000)<600:continue
                receipt={'status':'unconfirmed','attempts':receipt.get('attempts',0)+1,'at':now};event['channels'][channel]=receipt
                write(state_dir/'state.json',state)
                try:
                    result=senders[channel](environ.get(key),'Ponder live fills & market review',event['message'])
                    receipt.update(status=result.get('status','unconfirmed'),http_status=result.get('http_status'))
                except Exception:pass
                write(state_dir/'state.json',state)
            delivered+=1;state['last_event']=event
            if len(event['channels'])==2 and all(r.get('status')=='server_accepted' or r.get('attempts',0)>=3 for r in event['channels'].values()):state['outbox'].remove(event)
        latest=state.get('last_event') or {}
        public={'at':now,'summary':latest.get('message','No delivery yet'),'event_at':latest.get('created_at'),
                'channels':latest.get('channels',{}),'pending':len(state.get('outbox',[])),
                'device_receipt':'unconfirmed','digest_lines':digest_lines(source),
                'active_issues':sorted(conditions(source,now)),
                'policy':'Confirmed live terminal-order fills; persistent source failures/recovery; quiet 21:00-07:00 Phoenix; one combined recap via the research notifier',
                'execution_enabled':False}
        write(state_dir/'state.json',state);write(publish_dir/'latest.json',public)
        return public
