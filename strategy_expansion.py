"""Prospective, frozen broad-market research. No network, credentials or order API.

Daily entries start strictly after first observation. Original contexts are immutable;
news and actual-trading follow-ups are separate snapshots, never hindsight inputs.
"""
import argparse,collections,fcntl,hashlib,importlib.util,json,os,re,sqlite3,time,zlib
from datetime import date,datetime,timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from strategy_catalog import definitions,COMMON_FIELDS,FAMILIES,ROLE_FIELDS
from strategy_models import features,matches,outcome,finite

NY=ZoneInfo('America/New_York');VALID=re.compile(r'^[A-Z][A-Z.]{0,9}$')
MAX_DB=512_000_000;MAX_FACTS=400;MAX_PENDING=100

def packed(v):return json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(v):return hashlib.sha256(packed(v).encode()).hexdigest()
def read(path,maximum=2_000_000):
    try:
        if path.is_symlink():return {}
        with path.open('rb') as f:raw=f.read(maximum+1)
        return json.loads(raw) if len(raw)<=maximum else {}
    except (OSError,ValueError,TypeError):return {}
def save(path,value):
    tmp=path.with_suffix('.tmp');tmp.write_text(packed(value));tmp.chmod(0o644);tmp.replace(path)
def timestamp(v):
    dt=datetime.fromisoformat(str(v).replace('Z','+00:00'))
    if dt.tzinfo is None:raise ValueError('Aware price timestamp required')
    return dt.timestamp()
def fresh(t,now,age):return finite(t) is not None and 0<=now-t<=age

