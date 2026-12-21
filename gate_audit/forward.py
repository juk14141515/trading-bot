"""Observe future scanner publications under frozen rules. Never submits orders."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time

from .analysis import load_limits,number,sizing_example

SOURCE_NAMES=('config.py','engine.py','evidence.py','signals.py','sizing.py','promotion.py','dataset.py','fills.py',
              'maturity.py','maturity_calendar.py')


def read(path,limit=1_000_000):
    if path.is_symlink():raise ValueError('Symlinked input')
    with path.open('rb') as handle:raw=handle.read(limit+1)
    if len(raw)>limit:raise ValueError('Oversized input')
    return raw


def save(path,value):
    temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(value,allow_nan=False));temporary.chmod(0o644);temporary.replace(path)


def capture(inputs,state,publish,now=None):
    inputs,state,publish=map(Path,(inputs,state,publish));now=time.time() if now is None else now
    state.mkdir(parents=True,exist_ok=True);publish.mkdir(parents=True,exist_ok=True)
    code={name:read(inputs/name,200_000) for name in SOURCE_NAMES}
    code_hashes={name:hashlib.sha256(raw).hexdigest() for name,raw in code.items()}
    method=hashlib.sha256(Path(__file__).read_bytes()+Path(__file__).with_name('analysis.py').read_bytes()).hexdigest()
    registration=state/'registration.json'
    if registration.exists():spec=json.loads(registration.read_text())
    else:
        spec={'registered_at':now,'source_hashes':code_hashes,'observer_method_sha256':method,
              'tickets_dollars':['25','50'],'first_sample_policy':'Only publications first observed after registration, with source mtime after registration.',
              'scope':'Prospective scanner-selection and affordability evidence. Not fills, realized returns or a complete execution replay.',
              'outcome_policy':'Unknown until independent complete-session, post-signal prices and maturity can be verified. No performance conclusions from scanner prices.',
              'live_promotion':False,'execution_enabled':False}
        save(registration,spec);registration.chmod(0o600)
    matched=spec['source_hashes']==code_hashes and spec.get('observer_method_sha256')==method
    before=(inputs/'candidates.json').stat()
    raw=read(inputs/'candidates.json');after=(inputs/'candidates.json').stat()
    if (before.st_mtime_ns,before.st_size)!=(after.st_mtime_ns,after.st_size):raise ValueError('Candidate publication changed during read')
    rows=json.loads(raw)
    if not isinstance(rows,list) or len(rows)>100:raise ValueError('Invalid candidate envelope')
    source_stamp=(inputs/'candidates.json').stat().st_mtime
    fresh=-5<=now-source_stamp<=900
    health=json.loads(read(inputs/'health.json'));risk=json.loads(read(inputs/'risk.json'))
    health_fresh=type(health.get('at')) in (int,float) and 0<=now-health['at']<=120
    risk_fresh=0<=(now-(inputs/'risk.json').stat().st_mtime)<=120
    regime=json.loads(read(inputs/'regime.json'))
    score=number(regime.get('regime_score'))
    if score is None or now-(inputs/'regime.json').stat().st_mtime>21600:score=45
    limits=load_limits(code['config.py'].decode());bump=(4 if score<55 else 0)+(limits['yellow_bump'] if health.get('level')=='YELLOW' else 0)
    # No historical fill count is inferred from current zero positions. This is
    # explicitly an initial-ramp sizing arm, never an assertion of the live ramp.
    floors={'final_score':limits['min_final_score']+bump,'entry_score':limits['min_entry_score']+bump}
    observed=[]
    for row in rows:
        symbol=row.get('symbol','');price=number(row.get('price'));final=number(row.get('final_score'));entry=number(row.get('entry_score'))
        if not isinstance(symbol,str) or not symbol.isalpha() or symbol!=symbol.upper() or len(symbol)>5:continue
        if price is None or price<=0 or final is None or entry is None:continue
        eligible='Entry Zone' in str(row.get('entry_zone','')) and final>=floors['final_score'] and entry>=floors['entry_score']
        samples=[]
        if eligible and health_fresh and risk_fresh and number(health.get('equity')) and number(risk.get('last_cash')):
            samples=[sizing_example(row['price'],limits,health['equity'],risk['last_cash'],ticket=t) for t in spec['tickets_dollars']]
        observed.append({'symbol':symbol,'reference_price':str(row['price']),'final_score':final,'entry_score':entry,
                         'entry_zone':str(row.get('entry_zone',''))[:120],'score_zone_pass':eligible,
                         'initial_ramp_sizing_examples':samples,'fills_and_outcomes':'not_observed','fractional_eligibility':'unverified'})
    key=hashlib.sha256(raw+str(source_stamp).encode()).hexdigest()
    with sqlite3.connect(state/'observations.sqlite3',timeout=3) as db:
        db.execute('CREATE TABLE IF NOT EXISTS observations (id TEXT PRIMARY KEY, first_seen REAL, publication_mtime REAL, source_hashes TEXT, payload TEXT, eligible_count INTEGER, whole_affordable INTEGER, fractional_budget_fit INTEGER)')
        capacity_ok=(state/'observations.sqlite3').stat().st_size<64_000_000
        prospective=matched and fresh and capacity_ok and spec['registered_at']<=source_stamp<=now
        if prospective:
            passes=[r for r in observed if r['score_zone_pass']]
            db.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?,?)',
                (key,now,source_stamp,json.dumps(code_hashes),json.dumps(observed),len(passes),
                 sum(bool(r['initial_ramp_sizing_examples']) and r['initial_ramp_sizing_examples'][0]['whole_share_usable'] for r in passes),
                 sum(any(e['within_current_budget'] for e in r['initial_ramp_sizing_examples']) for r in passes)))
        counts=db.execute('SELECT count(*),coalesce(sum(eligible_count),0),coalesce(sum(whole_affordable),0),coalesce(sum(fractional_budget_fit),0) FROM observations').fetchone()
    value={'version':1,'at':now,'registered_at':spec['registered_at'],'source_code_matches':matched,'fresh_scanner':fresh,
           'health_input_fresh':health_fresh,'risk_input_fresh':risk_fresh,'current_publication_qualifies_as_forward':prospective,
           'storage_capacity_available':capacity_ok,
           'publications_observed':counts[0],'repeated_candidate_observations':counts[1],
           'initial_ramp_whole_affordable_observations':counts[2],'fractional_budget_fit_observations':counts[3],
           'effective_score_floors':floors,'candidates':observed,'execution_enabled':False,'live_promotion':False,
           'outcome_status':'No returns calculated; observations can repeat across publications and are not independent trades.',
           'limitations':['Gate is not bypassed or changed. These are reference-price diagnostic arms.',
                          'No asset eligibility, live quotes, order placement or bracket support verified.',
                          'Future code changes invalidate the frozen arm and require a new reviewed registration.']}
    save(publish/'forward.json',value)
    return value
