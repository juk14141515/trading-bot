import hashlib
import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from .analysts import ROLES
from .inputs import digest, load, read_json
from .queue import Queue


def save(path,payload):
    path=Path(path);path.parent.mkdir(mode=0o750,parents=True,exist_ok=True)
    temporary=path.with_name('.'+path.name+'.'+str(os.getpid())+'.tmp')
    with temporary.open('w') as handle:
        json.dump(payload,handle,allow_nan=False);handle.flush();os.fsync(handle.fileno())
    temporary.chmod(0o644);temporary.replace(path)


def compatible_method(config,version):
    """Context-only adapters may retain known frozen methods, never numerical edits."""
    compat=config.get('context_only_compatibility',{});expected=compat.get('analysis_sha256',{})
    if set(expected)!={'analysts.py','statistics.py'}:return version
    folder=Path(__file__).parent
    if any(hashlib.sha256((folder/name).read_bytes()).hexdigest()!=sha for name,sha in expected.items()):return version
    return compat.get('method_version') or version


def attach_expansion(payload,source,role):
    expansion=source.get('expansion',{'available':False})
    payload['expanded_research']={k:v for k,v in expansion.items() if k not in ('examples','role_fields')}
    nominations=source.get('research_nominations',{})
    payload['research_nominations']={k:nominations.get(k) for k in ('updated_at','asof','status','flag_count','candidate_count','scanner_slots','rules')}
    payload['research_nominations']['flags']=nominations.get('flags',[])[:8]
    payload['expanded_research']['role_fields']=expansion.get('role_fields',{}).get(role,[])
    if expansion.get('available'):
        findings=[f for f in payload.get('findings',[]) if not str(f).startswith('Expanded research:')]
        findings.append('Expanded research: '+str(expansion.get('variant_count','unknown'))+' frozen variants across '+str(expansion.get('family_count','unknown'))+' families, including shadow; new outcomes remain separate from legacy samples.')
        payload['findings']=findings
    # Every role can inspect the same bounded, attributed symbol contexts.
    payload['expanded_research']['examples']=expansion.get('examples',[])[:2]
    payload.setdefault('metrics',{})['expanded_research']={k:expansion.get(k) for k in ('available','fresh','family_count','variant_count','coverage','news_observed_at','trading_observed_at')}


def tick(inputs,state,publish,config=None,now=None,local_model=None):
    now=now or datetime.now(timezone.utc);epoch=now.timestamp()
    config=config or read_json(Path(__file__).with_name('config.json'))
    roles=config['roles'];source=load(inputs,now);queue=Queue(Path(state)/'team.sqlite3')
    version=digest({p.name:p.read_text() for p in Path(__file__).parent.glob('*.py')})
    execution_version=digest({'code':version,'local_model':local_model})
    method_version=compatible_method(config,version)
    try:
        queue.schedule(roles,epoch,execution_version)
        def publish_status(current=None):
            records=queue.results()
            roster=[]
            for spec in roles:
                record=records.get(spec['id'],{})
                if record:
                    record=dict(record);attach_expansion(record,source,spec['id'])
                roster.append({**spec,**record,'next_due_at':(int(epoch//spec['cadence'])+1)*spec['cadence'],
                               'state':'running' if spec['id']==current else 'waiting' if not record else record.get('status')})
            payload={'version':1,'generated_at':datetime.now(timezone.utc).isoformat(),'last_tick':epoch,
                     'next_tick_seconds':300,'state':'working' if current else 'scheduled','current_role':current,
                     'engine':config['engine'],'local_advisory_model':local_model,'paid_model_calls':0,'execution_enabled':False,'automatic_promotion':False,
                     'input_revision':source['revision'],'daily_asof':source['market'].get('daily_asof'),
                     'roles':roster,**queue.dashboard()}
            save(Path(publish)/'latest.json',payload)
            return payload
        publish_status()
        started=time.monotonic()
        for _ in range(config['limits']['tasks_per_tick']):
            if time.monotonic()-started>75:break
            task=queue.claim(time.time())
            if not task:break
            role=task['role'];queue.event(time.time(),role,'started','Assignment claimed; research only')
            publish_status(role)
            previous=queue.results();old=previous.get(role,{})
            cache_key=digest({'revision':source['revision'],'code':execution_version})
            try:
                if role in ('market_analyst','setup_scout','edge_researcher','optimizer','validator') and old.get('cache_key')==cache_key:
                    payload=dict(old,checked_at=now.isoformat(),cached=True)
                else:
                    payload=ROLES[role](source,now,previous)
                    payload.update(analysis_at=now.isoformat(),checked_at=now.isoformat(),cached=False,
                                   revision=source['revision'],cache_key=cache_key)
                for hypothesis in payload.get('hypotheses',[]):
                    hypothesis.setdefault('method_version',method_version)
                    hypothesis.setdefault('data_assumptions',source['manifest'].get('assumptions',{}))
            except Exception as error:
                # Do not publish exception strings, source paths or configuration values.
                payload={'status':'failed','headline':'Worker failed; isolated retry or engineering review required',
                         'error':type(error).__name__,'revision':source['revision'],'checked_at':now.isoformat(),
                         'execution_enabled':False,'automatic_promotion':False}
            if local_model and not payload.get('cached') and payload['status']!='failed':
                try:
                    from .local_advisor import advise
                    mission=next(r['mission'] for r in roles if r['id']==role)
                    payload.setdefault('metrics',{})['local_advisory']=advise(local_model,mission,payload.get('metrics',{}))
                except Exception as error:
                    payload.setdefault('metrics',{})['local_advisory']={'status':'unavailable','error':type(error).__name__,'advisory_only':True}
            attach_expansion(payload,source,role)
            payload['code_version']=execution_version
            queue.finish(task,payload,time.time())
            queue.event(time.time(),role,'cached' if payload.get('cached') else payload['status'],payload['headline'])
            publish_status()
        queue.observe_forward(source['events'],source['manifest'].get('assumptions',{}),epoch)
        return publish_status()
    finally:queue.close()


def main():
    parser=argparse.ArgumentParser(description='Independent research team; no trading access')
    parser.add_argument('--inputs',type=Path,required=True);parser.add_argument('--state',type=Path,required=True)
    parser.add_argument('--publish',type=Path,required=True);parser.add_argument('--loop',action='store_true')
    parser.add_argument('--local-model',help='Optional existing local-only Ollama model on the PC; never used by the server units')
    args=parser.parse_args()
    while True:
        output=tick(args.inputs,args.state,args.publish,local_model=args.local_model)
        print(json.dumps({'state':output['state'],'roles':len(output['roles']),'queue':output['queue'],'execution_enabled':False}),flush=True)
        if not args.loop:break
        time.sleep(300)


if __name__=='__main__':main()
