"""Read-only review models and passive scanner observations. No broker client.

Actual recorded fills, prospective observations and historical daily proxies are
separate datasets. Daily charts and modeled outcomes cannot establish actual
execution quality or show which unrecorded news the engine used.
"""
import csv,hashlib,importlib.util,io,json,math,os,re,sqlite3,time
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parent
HOME=Path('/home/ubuntu/ponder-live')
WATCH=Path('/srv/ponder-market-watch')
STORE=ROOT/'research_review'
NY=ZoneInfo('America/New_York')


def number(value):
    if isinstance(value,bool):return None
    try:
        result=float(value)
        return result if math.isfinite(result) else None
    except (TypeError,ValueError,OverflowError):return None


def read_json(path,limit=1_000_000):
    if path.is_symlink():raise ValueError('Symlink input rejected')
    with path.open('rb') as handle:raw=handle.read(limit+1)
    if len(raw)>limit:raise ValueError('Oversized input')
    return json.loads(raw)


def calendar(home=HOME,now=None):
    # Maturity is a pure standard-library module: reuse the production schema
    # without importing the engine, broker, settings or application startup.
    source=ROOT/'deployment/ponder-live/ponder_live/maturity.py'
    spec=importlib.util.spec_from_file_location('ponder_review_calendar',source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.Calendar.load(home/'data/research/calendar.json',time.time() if now is None else now)


def snapshot_observations(store=STORE):
    """Publish a checkpointed, atomic reader copy without requiring source WAL
    writes from isolated consumers. SQLite backup supplies a consistent view.
    """
    store=Path(store);source=store/'observations.sqlite3'
    if not source.exists():return None
    temporary=store/('.observations-snapshot-'+str(os.getpid())+'.sqlite3')
    try:
        with sqlite3.connect('file:'+str(source)+'?mode=ro',uri=True,timeout=2) as original:
            target=sqlite3.connect(temporary)
            try:
                original.backup(target)
                target.execute('PRAGMA journal_mode=DELETE');target.commit()
            finally:target.close()
        temporary.chmod(0o644);temporary.replace(store/'observations.snapshot.sqlite3')
        return store/'observations.snapshot.sqlite3'
    finally:
        if temporary.exists():temporary.unlink()


def record_observations(report,rows,store=STORE):
    """First-observed immutable snapshots; identical observations deduplicate.

    Daily reference prices are never labeled executable entry prices. Outcome
    modeling starts at a strictly later exchange open, not a past closing price.
    """
    store.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=store/'observations.sqlite3'
    fd=os.open(path,os.O_CREAT|os.O_RDWR,0o600);os.close(fd)
    source=hashlib.sha256((ROOT/'market_scanner_v2.py').read_bytes()).hexdigest()
    observed=time.time()
    if number(report.get('updated_at')) is None or report['updated_at']>observed+1:
        raise ValueError('Invalid scanner observation chronology')
    by_symbol={r['symbol']:r for r in rows}
    regime_path=ROOT/'static/research/market_regime_filter_latest.json'
    regime={}
    try:
        if 0<=observed-regime_path.stat().st_mtime<=3600:regime=read_json(regime_path,65536)
    except (OSError,ValueError,TypeError):pass
    with sqlite3.connect(path) as db:
        db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA synchronous=FULL')
        db.execute('CREATE TABLE IF NOT EXISTS observations(id TEXT PRIMARY KEY, symbol TEXT, observed REAL, payload TEXT)')
        db.execute('CREATE INDEX IF NOT EXISTS observation_order ON observations(observed,id)')
        for decision in report['decisions']:
            symbol=decision.get('symbol','')
            if not re.fullmatch(r'[A-Z]{1,5}',symbol):continue
            row=by_symbol.get(symbol,{})
            data=dict(symbol=symbol,decision=decision['decision'],reason=str(decision['reason'])[:600],
                      score=row.get('final_score'),entry_score=row.get('entry_score'),
                      reference_price=row.get('price'),reference_session=row.get('daily_bar_asof'),
                      source_sha256=source,threshold_context='Scanner eligibility only; final live gates are separate',
                      regime_context={'label':str(regime.get('regime','unknown'))[:60],'score':number(regime.get('regime_score'))})
            key=hashlib.sha256(json.dumps(data,sort_keys=True,allow_nan=False).encode()).hexdigest()
            data.update(id=key,observed_at=observed,source_reported_at=report['updated_at'],
                        regime_source_reported_at=regime.get('updated_at'),regime_context_note='Background observed at collection, not proof of live gate or historical quote availability')
            db.execute('INSERT OR IGNORE INTO observations VALUES(?,?,?,?)',
                       (key,symbol,observed,json.dumps(data,allow_nan=False)))

    snapshot_observations(store)


def observations(symbol=None,store=STORE,limit=500):
    path=store/'observations.sqlite3'
    if not path.exists():return []
    with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=2) as db:
        query='SELECT payload FROM observations'
        args=[]
        if symbol:query+=' WHERE symbol=?';args.append(symbol)
        query+=' ORDER BY observed DESC LIMIT ?';args.append(min(2000,max(1,limit)))
        return [json.loads(row[0]) for row in db.execute(query,args)]


