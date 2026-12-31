"""Paper/shadow symbol nominations for independent scanner re-evaluation.

No broker client, network, order methods, live scores or policy writes. A source
score is a research flag, never a calibrated probability or live approval.
"""
import collections,hashlib,importlib.util,json,math,re,time
from datetime import datetime,timezone
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT=Path('/home/ubuntu/trading-bot');SYMBOL=re.compile(r'^[A-Z]{1,5}$')
FAMILIES={'etf_setups','earnings_reaction_setups','gap_setups','daytrade_setups','smallcap_setups','largecap_pullback_setups','ipo_setups','shadow_setups','near_miss_signals'}
THRESHOLDS={'paper':80,'shadow':80,'intraday_shadow':80}

def finite(v):return float(v) if type(v) in (int,float) and math.isfinite(v) else None
def packed(v):return json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(v):return hashlib.sha256(packed(v).encode()).hexdigest()
def read(path,maximum=1_000_000):
    try:
        if path.is_symlink():return {}
        with path.open('rb') as f:raw=f.read(maximum+1)
        return json.loads(raw) if len(raw)<=maximum else {}
    except (OSError,ValueError):return {}
def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp');tmp.write_text(packed(value));tmp.chmod(0o644);tmp.replace(path)
def stamp(value):
    dt=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if dt.tzinfo is None:raise ValueError('Aware timestamp required')
    return dt.timestamp()
def fresh(value,now,age):return finite(value) is not None and 0<=now-value<=age

def load_calendar(path,now):
    file=PROJECT/'deployment/ponder-live/ponder_live/maturity.py'
    spec=importlib.util.spec_from_file_location('nomination_calendar',file);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.Calendar.load(path,now)

