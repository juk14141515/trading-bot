"""Durable evidence review. No broker client, credentials, trade APIs or live writer."""
import argparse,collections,fcntl,hashlib,json,math,os,re,sqlite3,time,zlib
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
import market_review as review

ROOT=Path('/home/ubuntu/trading-bot')
HOME=Path('/home/ubuntu/ponder-live')
CONFIG={'version':1,'mode':'research_only','automatic_live_changes':False,
        'exception_experiment':{'normal_daily_trades':3,'proposed_daily_ceiling':4,'normal_open_positions':3,
          'proposed_position_ceiling':4,'extra_entries_per_day':1,
          'qualifying_patterns':[
            {'name':'strong_pullback','zone':'Pullback Entry Zone','minimum_final_score':84,'maximum_final_score':84.5,'entry_score':90},
            {'name':'strong_healthy_trend','zone':'Healthy Entry Zone','minimum_final_score':88,'maximum_final_score':88.5,'entry_score':75}],
          'evidence_controls':['liquidity_and_spread','attributable_thesis','regime_alignment','data_freshness'],
          'live_enabled':False,'probability_calibrated':False,
          'hard_controls':['cash','gross_exposure','per_position_risk','loss_halts','broker_stop_coverage']}}


def packed(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(value):return hashlib.sha256(packed(value).encode()).hexdigest()
def semantic(value):
    if isinstance(value,dict):return {k:semantic(v) for k,v in value.items() if k not in ('generated_at','updated_at','attempted_at','last_success_at','analysis_cutoff_at','observed_at')}
    if isinstance(value,list):return [semantic(v) for v in value]
    return value
def stamp(value):
    date=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if date.tzinfo is None:raise ValueError('Aware evidence time required')
    return date.timestamp()
def safe_read(path,maximum=1_000_000):
    try:return review.read_json(Path(path),maximum)
    except (OSError,ValueError,TypeError):return {}
def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp');temp.write_text(packed(value));temp.chmod(0o644);temp.replace(path)


class Journal:
    def __init__(self,path,now):
        self.db=sqlite3.connect(path,timeout=3)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS facts(id TEXT PRIMARY KEY,kind TEXT,symbol TEXT,observed REAL,payload TEXT);
          CREATE TABLE IF NOT EXISTS outcomes(fact TEXT PRIMARY KEY,observed REAL,payload TEXT);
          CREATE TABLE IF NOT EXISTS attempts(fact TEXT PRIMARY KEY,observed REAL,status TEXT);
          CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT);
          CREATE TABLE IF NOT EXISTS runs(revision TEXT PRIMARY KEY,observed REAL,payload TEXT);
          CREATE INDEX IF NOT EXISTS facts_kind ON facts(kind,observed);
        ''')
        self.db.execute("INSERT OR IGNORE INTO metadata VALUES ('registered_at',?)",(str(now),));self.db.commit()
    def meta(self,key,default=None):
        row=self.db.execute('SELECT value FROM metadata WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else default
    def fact(self,identity,kind,symbol,observed,payload):
        with self.db:self.db.execute('INSERT OR IGNORE INTO facts VALUES(?,?,?,?,?)',(identity,kind,symbol,observed,packed(payload)))
    def close(self):self.db.close()


def import_opportunities(journal,store,now,limit=200):
    """Advance a durable cursor; freeze first symbol/session/decision cohort.

    Scanner opportunities are not proof that the live engine skipped a trade.
    The original scanner database retains every unmodified source observation.
    """
    source=Path(store)/'observations.snapshot.sqlite3'
    if not source.exists():source=Path(store)/'observations.sqlite3'
    cursor=journal.meta('scanner_cursor',[0,''])
    if not source.is_file():return {'status':'unavailable','imported':0}
    try:
        with sqlite3.connect('file:'+str(source)+'?mode=ro',uri=True) as db:
            rows=db.execute('SELECT id,observed,payload FROM observations WHERE (observed>? OR (observed=? AND id>?)) AND observed<=? ORDER BY observed,id LIMIT ?',
                            (cursor[0],cursor[0],cursor[1],now,limit)).fetchall()
            total=db.execute('SELECT count(*) FROM observations').fetchone()[0]
    except sqlite3.Error:return {'status':'snapshot_unavailable','imported':0}
    imported=0
    for identity,observed,raw in rows:
        if not 0<observed<=now:continue
        event=json.loads(raw);symbol=event.get('symbol','');decision=event.get('decision')
        if not re.fullmatch(r'[A-Z]{1,5}',symbol) or decision not in ('candidate','watch','skip'):continue
        if event.get('observed_at')!=observed:continue
        session=event.get('reference_session')
        # Excluded symbols without a price/reference session stay explicit facts,
        # never simulated outcomes or zero-return losses.
        cohort=digest(['scanner',symbol,session,decision,datetime.fromtimestamp(observed,timezone.utc).date().isoformat()])
        journal.fact(cohort,'scanner',symbol,observed,event);imported+=1
    if rows:
        with journal.db:journal.db.execute("INSERT OR REPLACE INTO metadata VALUES ('scanner_cursor',?)",(packed([rows[-1][1],rows[-1][0]]),))
    return {'status':'available','source_observations':total,'examined_this_run':len(rows),'accepted_this_run':imported,
            'scope':'Durable forward cursor; one frozen symbol/reference-session/decision/observation-day cohort. Not independent trades.'}


def import_incidents(journal,home,now):
    path=Path(home)/'data/intents.sqlite3'
    if not path.exists():return {'status':'unavailable'}
    try:
        with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True) as db:
            rows=db.execute("SELECT client_order_id,symbol,created,detail FROM intents WHERE status='REJECTED' ORDER BY created DESC LIMIT 200").fetchall()
    except sqlite3.Error:return {'status':'unavailable'}
    for identity,symbol,created,detail in rows:
        try:observed=stamp(created)
        except (ValueError,TypeError):continue
        if not 0<observed<=now:continue
        category='reserved_quantity' if 'insufficient qty available' in (detail or '') else 'broker_rejection'
        # No raw broker error, credential or original broker/client ID is retained.
        journal.fact(digest(['rejection',identity]),'incident',symbol,observed,
                     {'category':category,'at':observed,'symbol':symbol,'is_completed_sale':False})
    return {'status':'available','coverage':'Most recent 200 rejected intents; repeated rejects are not independent trading outcomes.'}


def episodes(actual,as_of=None):
    """Count completed buy-fill episodes, never partial-exit fragments as trades."""
    if actual.get('status')!='available' or actual.get('outcome_status')!='recorded_fifo_reconstruction':return None
    lots=collections.defaultdict(list);closed=[]
    for fill in actual.get('fills',[]):
        q=Decimal(fill['qty']);price=Decimal(str(fill['price']));at=fill['timestamp'];symbol=fill['symbol']
        if at is None:return None
        if as_of is not None and at>as_of:continue
        if fill['side']=='buy':
            lots[symbol].append({'id':digest([symbol,at,str(q),str(price)]),'qty':q,'remaining':q,'price':price,
                                 'entry_at':at,'pnl':Decimal(0),'symbol':symbol,'score':(fill.get('recorded_plan') or {}).get('score')})
        elif fill['side']=='sell':
            while q>0 and lots[symbol]:
                lot=lots[symbol][0]
                if at<lot['entry_at']:return None
                take=min(q,lot['remaining']);lot['remaining']-=take;q-=take;lot['pnl']+=(price-lot['price'])*take
                if lot['remaining']==0:
                    closed.append(dict(id=lot['id'],symbol=symbol,entry_at=lot['entry_at'],closed_at=at,
                                       gross_pnl=float(lot['pnl']),gross_return_pct=float(lot['pnl']/(lot['price']*lot['qty'])*100),score=lot['score']))
                    lots[symbol].pop(0)
            if q>0:return None
    return closed


def mature_opportunities(journal,home,watch,now,limit=40):
    try:cal=review.calendar(home,now)
    except (OSError,ValueError):return {'status':'calendar_unavailable','evaluated_this_run':0}
    rows=journal.db.execute("SELECT f.id,f.payload FROM facts f LEFT JOIN outcomes o ON f.id=o.fact LEFT JOIN attempts a ON f.id=a.fact WHERE f.kind='scanner' AND o.fact IS NULL AND json_extract(f.payload,'$.reference_price')>0 AND (a.observed IS NULL OR a.observed<?) ORDER BY COALESCE(a.observed,0),f.observed LIMIT 2000",(now-21600,)).fetchall()
    cached={};evaluated=0;statuses=collections.Counter()
    for identity,raw in rows:
        event=json.loads(raw)
        if event.get('reference_price') is None:statuses['missing_reference']+=1;continue
        future=[d for d in cal.sessions if cal.records[d]['open']>event['observed_at']]
        if len(future)<5 or future[4]>cal.completed_through():statuses['pending_five_sessions']+=1;continue
        if evaluated>=limit:break
        symbol=event['symbol'];evaluated+=1
        with journal.db:journal.db.execute('INSERT OR REPLACE INTO attempts VALUES(?,?,?)',(identity,now,'attempted'))
        try:
            if symbol not in cached:cached[symbol]=review.history(symbol,home,watch,now)
            bars,source,event_cal=cached[symbol]
            outcome=review.modeled_outcome(event,bars,event_cal,source['fetched_at'])
            outcome['price_observed_at']=source['fetched_at']
            outcome['method']='prospective-daily-proxy-v1'
            outcome['calendar_digest']=event_cal.digest
            statuses[outcome['status']]+=1
            if outcome['status']=='modeled_matured':
                with journal.db:journal.db.execute('INSERT OR IGNORE INTO outcomes VALUES(?,?,?)',(identity,now,packed(outcome)))
        except (OSError,ValueError,KeyError,TypeError):statuses['history_unavailable']+=1
    return {'status':'available','evaluated_this_run':evaluated,'reviewed_states':dict(statuses),
            'coverage':'Oldest 2000 pending cohorts checked; at most 40 matured candidates evaluated per run. Only complete final horizons become outcomes.'}


def saturday_review(home):
    path=Path(home)/'data/research/learning_log.jsonl';entries=[]
    try:
        with path.open('rb') as stream:
            stream.seek(max(0,path.stat().st_size-1_000_000));raw=stream.read(1_000_000)
        for line in raw.splitlines():
            try:
                row=json.loads(line);at=datetime.fromisoformat(row['at'].replace('Z','+00:00'))
                if at.weekday()==5 and at.hour==17:entries.append(row)
            except (ValueError,KeyError,TypeError):continue
    except OSError:pass
    return {'status':'available' if entries else 'unavailable','schedule':'Saturday 10:00 America/Phoenix; weekly score proposal 10:30. Sunday 05:00 is scheduler inspection only.',
            'latest':max(entries,key=lambda r:r['at']) if entries else None,'scope':'Archived retrospective daily proxy, not realized live returns. Mark-to-market changes with no closed trades are not a win rate.'}


def exception_check(candidate,context,config=None):
    """A research scenario only. A high score is never a probability estimate."""
    cfg=config or CONFIG['exception_experiment'];fail=[]
    final=review.number(candidate.get('final_score'));entry=review.number(candidate.get('entry_score'))
    zone=candidate.get('entry_zone','');matched=None
    if final is not None and entry is not None and isinstance(zone,str):
        for pattern in cfg['qualifying_patterns']:
            if pattern['zone'] in zone and pattern['minimum_final_score']<=final<=pattern['maximum_final_score'] and entry==pattern['entry_score']:
                matched=pattern['name'];break
    if matched is None:fail.append('unsupported_or_insufficient_score_pattern')
    for key,ceiling,label in [('daily_trades',cfg['proposed_daily_ceiling'],'daily_ceiling'),('open_positions',cfg['proposed_position_ceiling'],'position_ceiling'),('extra_entries_today',cfg['extra_entries_per_day'],'extra_entry_budget')]:
        count=context.get(key)
        if type(count) is not int or not 0<=count<ceiling:fail.append(label)
    for key in cfg['hard_controls']+cfg.get('evidence_controls',[]):
        if context.get(key) is not True:fail.append(key)
    if context.get('health')!='GREEN':fail.append('health')
    return {'scenario_eligible':not fail,'qualifying_pattern':matched,'failed':fail,'live_enabled':False,'score_is_probability':False}


def report(journal,home,root,now,collection,actual):
    closed=episodes(actual,now);registered=journal.meta('registered_at',now)
    for trade in closed or []:journal.fact(trade['id'],'closed_live_episode',trade['symbol'],trade['closed_at'],trade)
    groups=[]
    for decision,regime,count,matured,mean in journal.db.execute("SELECT json_extract(f.payload,'$.decision'),COALESCE(json_extract(f.payload,'$.regime_context.label'),'unknown'),count(*),count(o.fact),avg(json_extract(o.payload,'$.proxy_return_pct')) FROM facts f LEFT JOIN outcomes o ON f.id=o.fact WHERE kind='scanner' GROUP BY json_extract(f.payload,'$.decision'),COALESCE(json_extract(f.payload,'$.regime_context.label'),'unknown')"):
        groups.append({'scanner_decision':decision,'regime_context':regime,'cohorts':count,'matured':matured,'pending_or_unavailable':count-matured,
                       'mean_daily_proxy_pct':round(mean,4) if mean is not None else None,
                       'cost_sensitivity':[{'round_trip_cost_pct':cost,'mean_proxy_pct':round(mean-(cost-.1),4) if mean is not None else None} for cost in (.1,.25,.5)],
                       'scope':'Scanner cohorts, not proven live missed trades or independent samples.'})
    incidents=collections.Counter(json.loads(r[0])['category'] for r in journal.db.execute("SELECT payload FROM facts WHERE kind='incident'"))
    notes=[]
    if incidents.get('reserved_quantity'):notes.append({'kind':'engineering','finding':'Reserved-share stop rejections require linked bracket reconciliation, not weaker protection rules.','observations':incidents['reserved_quantity'],'status':'review_existing_fix_and_current_health','evidence':'Broker-held bracket fix; verify current health separately.','source':'/command/review'})
    notes.append({'kind':'execution','finding':'Await independently completed live trade episodes; open buys and partial exits do not establish a win rate.','status':'collecting_evidence'})
    proposals=safe_read(Path(home)/'data/proposals.json')
    proxy=safe_read(Path(home)/'data/research/replay_latest.json')
    expected=None
    try:expected=review.calendar(home,now).completed_through()
    except (OSError,ValueError):pass
    return {'version':1,'method_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'generated_at':now,'registered_at':registered,'execution_enabled':False,'automatic_live_changes':False,
            'actual':{'status':actual['status'],'recorded_fills':len(actual.get('fills',[])),
                      'completed_episodes':len(closed) if closed is not None else None,
                      'forward_episodes_since_registration':sum(t['entry_at']>registered for t in closed or []),
                      'gross_pnl_completed_episodes':sum(t['gross_pnl'] for t in closed) if closed is not None else None,
                      'fees_reconciled':False,'scope':'Recorded FIFO evidence only; actual economic results exclude unverified fees and prior-account reconciliation.'},
            'opportunities':groups,'collection':collection,'incidents':dict(incidents),'lessons':notes,
            'weekend':saturday_review(home),'daily_replay':{'generated_at':proxy.get('generated_at'),'data_through':proxy.get('data_through'),
                'expected_completed_through':expected,'current':bool(expected and proxy.get('data_through')==expected)},
            'existing_value_learning':{'minimum_scored_closed_matches':20,'step':2,'scope':'Weekly existing score-floor proposals require operator approval; historical proxy performance does not auto-change floors.',
                                       'pending_proposals':sum(p.get('status')=='pending' for p in proposals) if isinstance(proposals,list) else None},
            'cap_exception':dict(CONFIG['exception_experiment'],status='research_proposal_unvalidated',
                evidence_needed=['cost-aware out-of-sample comparison','independent forward trade episodes','accurate contemporaneous scores and regimes','unchanged hard risk/protection checks']),
            'limitations':['No API or language model is required for this reproducible evidence loop.','Some live skip reasons and historical news/valuation publication vintages are not recorded; scanner results cannot fill those gaps.',
                           'Revised historical data and reused review sets do not constitute fresh validation.','Profits, win rates and tax results are not inferred from pending observations.']}


def component_contracts():
    components={
      'trend':['completed adjusted OHLC','trend persistence by declared horizon'],
      'momentum':['return paths','cost-aware continuation versus reversal'],
      'volume_liquidity':['volume/quote provenance','spread and fill costs, not volume alone'],
      'market_regime':['market breadth and macro release vintages','performance across unseen regimes'],
      'company_news':['original publication time and entity attribution','post-publication outcomes without headline lookahead'],
      'valuation':['fiscal-period data, debt and dilution','forward results; price alone is not value'],
      'entry_scoring':['recorded score components and thresholds','chronological cost-aware comparisons'],
      'sizing_and_caps':['cash, exposure and risk constraints','bounded extra-entry/position shadow scenarios'],
      'execution':['planned orders and confirmed fills','rejects, slippage, partials and outage recovery'],
      'holding_and_exit':['declared thesis, invalidation and persistent exits','hold/exit comparisons at matched risk, not expiry-triggered selling']}
    return [{'component':key,'required_evidence':value[0],'test_target':value[1],
             'promotion':'versioned proposal -> chronological tests -> forward validation -> explicit live approval',
             'status':'collection_or_adapter_validation','automatic_live_changes':False} for key,value in components.items()]


def run(root=ROOT,home=HOME,watch=review.WATCH,store=None,state=Path('/var/lib/ponder-learning'),publish=Path('/srv/ponder-learning'),now=None):
    live_clock=now is None
    now=time.time() if now is None else now;store=Path(store or root/'research_review');state=Path(state);publish=Path(publish)
    state.mkdir(parents=True,exist_ok=True);publish.mkdir(parents=True,exist_ok=True)
    with (state/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        journal=Journal(state/'learning.sqlite3',now)
        try:
            collection={'scanner':import_opportunities(journal,store,now),'incidents':import_incidents(journal,home,now)}
            collection['maturity']=mature_opportunities(journal,home,watch,now)
            result=report(journal,home,root,now,collection,review.actual_fills(home=home))
            from setup_learning_audit import analyse
            from scoring_policy import policy,supervise
            result['scoring_policy']=policy(home,root)
            account=safe_read(root/'transition_state/account/latest.json',2_000_000)
            holding_now=time.time() if live_clock else now
            result['position_review']=supervise(account,review.actual_fills(home=home),home,watch,Path('/srv/ponder-valuation/symbols'),holding_now)
            result['position_review']['observed_at']=holding_now
            result['evidence_sources']=safe_read(Path('/srv/ponder-evidence-sources/latest.json'),500_000)
            result['component_learning']=component_contracts()
            nominations=safe_read(Path('/srv/ponder-research-nominations/latest.json'),500_000)
            result['research_nominations']=nominations
            result['research_nominations']['fresh']=0<=holding_now-nominations.get('updated_at',0)<=1800
            expansion=safe_read(Path('/srv/ponder-strategy-expansion/latest.json'),500_000)
            result['strategy_expansion']={k:v for k,v in expansion.items() if k not in ('examples','catalog','role_fields')}
            result['strategy_expansion']['fresh']=0<=holding_now-expansion.get('updated_at',0)<=1800
            try:result['historical_setup_audit']=analyse(home,root,now)
            except (OSError,ValueError,KeyError,TypeError):result['historical_setup_audit']={'status':'unavailable','deployment_approved':False}
            from strategy_followup import review as strategy_review
            result['strategy_followup']=strategy_review(result['historical_setup_audit'],safe_read(Path('/srv/ponder-research-team/latest.json'),2_000_000),home,holding_now)
            result['analysis_cutoff_at']=now
            result['generated_at']=time.time() if live_clock else now
            # Preserve prior published conclusions instead of rewriting history.
            evidence={k:v for k,v in result.items() if k not in ('generated_at','collection')};revision=digest(semantic(evidence));result['revision']=revision
            with journal.db:journal.db.execute('INSERT OR IGNORE INTO runs VALUES(?,?,?)',(revision,now,sqlite3.Binary(zlib.compress(packed(result).encode()))))
            save(publish/'latest.json',result);return result
        finally:journal.close()


if __name__=='__main__':
    value=run();print(packed({'version':value['version'],'revision':value['revision'],'execution_enabled':False}))
