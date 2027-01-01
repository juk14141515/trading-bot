"""Publish bounded existing observations. No network or credential access."""
import argparse
import json
import sys
import time
import sqlite3
import hashlib
import math
from decimal import Decimal
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_team.inputs import read_json
from research_team.worker import save


def fill_observations(inputs,now):
    """Read-only live ledger telemetry, stripped of broker/account identifiers."""
    path=Path(inputs)/'live_fills.sqlite3'
    report={'status':'unavailable','observed_at':now,'source':'live_engine_fill_ledger','records':[]}
    try:
        if path.is_symlink() or not path.is_file():return report
        with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=2) as db:
            rows=db.execute('SELECT order_id,symbol,side,kind,qty,price,filled_ts,cid FROM fills ORDER BY filled_ts DESC LIMIT 500').fetchall()
            plans={r[0]:{'score':r[1],'entry_score':r[2],'stop':r[3],'take':r[4]} for r in db.execute('SELECT cid,score,entry_score,stop,take FROM plans')}
        records=[]
        for order_id,symbol,side,kind,qty,price,stamp,cid in reversed(rows):
            if not isinstance(symbol,str) or not symbol.isalpha() or not 1<=len(symbol)<=6 or side not in ('buy','sell'):continue
            q=Decimal(str(qty));p=float(price)
            if not q.is_finite() or q<=0 or q>10**9 or not math.isfinite(p) or not 0<p<10**9:continue
            if stamp is not None and (not math.isfinite(float(stamp)) or not 0<float(stamp)<=now+1):continue
            records.append({'id':hashlib.sha256(str(order_id).encode()).hexdigest(),'symbol':symbol,'side':side,
                            'kind':kind if kind in ('entry','target','stop','other_exit') else 'unattributed',
                            'qty':str(q),'price':p,'filled_at':stamp,'plan':plans.get(cid)})
        report.update(status='available',records=records,recorded_fills=len(records),
                      coverage='Last 500 recorded terminal orders; open partial fills may not appear until terminal. No account credentials or original order IDs exported.')
    except (sqlite3.Error,OSError,ValueError,TypeError,ArithmeticError):pass
    return report


def merge_news(legacy,expanded,now):
    """Bounded, timestamp-preserving research context; never writes live scores."""
    def current(stamp):
        return type(stamp) in (int,float) and 0<=now-stamp<=900
    use_expanded=current(expanded.get('updated_at'))
    candidates=list(legacy.get('news',[]))[:100]
    if use_expanded:candidates+=list(expanded.get('news',[]))[:300]
    accepted={}
    from urllib.parse import urlsplit
    for item in candidates:
        if not isinstance(item,dict):continue
        stamp=item.get('datetime');url=item.get('url','')
        try:
            link=urlsplit(url)
            if not (type(stamp) in (int,float) and 0<=now-stamp<=172800 and link.scheme=='https' and link.hostname and not link.username and not link.password):continue
        except (ValueError,TypeError):continue
        if url not in accepted:
            accepted[url]={k:item[k] for k in ('headline','source','url','datetime','topics','evidence_kind') if k in item}
    rows=sorted(accepted.values(),key=lambda row:row['datetime'],reverse=True)[:60]
    return {'updated_at':max([v for v in [legacy.get('updated_at'),expanded.get('updated_at') if use_expanded else None] if type(v) in (int,float)],default=0),
            'news':rows,'status':'current' if rows else 'no_current_headlines',
            'sources':list(legacy.get('sources',[]))[:10]+list(expanded.get('sources',[]))[:40] if use_expanded else list(legacy.get('sources',[]))[:10],
            'provider':'existing_news_and_public_newsroom_feeds','expanded_feed_fresh':use_expanded,
            'coverage_note':'World, technology, politics, conflict and releases. Headline metadata only; no live scoring changes. Topic tags and syndicated reporting are not independent verification.'}

def observe(inputs,output):
    fields={'health.json':('at','hard','level','positions','protected','rows','score','state'),
            'bot_status.json':('trading_state','status_updated_at','why_not_trading'),
            'operations.json':('checks','healthy','market','observed_at','schema_version'),
            'security.json':('version','checked_at','checks','scope','journal_error'),
            'news.json':('updated_at','news','status','sources','provider','coverage_note'),
            'calendar.json':('schema','source','start','end','fetched_at','sessions'),
            'paper_notifications.json':('paused','scope','changed_at','live_alerts_unchanged')}
    fields['scanner.json']=('updated_at','symbols_attempted','discovered_symbols','candidates_published')
    for name,allowed in fields.items():
        data=read_json(Path(inputs)/name,2_000_000 if name=='calendar.json' else 500_000 if name=='news.json' else 65536)
        if name=='news.json':data=merge_news(data,read_json(Path(inputs)/'expanded_news.json',500_000),time.time())
        save(Path(output)/name,{key:data[key] for key in allowed if key in data})
    save(Path(output)/'live_fills.json',fill_observations(inputs,time.time()))
    existing=read_json(Path(inputs)/'account.json',2_000_000)
    try:
        stamp=datetime.fromisoformat(existing['collected_at'].replace('Z','+00:00'))
        fresh=stamp.tzinfo is not None and 0<=(datetime.now(timezone.utc)-stamp).total_seconds()<=120
    except (KeyError,ValueError,TypeError):fresh=False
    verified=fresh and existing.get('identity_verified') is True and existing.get('connected') is True
    balance=(existing.get('account') or {}) if verified else {}
    health=read_json(Path(inputs)/'health.json',65536)
    account={'broker_ok':bool(verified),'published_at':time.time(),
             'observed_at':stamp.timestamp() if verified else health.get('at'),
             'source':'existing_account_observer' if verified else 'engine_health_fallback',
             'equity':balance.get('equity') if verified else health.get('equity'),'cash':balance.get('cash') if verified else None,
             'positions':existing.get('positions') if verified and existing.get('positions_known') is True else None,
             'positions_known':verified and existing.get('positions_known') is True,
             'orders':existing.get('open_orders') if verified and existing.get('orders_known') is True else None,
             'health_reported_positions':health.get('positions'),'status':existing.get('status','observer_unavailable'),
             'failure_code':existing.get('failure_code') if existing.get('failure_code') in ('ACCOUNT_AUTH_REJECTED','ACCOUNT_PROVIDER_UNAVAILABLE','ACCOUNT_NETWORK_UNAVAILABLE','ACCOUNT_RESPONSE_INVALID','ACCOUNT_COLLECTION_FAILED') else None}
    save(Path(output)/'account.json',account)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--inputs',required=True);parser.add_argument('--publish',required=True)
    args=parser.parse_args();observe(args.inputs,args.publish)