def history(symbol,home=HOME,watch=WATCH,now=None):
    if not re.fullmatch(r'[A-Z][A-Z.]{0,9}',symbol):raise ValueError('Invalid symbol')
    cal=calendar(home,now)
    raw=[];source=None;fetched=None
    try:
        value=read_json(watch/'symbols'/(symbol+'.json'))
        if value.get('ohlcv'):
            raw=[dict(d=datetime.fromisoformat(r['t'].replace('Z','+00:00')).astimezone(NY).date().isoformat(),
                      o=r['o'],h=r['h'],l=r['l'],c=r['c'],v=r.get('v')) for r in value['ohlcv']]
            source='Alpaca IEX split-adjusted completed daily bars';fetched=value['fetched_at']
    except (OSError,ValueError,KeyError,TypeError):pass
    if not raw:
        value=read_json(home/'data/research/bars'/(symbol+'.json'))
        raw=value['bars'];source='Existing curated adjusted daily cache; source/adjustment may differ from live fills';fetched=value['fetched_at']
    through=cal.completed_through(fetched)
    rows=[]
    for row in raw:
        if row['d']>through:continue
        values=[number(row.get(key)) for key in ('o','h','l','c')]
        if None in values:raise ValueError('Invalid OHLC')
        o,h,l,c=values
        if not 0<l<=min(o,c)<=max(o,c)<=h:raise ValueError('Invalid OHLC')
        if rows and row['d']<=rows[-1]['d']:raise ValueError('Unordered/duplicate bars')
        rows.append(dict(d=row['d'],o=o,h=h,l=l,c=c,v=number(row.get('v'))))
    if not rows:raise ValueError('No completed candle history')
    expected={d for d in cal.sessions if rows[0]['d']<=d<=through}
    missing=expected-{r['d'] for r in rows}
    return rows,dict(source=source,fetched_at=fetched,completed_through=rows[-1]['d'],
                     calendar_completed_through=through,missing_sessions=len(missing),
                     coverage='complete_available_range' if not missing else 'missing_sessions_or_stale_bars',
                     daily_only=True,live_quote=False),cal


def trends(rows):
    closes=[r['c'] for r in rows]
    decorated=[]
    for i,row in enumerate(rows):
        entry=dict(row)
        for size in (20,50,200):
            entry['sma'+str(size)]=sum(closes[i-size+1:i+1])/size if i+1>=size else None
        decorated.append(entry)
    last=decorated[-1];p=last['c'];s20=last['sma20'];s50=last['sma50']
    direction=('insufficient_history_for_50_session_alignment' if s50 is None else
               'bullish_daily_alignment' if p>s20>s50 else 'bearish_daily_alignment' if p<s20<s50 else 'mixed_daily_alignment')
    fits={}
    for size in (20,60):
        if len(rows)<size:continue
        values=closes[-size:];xm=(size-1)/2;ym=sum(values)/size
        slope=sum((i-xm)*(value-ym) for i,value in enumerate(values))/sum((i-xm)**2 for i in range(size))
        start=ym-slope*xm
        fits[str(size)]=dict(first=rows[-size]['d'],last=rows[-1]['d'],start=start,end=start+slope*(size-1),
                             slope_per_session=slope,label='Historical fitted trend; not a forecast')
    return decorated,dict(direction=direction,sma20=s20,sma50=s50,sma200=last['sma200'],
                           extreme_window_sessions=min(20,len(rows)),
                           observed_support20=min(r['l'] for r in rows[-20:]),
                           observed_resistance20=max(r['h'] for r in rows[-20:]),fits=fits,
                           note='Moving averages, fitted trends and recent extremes describe price history. They are not recorded trade rationale unless separately documented.')


