"""Publish bounded existing observations. No network or credential access."""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_team.inputs import read_json
from research_team.worker import save


def observe(inputs,output):
    fields={'health.json':('at','hard','level','positions','protected','rows','score','state'),
            'bot_status.json':('trading_state','status_updated_at','why_not_trading'),
            'operations.json':('checks','healthy','market','observed_at','schema_version'),
            'security.json':('version','checked_at','checks','scope','journal_error'),
            'news.json':('updated_at','news','status')}
    for name,allowed in fields.items():
        data=read_json(Path(inputs)/name,65536)
        save(Path(output)/name,{key:data[key] for key in allowed if key in data})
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