def source_flags(shadow,paper,intraday,now):
    """Retain per-source scales and timestamps, without averaging scores or votes."""
    result=[];problems=collections.Counter()
    def add(kind,row,symbol,score,observed,reference,scale,family,source_hash):
        if not isinstance(symbol,str) or not SYMBOL.fullmatch(symbol):problems['unsupported_native_symbol']+=1;return
        score=finite(score)
        if score is None or not THRESHOLDS[kind]<=score<=100:return
        if not fresh(observed,now,7*86400):problems['source_old_or_future']+=1;return
        if not isinstance(reference,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',reference):reference=None
        item={'symbol':symbol,'source':kind,'source_score':score,'score_scale':scale,'family':family,
              'observed_at':observed,'reference_session':reference,'source_sha256':source_hash,
              'strategy_deployment_approved':False,'win_probability':None}
        item['id']=digest(item);result.append(item)
    if shadow.get('version')==1 and shadow.get('execution_enabled') is False and fresh(shadow.get('updated_at'),now,1800):
        for family,rows in shadow.get('families',{}).items():
            if family not in FAMILIES or not isinstance(rows,list):continue
            for row in rows[:150]:
                if isinstance(row,dict):add('shadow',row,row.get('symbol'),row.get('score'),row.get('observed'),row.get('reference'),'expanded_technical_rank_0_to_100_not_probability',family,digest({'row':row,'family':family,'score_note':shadow.get('score_note')}))
    else:problems['shadow_report_missing_or_stale']+=1
    decision=paper.get('decision',{});context=paper.get('context',{})
    if (str(context.get('endpoint','')).rstrip('/')=='https://paper-api.alpaca.markets' and decision.get('paper_only') is True
        and decision.get('version')=='paper-entry-filters-v1'):
        try:observed=stamp(context.get('now'));source=stamp(paper.get('scanner_source_timestamp'))
        except (ValueError,TypeError,OverflowError):observed=None;source=None
        if observed is not None and source is not None and 0<=observed-source<=900:
            rows={r.get('symbol'):r for r in paper.get('scanner_rows',[])[:100] if isinstance(r,dict)};fingerprint=digest(paper)
            for row in paper.get('candidates',[])[:100]:
                if not isinstance(row,dict):continue
                symbol=row.get('symbol');reference=rows.get(symbol,{}).get('daily_bar_asof')
                add('paper',row,symbol,row.get('score'),observed,reference,'paper_candidate_score_0_to_100_not_probability',decision.get('selected','unknown'),fingerprint)
        else:problems['paper_source_clock_invalid']+=1
    else:problems['verified_paper_candidate_report_missing']+=1
    if fresh_epoch_or_iso(intraday.get('updated_at'),now,7*86400) and intraday.get('safety',{}).get('orders_enabled') is False:
        fingerprint=digest(intraday)
        for row in intraday.get('new_shadow_signals',[])[:20]:
            try:observed=stamp(row.get('signal_timestamp'))
            except (ValueError,TypeError):continue
            add('intraday_shadow',row,row.get('symbol'),row.get('final_score'),observed,
                datetime.fromtimestamp(observed,ZoneInfo('America/New_York')).date().isoformat(),'legacy_scanner_final_score_not_probability','high_risk_intraday_shadow',fingerprint)
    return result,dict(problems)

def fresh_epoch_or_iso(value,now,age):
    try:t=stamp(value) if isinstance(value,str) else value
    except (ValueError,TypeError,OverflowError):return False
    return fresh(t,now,age)

def price_check(symbol,asof,watch,cal,now):
    value=read(watch/'symbols'/(symbol+'.json'));observed=value.get('fetched_at');price=finite(value.get('price'))
    if value.get('status')!='scored' or value.get('asof')!=asof:return 'current_completed_history_missing',None
    if not fresh(observed,now,172800) or cal.completed_through(observed)!=asof:return 'price_finality_or_freshness_missing',None
    if price is None or price<5:return 'existing_live_price_floor_not_met',price
    rows=value.get('ohlcv',[]);last=rows[-1] if isinstance(rows,list) and rows else {}
    try:
        day=datetime.fromtimestamp(stamp(last['t']),ZoneInfo('America/New_York')).date().isoformat()
        o,h,l,c=[finite(last.get(k)) for k in ('o','h','l','c')]
        if day!=asof or None in (o,h,l,c) or not 0<l<=min(o,c)<=max(o,c)<=h:raise ValueError
    except (ValueError,KeyError,TypeError,OverflowError):return 'completed_reference_bar_invalid',price
    if c<5:return 'existing_live_price_floor_not_met',c
    if abs(c-price)>max(.02,c*.001):return 'reference_price_inconsistent',price
    return None,price

def run(project=PROJECT,watch=Path('/srv/ponder-market-watch'),expansion=Path('/srv/ponder-strategy-expansion'),
        publish=Path('/srv/ponder-research-nominations'),calendar_path=Path('/srv/ponder-team-observations/calendar.json'),now=None):
    now=time.time() if now is None else now;project=Path(project);watch=Path(watch);publish=Path(publish)
    flags,problems=source_flags(read(expansion/'rankings.json',2_000_000),read(project/'paper_switch_data/latest.json',2_000_000),
                              read(project/'static/research/day_trade_shadow_sector_latest.json'),now)
    try:cal=load_calendar(calendar_path,now);asof=cal.completed_through()
    except (OSError,ValueError,TypeError):cal=None;asof=None
    universe=set(s for s in read(watch/'state.json').get('universe',[]) if isinstance(s,str) and SYMBOL.fullmatch(s))
    price_cache={};accepted=[];review=[]
    for row in sorted(flags,key=lambda r:(r['source'],-r['source_score'],r['symbol']))[:300]:
        reason=None
        if cal is None or not asof:reason='verified_calendar_unavailable'
        elif row['symbol'] not in universe:reason='not_in_supported_universe'
        elif row['reference_session']!=asof:reason='source_session_requires_refresh'
        elif not fresh(row['observed_at'],now,172800):reason='source_requires_new_observation'
        else:
            if row['symbol'] not in price_cache:price_cache[row['symbol']]=price_check(row['symbol'],asof,watch,cal,now)
            reason,price=price_cache[row['symbol']];row['current_completed_reference_price']=price
        row=dict(row,eligible_for_scanner_recheck=reason is None,reason=reason or 'independent_scanner_and_all_live_gates_required')
        review.append(row)
        if not reason:accepted.append(row)
    # Fair source rotation; multiple sources never increase a score or remove a gate.
    grouped={kind:[r for r in accepted if r['source']==kind] for kind in THRESHOLDS};nominations=[];seen=set()
    while any(grouped.values()) and len(nominations)<12:
        for kind in THRESHOLDS:
            if not grouped[kind]:continue
            row=grouped[kind].pop(0)
            if row['symbol'] in seen:continue
            seen.add(row['symbol']);origins=[r for r in accepted if r['symbol']==row['symbol']]
            nominations.append({'symbol':row['symbol'],'reference_session':asof,'origins':origins[:6],
                                'eligibility':'recheck_only','strategy_deployment_approved':False})
            if len(nominations)>=12:break
    scanner=read(project/'static/research/scanner_run_latest.json');scans={r.get('symbol'):r for r in scanner.get('decisions',[]) if isinstance(r,dict)}
    used={r.get('symbol'):r for r in scanner.get('research_nominations',[]) if isinstance(r,dict)}
    for row in review:
        nomination=used.get(row['symbol'],{});ids={r.get('id') for r in nomination.get('origins',[])}
        matched=row['id'] in ids and fresh(scanner.get('updated_at'),now,1800) and scanner['updated_at']>=row['observed_at']
        decision=scans.get(row['symbol'],{}) if matched else {}
        row['last_scanner_result']={k:decision.get(k) for k in ('decision','reason','score','entry_score')} if matched else None
    previous=read(publish/'latest.json');changed=digest(review)!=previous.get('flags_revision')
    value={'version':1,'updated_at':now,'asof':asof,'policy':'symbol_nomination_only','execution_enabled':False,'automatic_policy_changes':False,
      'thresholds':THRESHOLDS,'flags_revision':digest(review),'changed':changed,'flags':review,'flags_truncated':len(flags)>len(review),'source_flag_count':len(flags),'nominations':nominations,
      'candidate_count':len(nominations),'flag_count':len(review),'scanner_slots':4,'source_problems':problems,
      'status':'ready_for_independent_scanner_recheck' if nominations else 'watch_or_awaiting_fresh_inputs',
      'rules':['A research score is not a win probability. No source-score boosts or copied exits.',
               'At most four research names enter the existing 40-name discovery budget per scanner refresh; the original 31 symbols remain.',
               'The normal scanner independently fetches and scores each name; its existing filters and 20-candidate selection are unchanged.',
               'A real order remains possible only through the already-running live engine after all existing fresh-quote, risk, evidence and protection gates pass.',
               'Closed sessions permit historical replay and analysis; no new prices, fills or elapsed exchange sessions are invented.']}
    save(publish/'latest.json',value);return value

if __name__=='__main__':
    result=run();print(packed({k:result[k] for k in ('status','flag_count','candidate_count','execution_enabled')}))