def actual_fills(symbol=None,home=HOME,limit=5000):
    path=home/'data/fills.sqlite3'
    if not path.exists():return dict(status='unavailable',fills=[],matches=[],open_lots=[],coverage='No live fill ledger available')
    try:
        with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=2) as db:
            cols={r[1] for r in db.execute('PRAGMA table_info(fills)')}
            qty='COALESCE(qty_decimal,CAST(qty AS TEXT))' if 'qty_decimal' in cols else 'CAST(qty AS TEXT)'
            query='SELECT symbol,side,kind,'+qty+',price,filled_ts,filled_at,cid FROM fills'
            args=[]
            if symbol:query+=' WHERE symbol=?';args.append(symbol)
            query+=' ORDER BY filled_ts DESC LIMIT ?';args.append(limit+1)
            records=db.execute(query,args).fetchall()
            plan_cols={r[1] for r in db.execute('PRAGMA table_info(plans)')}
            created='created' if 'created' in plan_cols else 'NULL'
            plans={r[0]:dict(expected=r[1],stop=r[2],take=r[3],score=r[4],entry_score=r[5],created_at=r[6])
                   for r in db.execute('SELECT cid,expected,stop,take,score,entry_score,'+created+' FROM plans')}
        capped=len(records)>limit;records=list(reversed(records[:limit]))
        fills=[];lots={};matches=[];missing_time=0;unmatched_sell=Decimal(0)
        for sym,side,kind,q,price,stamp,filled_at,cid in records:
            q=Decimal(str(q));price=number(price);stamp=number(stamp)
            if not q.is_finite() or q<=0 or price is None or price<=0:continue
            fill=dict(symbol=sym,side=side,kind=kind,qty=str(q),price=price,filled_at=filled_at,
                      timestamp=stamp,session=datetime.fromtimestamp(stamp,NY).date().isoformat() if stamp else None,
                      recorded_plan=plans.get(cid),reason_status='Recorded plan only; original narrative/news rationale not recorded' if cid in plans else 'No matching recorded plan')
            fills.append(fill)
            if stamp is None:missing_time+=1;continue
            if side=='buy':lots.setdefault(sym,[]).append(dict(qty=q,price=price,entry=fill))
            elif side=='sell':
                need=q
                while need>0 and lots.get(sym):
                    lot=lots[sym][0];take=min(need,lot['qty'])
                    pnl=(Decimal(str(price))-Decimal(str(lot['price'])))*take
                    matches.append(dict(symbol=sym,qty=str(take),entry=lot['price'],exit=price,gross_pnl=float(pnl),
                                        result='worked_gross' if pnl>0 else 'did_not_work_gross' if pnl<0 else 'flat_gross',
                                        entry_session=lot['entry']['session'],exit_session=fill['session'],exit_kind=kind))
                    lot['qty']-=take;need-=take
                    if lot['qty']==0:lots[sym].pop(0)
                unmatched_sell+=need
        outcome_status='recorded_fifo_reconstruction'
        if capped or missing_time or unmatched_sell:
            matches=[];outcome_status='withheld_incomplete_ledger_or_chronology'
        return dict(status='available',fills=fills,matches=matches,
                    open_lots=[dict(symbol=sym,qty=str(lot['qty']),entry=lot['price']) for sym,items in lots.items() for lot in items],
                    gross_pnl=sum(row['gross_pnl'] for row in matches) if outcome_status=='recorded_fifo_reconstruction' else None,
                    outcome_status=outcome_status,missing_fill_time=missing_time,unmatched_sell_qty=str(unmatched_sell),
                    coverage_limited=capped,coverage='Recorded terminal-order fill ledger; partial open orders may be absent. FIFO results exclude fees and prior-inventory reconciliation. Truncated, unmatched or undated histories withhold outcome classification.')
    except (sqlite3.Error,ValueError,TypeError,ArithmeticError):
        return dict(status='unavailable',fills=[],matches=[],open_lots=[],coverage='Live ledger unreadable; results withheld')


def modeled_outcome(event,bars,cal,fetched_at):
    """Five fully completed sessions starting at a STRICTLY later open.

    Full horizon maturity is mandatory even when an earlier stop/target touched.
    This avoids informative censoring. A next-open daily proxy is not execution.
    """
    if event.get('reference_price') is None:return dict(status='not_evaluable_missing_reference')
    future=[d for d in cal.sessions if cal.records[d]['open']>event['observed_at']]
    if len(future)<5:return dict(status='pending_calendar_or_future_sessions')
    horizon=future[:5];ending=horizon[-1]
    if ending>cal.completed_through() or ending>cal.completed_through(fetched_at):
        return dict(status='pending_full_five_session_horizon',entry_session=horizon[0],horizon_end=ending)
    lookup={r['d']:r for r in bars}
    if any(day not in lookup for day in horizon):return dict(status='withheld_missing_session_bars',horizon_end=ending)
    path=[lookup[d] for d in horizon];entry=path[0]['o'];stop=entry*.94;target=entry*1.12
    exit_price=path[-1]['c'];why='five_session_close'
    for b in path:
        if b['o']<=stop:exit_price=b['o'];why='stop_gap';break
        if b['o']>=target:exit_price=b['o'];why='target_gap';break
        if b['l']<=stop:exit_price=stop;why='stop_touch';break
        if b['h']>=target:exit_price=target;why='target_touch';break
    result=(exit_price/entry-1)*100-.1
    return dict(status='modeled_matured',entry_session=horizon[0],horizon_end=ending,reference_entry=entry,
                modeled_exit=exit_price,proxy_return_pct=round(result,4),exit_reason=why,
                result='worked_in_daily_proxy' if result>0 else 'did_not_work_in_daily_proxy',
                assumptions='Next future regular-session open, 6% stop / 12% target, conservative stop-first daily ambiguity, 0.10% modeled round-trip cost. No actual fill or software-exit claim.')