def calendar(path,now):
    # Import the pure maturity validator only; never import the trading engine.
    source=Path(__file__).parent/'deployment/ponder-live/ponder_live/maturity.py'
    if not source.exists():source=Path(__file__).with_name('research_maturity.py')
    spec=importlib.util.spec_from_file_location('expansion_maturity',source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.Calendar.load(path,now)

class Journal:
    def __init__(self,path):
        if path.is_symlink():raise ValueError('Journal symlink rejected')
        self.db=sqlite3.connect(path,timeout=3);self.db.row_factory=sqlite3.Row
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS definitions(id TEXT PRIMARY KEY,registered REAL,spec TEXT);
          CREATE TABLE IF NOT EXISTS contexts(id TEXT PRIMARY KEY,payload BLOB);
          CREATE TABLE IF NOT EXISTS facts(id TEXT PRIMARY KEY,definition TEXT,symbol TEXT,reference TEXT,observed REAL,entry REAL,context TEXT,UNIQUE(definition,symbol,reference));
          CREATE TABLE IF NOT EXISTS outcomes(fact TEXT,horizon INTEGER,observed REAL,payload TEXT,PRIMARY KEY(fact,horizon));
          CREATE TABLE IF NOT EXISTS coverage(symbol TEXT PRIMARY KEY,observed REAL,status TEXT);
          CREATE TABLE IF NOT EXISTS candidates(family TEXT,symbol TEXT,reference TEXT,observed REAL,score REAL,variants TEXT,price REAL,study TEXT,PRIMARY KEY(family,symbol));
          CREATE TABLE IF NOT EXISTS updates(symbol TEXT PRIMARY KEY,observed REAL,context TEXT);
          CREATE TABLE IF NOT EXISTS update_history(symbol TEXT,observed REAL,context TEXT,PRIMARY KEY(symbol,context));
          CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,value TEXT);
          CREATE INDEX IF NOT EXISTS pending ON facts(observed);
        ''')
        if 'study' not in {r[1] for r in self.db.execute('PRAGMA table_info(candidates)')}:self.db.execute('ALTER TABLE candidates ADD COLUMN study TEXT')
        self.db.commit()
    def register(self,now):
        code=hashlib.sha256(Path(__file__).with_name('strategy_models.py').read_bytes()).hexdigest()
        records=[]
        with self.db:
            for spec in definitions():
                spec=dict(spec,model_sha256=code,selection_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest());identity=digest(spec)
                self.db.execute('INSERT OR IGNORE INTO definitions VALUES(?,?,?)',(identity,now,packed(spec)))
                registered=self.db.execute('SELECT registered FROM definitions WHERE id=?',(identity,)).fetchone()[0]
                records.append(dict(spec,id=identity,registered_at=registered))
        return records
    def context(self,value):
        identity=digest(value)
        self.db.execute('INSERT OR IGNORE INTO contexts VALUES(?,?)',(identity,zlib.compress(packed(value).encode())))
        return identity
    def add(self,spec,symbol,reference,now,entry,context):
        if not spec['registered_at']<=now<entry:raise ValueError('Prospective entry and preregistration required')
        identity=digest([spec['id'],symbol,reference]);cid=self.context(context)
        self.db.execute('INSERT OR IGNORE INTO facts VALUES(?,?,?,?,?,?,?)',(identity,spec['id'],symbol,reference,now,entry,cid))
        return self.db.execute('SELECT changes()').fetchone()[0]

def daily_rows(value,cal,now):
    observed=finite(value.get('fetched_at'))
    if observed is None or observed>now or observed<0:return [],{},'invalid_price_observation'
    completed=cal.completed_through(observed);rows=[];byday={};previous=''
    for row in value.get('ohlcv',[])[:4000]:
        try:day=datetime.fromtimestamp(timestamp(row['t']),NY).date().isoformat()
        except (ValueError,KeyError,TypeError,OverflowError):return [],{},'invalid_price_time'
        if day<=previous:return [],{},'unordered_price_history'
        previous=day
        if day not in cal.records:continue
        if day>completed:continue
        values=[finite(row.get(k)) for k in ('o','h','l','c','v')]
        if None in values or not 0<values[2]<=min(values[0],values[3])<=max(values[0],values[3])<=values[1] or values[4]<0:return [],{},'invalid_ohlcv'
        rows.append(row);byday[day]=row
    # Missing sessions cannot be hidden by calculating an N-bar measure.
    if rows:
        days=list(byday);expected=cal.sessions[cal.index[days[0]]:cal.index[days[-1]]+1]
        if days!=expected:return [],{},'missing_daily_sessions'
    return rows,byday,None

def eligible(spec,instrument,company,events,session,now,skip):
    family=spec['family']
    if family=='etf_setups':
        if not fresh(instrument.get('observed_at'),now,172800):return 'fresh_etf_classification_missing'
        if instrument.get('etf') is not True:return 'not_verified_etf'
        if re.search(r'\binverse\b|\bleveraged\b|\b[234]x\b|\bultra',instrument.get('security_name',''),re.I):return 'leveraged_inverse_separate_study_required'
    if family in ('smallcap_setups','largecap_pullback_setups'):
        # Current raw vendor units are deliberately not assumed to be USD.
        cap=finite(company.get('verified_market_cap_usd'))
        if not fresh(company.get('observed_at'),now,172800) or cap is None:return 'verified_market_cap_units_missing'
        if family=='smallcap_setups' and not 300_000_000<=cap<2_000_000_000:return 'outside_declared_smallcap_band'
        if family=='largecap_pullback_setups' and cap<10_000_000_000:return 'outside_declared_largecap_band'
    if family=='ipo_setups':
        try:age=(date.fromisoformat(session)-date.fromisoformat(company['ipo_date'])).days
        except (ValueError,KeyError,TypeError):return 'vendor_ipo_date_missing'
        if not fresh(company.get('observed_at'),now,172800) or not 0<=age<=365:return 'outside_first_year_ipo_or_stale_profile'
    if family=='earnings_reaction_setups':
        recent=[e for e in events if e.get('reported_actuals_available') is True and fresh(e.get('observed_at'),now,43200)
                and 0<=(date.fromisoformat(session)-date.fromisoformat(e['date'])).days<=3
                and (e.get('hour')=='bmo' or e['date']<session)]
        if not recent:return 'recent_reported_actuals_missing'
    if family=='near_miss_signals' and (not skip or not fresh(skip.get('observed_at'),now,1800)):return 'fresh_actual_scanner_skip_missing'
    return None

def scanner_rows(path,now):
    rows={}
    if not path.is_file() or path.is_symlink():return rows
    try:
        with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=1) as db:
            for symbol,observed,payload in db.execute('SELECT symbol,observed,payload FROM observations ORDER BY observed DESC LIMIT 2000'):
                if symbol not in rows and fresh(observed,now,1800):rows[symbol]=json.loads(payload)
    except (sqlite3.Error,ValueError):return {}
    return rows

def context(symbol,value,f,instrument,company,events,news,account,fills,health,skip,now):
    company=dict(company);company.pop('news',None)
    # Source-selected company articles are entity-associated. Broad articles remain broad.
    cn=[a for a in value.get('_company_news',[]) if fresh(a.get('published_at'),now,259200)]
    broad=[{k:a.get(k) for k in ('headline','url','source','datetime','topics','evidence_kind')} for a in news.get('news',[])[:12]
           if fresh(a.get('datetime'),now,86400)] if fresh(news.get('updated_at'),now,1800) else []
    trades=[{k:r.get(k) for k in ('filled_at','symbol','side','kind','qty','price')} for r in fills.get('records',[]) if r.get('symbol')==symbol][:8]
    positions=[{k:r.get(k) for k in ('symbol','qty','market_value')} for r in account.get('positions',[]) if r.get('symbol')==symbol]
    trading={'fills':trades,'positions':positions,'fills_observed_at':fills.get('observed_at'),'account_observed_at':account.get('observed_at'),
             'fresh':fresh(account.get('observed_at'),now,1800),'actual_fill_records_are_not_modeled_outcomes':True}
    gaps=[]
    if not cn:gaps.append('company_news_unavailable')
    if not broad:gaps.append('fresh_broad_news_unavailable')
    if not company:gaps.append('company_profile_unavailable')
    elif not fresh(company.get('observed_at'),now,172800):gaps.append('company_profile_stale')
    if not skip:gaps.append('no_recorded_scanner_decision_for_symbol')
    if not trading['fresh']:gaps.append('account_observation_stale_or_missing')
    price=f['close'];band=next((label for ceiling,label in [(5,'under_5'),(10,'5_to_10'),(20,'10_to_20'),(200,'20_to_200')] if price<ceiling),'200_and_above')
    return {'symbol':symbol,'observed_at':now,'source_price_observed_at':value.get('fetched_at',value.get('observed_at')),
      'features':f,'instrument':instrument,'company':company,'earnings':events[:4],
      'news':{'company':cn[:8],'broad_market':broad,'observed_at':news.get('updated_at'),'broad_is_not_company_confirmation':True},
      'market_regime':{'label':health.get('regime'),'score':health.get('regime_score'),'news_impact':health.get('news_impact'),
         'source_reported_at_raw':health.get('updated_at'),'observed_at':now,'source':'Existing market-regime report','publication_timezone_not_inferred':True,'historical_regime_known':False},
      'scanner_observation':skip or {'decision':'not_observed'},'trading_observation':trading,'price_band':band,'data_gaps':gaps,
      'source_hashes':{'prices':digest(value.get('ohlcv',value.get('bars',[]))),'company':digest(company),'instrument':digest(instrument),'news':digest([cn,broad])},
      'execution_enabled':False,'automatic_promotion':False}

def mature(journal,cal,watch,intraday,now):
    done=0;issues=collections.Counter();daily_cache={}
    query='''SELECT f.*,d.spec FROM facts f JOIN definitions d ON f.definition=d.id
             WHERE (SELECT count(*) FROM outcomes o WHERE o.fact=f.id)<json_array_length(json_extract(d.spec,'$.horizons')) ORDER BY f.observed LIMIT ?'''
    cursor=journal.db.execute("SELECT value FROM state WHERE key='maturity_cursor'").fetchone()
    offset=int(cursor[0]) if cursor else 0
    pending_count=journal.db.execute("SELECT count(*) FROM facts f JOIN definitions d ON f.definition=d.id WHERE (SELECT count(*) FROM outcomes o WHERE o.fact=f.id)<json_array_length(json_extract(d.spec,'$.horizons'))").fetchone()[0]
    batch=journal.db.execute(query.replace('LIMIT ?', 'LIMIT ? OFFSET ?'),(MAX_PENDING,offset)).fetchall()
    journal.db.execute("INSERT OR REPLACE INTO state VALUES('maturity_cursor',?)",(str((offset+len(batch))%max(1,pending_count)),))
    for fact in batch:
        spec=json.loads(fact['spec']);entry=fact['entry']
        if entry>now:continue
        if spec['mode']=='daily':
            if fact['symbol'] not in daily_cache:
                value=read(watch/'symbols'/(fact['symbol']+'.json'));daily_cache[fact['symbol']]=(value,daily_rows(value,cal,now))
            value,(rows,byday,error)=daily_cache[fact['symbol']]
            entryday=datetime.fromtimestamp(entry,NY).date().isoformat();idx=cal.index.get(entryday)
            if error or idx is None:issues[error or 'entry_calendar_missing']+=1;continue
            observed=value.get('fetched_at',0)
            for horizon in spec['horizons']:
                days=cal.sessions[idx:idx+horizon]
                if len(days)!=horizon or days[-1]>cal.completed_through(observed):continue
                if any(day not in byday for day in days):issues['outcome_price_gaps']+=1;continue
                result=outcome([byday[d] for d in days],spec['stop_pct'],spec['target_pct'],spec['round_trip_costs_pct'])
                result.update(horizon_end=days[-1],calendar_digest=cal.digest,price_observed_at=observed)
                journal.db.execute('INSERT OR IGNORE INTO outcomes VALUES(?,?,?,?)',(fact['id'],horizon,now,packed(result)));done+=journal.db.execute('SELECT changes()').fetchone()[0]
        else:
            day=fact['reference'][:10];value=read(intraday/'sessions'/day/(fact['symbol']+'.json'))
            if not value:value=read(intraday/'symbols'/(fact['symbol']+'.json'))
            observed=value.get('observed_at',0)
            if value.get('session')!=day or not fresh(observed,now,7*86400):continue
            bars={timestamp(r['t']):r for r in value.get('bars',[])}
            session=cal.records.get(day,{})
            for horizon in spec['horizons']:
                end=entry+60*horizon
                if end>session.get('close',0) or end+60>observed:continue
                stamps=[entry+60*i for i in range(horizon)]
                if any(t not in bars for t in stamps):issues['outcome_minute_gaps']+=1;continue
                selected=[bars[t] for t in stamps]
                try:features(selected)
                except ValueError:continue
                result=outcome(selected,spec['stop_pct'],spec['target_pct'],spec['round_trip_costs_pct'])
                result.update(horizon_end=end,calendar_digest=cal.digest,price_observed_at=observed)
                journal.db.execute('INSERT OR IGNORE INTO outcomes VALUES(?,?,?,?)',(fact['id'],horizon,now,packed(result)));done+=journal.db.execute('SELECT changes()').fetchone()[0]
    return {'new_outcomes':done,'pending_data_gaps':dict(issues)}

def run(store=Path('/srv/ponder-strategy-expansion'),watch=Path('/srv/ponder-market-watch'),references=Path('/srv/ponder-research-references'),
        valuation=Path('/srv/ponder-valuation'),observations=Path('/srv/ponder-team-observations'),intraday=Path('/srv/ponder-research-intraday'),
        calendar_path=Path('/srv/ponder-team-observations/calendar.json'),scanner=Path('/run/ponder-strategy-expansion/scanner.sqlite3'),now=None,batch=120):
    now=time.time() if now is None else now
    if not 1<=batch<=150:raise ValueError('Bounded research batch required')
    store=Path(store);store.mkdir(parents=True,exist_ok=True);(store/'symbols').mkdir(exist_ok=True);(store/'symbols').chmod(0o755)
    with (store/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);j=Journal(store/'journal.sqlite3')
        try:
            specs=j.register(now);active_ids=[s['id'] for s in specs];study=digest(active_ids);cal=calendar(calendar_path,now);state=read(watch/'state.json');universe=[s for s in state.get('universe',[]) if isinstance(s,str) and VALID.fullmatch(s)]
            cursor_row=j.db.execute("SELECT value FROM state WHERE key='cursor'").fetchone();cursor=int(cursor_row[0])%max(1,len(universe)) if cursor_row else 0
            rotating=(universe+universe)[cursor:cursor+min(batch,len(universe))]
            skips=scanner_rows(scanner,now);priorities=list(skips)[:8]
            minute_symbols=[p.stem for p in sorted((intraday/'symbols').glob('*.json')) if VALID.fullmatch(p.stem)][:24]
            main=read(watch/'latest.json');leaders=[]
            for horizon in ('short','medium','long'):leaders.extend(r['symbol'] for r in main.get('tops',{}).get(horizon,[])[:10] if isinstance(r,dict) and VALID.fullmatch(r.get('symbol','')))
            symbols=list(dict.fromkeys(rotating+leaders+priorities+minute_symbols))[:200]
            instruments=read(references/'instruments.json',8_000_000).get('instruments',{});earnings=read(references/'earnings.json').get('events',[])
            news=read(observations/'news.json');account=read(observations/'account.json');fills=read(observations/'live_fills.json');health=read(Path('/home/ubuntu/trading-bot/static/research/market_regime_filter_latest.json'))
            examples=[];new=0;blocked=collections.defaultdict(collections.Counter);latest=cal.completed_through()
            spy=read(watch/'symbols/SPY.json');spyrows,_,_=daily_rows(spy,cal,now);spyf=features(spyrows) if len(spyrows)>=6 else {}
            size=(store/'journal.sqlite3').stat().st_size;ingest=size<MAX_DB
            for symbol in symbols:
                company=read(valuation/'symbols'/(symbol+'.json'));instrument=instruments.get(symbol,{})
                value=read(watch/'symbols'/(symbol+'.json'));rows,byday,error=daily_rows(value,cal,now)
                day=list(byday)[-1] if byday else None
                if not error and (not day or day!=latest):error='latest_final_session_missing'
                daily=None
                if not error and len(rows)>=6:
                    f=features(rows);f['relative_strength5_pct']=f['return5_pct']-spyf['return5_pct'] if spyf and spy.get('asof')==day else None
                    value['_company_news']=company.get('news',[]) if fresh(company.get('observed_at'),now,172800) else []
                    daily=context(symbol,value,f,instrument,company,[e for e in earnings if e.get('symbol')==symbol],news,account,fills,health,skips.get(symbol),now)
                    daily['reference_session']=day
                    # Same price facts keep their original context. Current follow-ups are separate.
                    prior=read(store/'symbols'/(symbol+'.json'))
                    update_key=digest({k:daily[k] for k in ('source_hashes','scanner_observation','trading_observation')})
                    if ingest and prior.get('update_key')!=update_key:
                        cid=j.context(daily);j.db.execute('INSERT OR REPLACE INTO updates VALUES(?,?,?)',(symbol,now,cid))
                        j.db.execute('INSERT OR IGNORE INTO update_history VALUES(?,?,?)',(symbol,now,cid))
                    save(store/'symbols'/(symbol+'.json'),dict(daily,update_key=update_key))
                    if len(examples)<4:examples.append(daily)
                    nextsession=next((r for r in cal.records.values() if r['open']>now),None)
                    if not nextsession:error='future_entry_calendar_unavailable'
                    else:daily['planned_entry']=nextsession['open']
                minute=read(intraday/'symbols'/(symbol+'.json'));minute_day=minute.get('session');mr=minute.get('bars',[]);intracontext=None
                try:
                    session=cal.records.get(minute_day,{})
                    if not fresh(minute.get('observed_at'),now,300) or not session.get('open',now+1)<=now<session.get('close',0):raise ValueError
                    times=[timestamp(r['t']) for r in mr]
                    if len(times)<30 or times!=list(range(int(session['open']),int(times[-1])+1,60)) or times[-1]+120>now:raise ValueError
                    if now-times[-1]>300:raise ValueError
                    mf=features(mr);minute['_company_news']=value.get('_company_news',[])
                    intracontext=context(symbol,minute,mf,instrument,company,[],news,account,fills,health,skips.get(symbol),now)
                    intracontext.update(reference_session=minute_day,planned_entry=(int(now)//60+1)*60)
                except (ValueError,KeyError,TypeError,OverflowError):pass
                qualified=collections.defaultdict(list)
                for spec in specs:
                    ctx=intracontext if spec['mode']=='intraday' else daily
                    reason=('complete_regular_session_minutes_missing' if spec['mode']=='intraday' else (error or 'insufficient_daily_history')) if not ctx or (spec['mode']=='daily' and error) else None
                    if not reason and ctx['features']['bar_count']<spec['minimum_bars']:reason='insufficient_declared_history'
                    if not reason:reason=eligible(spec,instrument,company,ctx.get('earnings',[]),ctx['reference_session'],now,skips.get(symbol))
                    if not reason and spec['mode']=='intraday' and ctx['planned_entry']+60*max(spec['horizons'])>cal.records[minute_day]['close']:reason='full_intraday_horizon_would_cross_close'
                    if reason:blocked[spec['family']][reason]+=1;continue
                    if not matches(spec['predicate'],ctx['features'],symbol,ctx['reference_session'],skips.get(symbol)):continue
                    qualified[spec['family']].append(spec['variant'])
                    if ingest and new<MAX_FACTS:
                        reference=ctx['reference_session'] if spec['mode']=='daily' else datetime.fromtimestamp(timestamp(mr[-1]['t']),timezone.utc).isoformat()
                        factctx=dict(ctx,family=spec['family'],variant=spec['variant'],definition_id=spec['id'],registered_at=spec['registered_at'],
                                     horizons=spec['horizons'],cost_assumptions=spec['round_trip_costs_pct'])
                        new+=j.add(spec,symbol,reference,now,ctx['planned_entry'],factctx)
                if ingest:
                    j.db.execute('DELETE FROM candidates WHERE symbol=?',(symbol,))
                    for family,variants in qualified.items():
                        ctx=intracontext if family=='daytrade_setups' else daily;f=ctx['features']
                        rank=round(max(0,min(100,50+f['return5_pct']*2+min(f['relative_volume'] or 0,3)*5-(f['atr14_pct'] or 0))),2)
                        j.db.execute('INSERT OR REPLACE INTO candidates VALUES(?,?,?,?,?,?,?,?)',(family,symbol,ctx['reference_session'],now,rank,packed(variants),f['close'],study))
                j.db.execute('INSERT OR REPLACE INTO coverage VALUES(?,?,?)',(symbol,now,error or 'daily_history_ready'))
            j.db.execute("INSERT OR REPLACE INTO state VALUES('cursor',?)",(str((cursor+len(rotating))%max(1,len(universe))),))
            maturity=mature(j,cal,watch,intraday,now);j.db.commit()
            family_rows=[];active_clause=','.join('?' for _ in active_ids)
            for family in FAMILIES:
                counts=j.db.execute('SELECT count(*),count(DISTINCT f.symbol) FROM facts f JOIN definitions d ON d.id=f.definition WHERE json_extract(d.spec,\'$.family\')=? AND d.id IN ('+active_clause+')',[family]+active_ids).fetchone()
                out=j.db.execute('SELECT o.horizon,count(*),avg(json_extract(o.payload,\'$.gross_pct\')) FROM outcomes o JOIN facts f ON f.id=o.fact JOIN definitions d ON d.id=f.definition WHERE json_extract(d.spec,\'$.family\')=? AND d.id IN ('+active_clause+') GROUP BY o.horizon',[family]+active_ids).fetchall()
                family_rows.append({'family':family,'variants':4,'prospective_observations':counts[0],'symbols_observed':counts[1],
                  'matured_outcomes':[{'horizon':r[0],'events':r[1],'gross_model_mean_pct':r[2],'net_mean_by_cost_pct':{str(c):r[2]-c for c in (.1,.25,.5)}} for r in out],
                  'latest_batch_blockers':dict(blocked[family]),'automatic_promotion':False})
            rankings={}
            for family in FAMILIES:
                ref=datetime.fromtimestamp(now,NY).date().isoformat() if family=='daytrade_setups' else latest
                maximum_age=300 if family=='daytrade_setups' else 172800
                rankings[family]=[dict(r,variants=json.loads(r['variants'])) for r in j.db.execute('SELECT symbol,reference,observed,score,variants,price FROM candidates WHERE family=? AND reference=? AND observed>=? AND study=? ORDER BY score DESC,symbol LIMIT 150',(family,ref,now-maximum_age,study))]
            save(store/'rankings.json',{'version':1,'updated_at':now,'families':rankings,'ranking_limit_per_family':150,'execution_enabled':False,'score_note':'Exploratory technical rank: clipped 50 + 2*five-bar return percentage + 5*min(relative volume,3) - ATR percentage. Not a win probability, valuation model, or live score.'})
            report={'version':1,'updated_at':now,'status':'collecting_prospective_research' if ingest else 'new_ingestion_storage_paused',
              'execution_enabled':False,'automatic_promotion':False,'catalog':specs,'study_version':study,'archived_definition_count':j.db.execute('SELECT count(*) FROM definitions').fetchone()[0]-len(specs),'ranking_limit_per_family':150,'ranked_symbols_by_family':{k:len(v) for k,v in rankings.items()},'family_count':len(FAMILIES),'variant_count':len(specs),'common_fields':COMMON_FIELDS,'role_fields':ROLE_FIELDS,
              'coverage':{'supported_universe':len(universe),'research_symbols_seen':j.db.execute('SELECT count(*) FROM coverage').fetchone()[0],
               'rotating_batch_size':batch,'symbols_examined_this_batch':len(symbols),'rotating_cursor':(cursor+len(rotating))%max(1,len(universe)),
               'history_ready':j.db.execute("SELECT count(*) FROM coverage WHERE status='daily_history_ready'").fetchone()[0]},
              'examples':examples,'families':family_rows,'new_observations':new,'maturity':maturity,'storage_bytes':(store/'journal.sqlite3').stat().st_size,'new_ingestion_budget_bytes':MAX_DB,
              'news_observed_at':news.get('updated_at'),'trading_observed_at':account.get('observed_at'),'intraday_collection':read(intraday/'latest.json'),
              'baseline_comparison':'Legacy family CSVs and frozen trial IDs remain separate; broad variants require their own forward evidence.',
              'limitations':['New rules are not validated profitable strategies. Overlapping variants are not independent samples.',
               'No historical publication-time company/news panel is inferred from current snapshots.','Missing cap units, IPO dates, earnings actuals and minute bars block the corresponding families.',
               'Model costs are scenarios, not measured spreads or verified execution.','First observations are immutable; later news/trading updates are separate symbol contexts.']}
            save(store/'latest.json',report)
            pending=[r[0] for r in j.db.execute("SELECT DISTINCT symbol FROM facts f JOIN definitions d ON f.definition=d.id WHERE json_extract(d.spec,'$.mode')='intraday' AND f.observed>? ORDER BY f.observed DESC LIMIT 4",(now-86400,))]
            save(store/'active_intraday.json',{'symbols':pending,'updated_at':now});return report
        finally:j.db.close()

if __name__=='__main__':
    result=run();print(packed({k:result[k] for k in ('status','coverage','new_observations','execution_enabled')}))