def historical_examples(home=HOME,now=None):
    try:
        cal=calendar(home,now);path=home/'data/research/events.csv'
        if path.is_symlink() or path.stat().st_size>32_000_000:raise ValueError('Historical envelope unavailable')
        accepted=[];pending=0;missing_attestation=0
        with path.open(newline='') as handle:
            for i,row in enumerate(csv.DictReader(handle)):
                if i>=30000:raise ValueError('Historical review exceeds bound')
                if row.get('family')!='shadow_setups':continue
                if str(row.get('maturity_version'))!='1':missing_attestation+=1
                if cal.accepts(row):
                    accepted.append(dict(symbol=row['symbol'],session=row['session'],horizon_end=row['horizon_end'],
                                         proxy_return_pct=float(row['bracket_5d']),source='Matured historical shadow proxy, not a live fill'))
                else:pending+=1
        accepted.sort(key=lambda r:(r['session'],r['symbol']),reverse=True)
        return dict(status='available' if accepted else 'withheld_no_attested_outcomes',
                    matured=len(accepted),positive=sum(r['proxy_return_pct']>0 for r in accepted),
                    nonpositive=sum(r['proxy_return_pct']<=0 for r in accepted),pending_or_unattested=pending,
                    missing_attestation=missing_attestation,examples=accepted[:30])
    except (OSError,ValueError,TypeError,KeyError):return dict(status='withheld_maturity_or_data_unavailable',examples=[])


def summary(home=HOME,root=ROOT,store=STORE,now=None):
    now=time.time() if now is None else now
    actual=actual_fills(home=home)
    actual.update(recorded_fill_count=len(actual['fills']),matched_lot_count=len(actual['matches']),
                  worked_lots=sum(r['gross_pnl']>0 for r in actual['matches']),
                  failed_lots=sum(r['gross_pnl']<0 for r in actual['matches']))
    actual['fills']=actual['fills'][-200:];actual['matches']=actual['matches'][-50:]
    observed=observations(store=store,limit=500)
    scanner={}
    try:scanner=read_json(root/'static/research/scanner_run_latest.json')
    except (OSError,ValueError,TypeError):pass
    return dict(version=1,generated_at=now,actual=actual,historical_shadow=historical_examples(home,now),
                observations=observed[:100],observation_count_returned=len(observed),scanner=scanner,
                note='Actual fills, tracked opportunities and historical proxies are separate evidence. New opportunities remain pending until their full future horizon matures.',
                execution_enabled=False)


def detail(symbol,home=HOME,watch=WATCH,store=STORE,now=None):
    rows,source,cal=history(symbol,home,watch,now)
    candles,context=trends(rows)
    if source['missing_sessions']:
        for row in candles:
            for key in ('sma20','sma50','sma200'):row[key]=None
        context.update(direction='withheld_missing_session_coverage',fits={},sma20=None,sma50=None,sma200=None,
                       note='Trend overlays withheld because exchange-session coverage is incomplete; candles retain their actual dates.')
    seen=observations(symbol,store,100)
    for event in seen:event['outcome']=modeled_outcome(event,rows,cal,source['fetched_at'])
    actual=actual_fills(symbol,home)
    for fill in actual['fills']:
        before=[r for r in rows if fill.get('session') and r['d']<fill['session']]
        fill['reconstructed_daily_context']=trends(before)[1] if before and not source['missing_sessions'] else None
        plan=fill.get('recorded_plan');cutoff=number(plan.get('created_at')) if plan else None
        fill['matching_pretrade_scanner_observation']=None
        if fill['side']=='buy' and plan and cutoff is not None:
            candidates=[r for r in seen if r['observed_at']<=cutoff and r.get('reference_session')==cal.completed_through(cutoff)
                        and r.get('score')==plan.get('score') and r.get('entry_score')==plan.get('entry_score')]
            if candidates:
                best=max(candidates,key=lambda r:r['observed_at'])
                fill['matching_pretrade_scanner_observation']={key:best.get(key) for key in ('observed_at','reference_session','score','entry_score','reason')}
    return dict(symbol=symbol,candles=candles[-500:],trend=context,source=source,
                actual=actual,observations=seen,execution_enabled=False)
