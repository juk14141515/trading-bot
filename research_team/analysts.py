"""Fixed, auditable analysis tasks; no LLM, execution client or parameter writer."""
import math
import statistics
from urllib.parse import urlsplit
from collections import defaultdict
from datetime import datetime, timezone

from .statistics import calendar_from, independent_blocks, split, summary


LIMITATION='Modeled research, not realized returns. Reused review data and overlapping outcomes are not fresh independent validation.'


def result(status, headline, findings=None, metrics=None, hypotheses=None):
    return {'status':status,'headline':headline,'findings':findings or [],'metrics':metrics or {},
            'hypotheses':hypotheses or [],'execution_enabled':False,'automatic_promotion':False}


def data_steward(source, now, previous):
    market=source['market'];issues=list(source['problems'])
    if not source['datasets']:issues.append('No verified market datasets available')
    if market.get('daily_feed')=='iex':issues.append('IEX volume is single-exchange, not market-wide')
    if market.get('quality_failures'):issues.append('Publisher reports data quality failures')
    broad=source.get('broad_market',{})
    if not broad.get('fresh'):issues.append('Expanded-universe summary unavailable or stale')
    completed=[s.get('date') for s in market.get('sessions',[]) if isinstance(s.get('close'),(int,float)) and s['close']+7200<=now.timestamp()]
    if completed and market.get('daily_asof')!=max(completed):issues.append('Daily data has not reached the latest completed publication session')
    issues.extend(('Historical modeling lacks publication-time earnings, fundamentals, news, options and order-book datasets; current background feeds are separate.' if str(v).startswith('No earnings-event, fundamental, news') else str(v)[:250]) for v in market.get('coverage_gaps',[])[:8])
    generated=source['manifest'].get('built_at')
    try:
        age=(now-datetime.fromisoformat(generated.replace('Z','+00:00'))).total_seconds()
        if not 0<=age<=108000:issues.append('Curated events are stale or future-dated')
    except (ValueError,TypeError,AttributeError):issues.append('Curated event observation time unavailable')
    return result('needs_review' if issues else 'completed','Source quality and coverage audit',issues+['Research events require a complete five-session horizon; early stop outcomes alone are excluded to avoid maturity-selection bias.'],
                  {'verified_datasets':len(source['datasets']),'matured_events':len(source['events']),
                   'excluded_rows':source['rejected_events'],'daily_asof':market.get('daily_asof'),
                   'daily_feed':market.get('daily_feed'),'events_built_at':generated,
                   'expanded_universe':broad.get('coverage',{}),'expanded_asof':broad.get('asof')})


def market_analyst(source, now, previous):
    rows=[]
    for symbol,dataset in source['datasets'].items():
        bars=dataset['bars'];closes=[b['close'] for b in bars];last=closes[-1]
        returns=[closes[i]/closes[i-1]-1 for i in range(max(1,len(closes)-20),len(closes))]
        rows.append({'symbol':symbol,'asof':dataset['asof'],'momentum_20d_pct':round((last/closes[-21]-1)*100,3),
                     'above_sma20':last>statistics.mean(closes[-20:]),
                     'volatility_annual_pct':round(statistics.stdev(returns)*math.sqrt(252)*100,2) if len(returns)>1 else None})
    rows.sort(key=lambda r:r['momentum_20d_pct'],reverse=True)
    return result('completed' if rows else 'blocked','Completed-session trend and breadth',
                  ['Descriptive fixed-universe daily analysis; not an intraday forecast.'],
                  {'asof':source['market'].get('daily_asof'),'above_sma20':sum(r['above_sma20'] for r in rows),
                   'covered':len(rows),'relative_strength':rows,
                   'expanded_discovery':source.get('broad_market',{}),
                   'coverage_note':'Verified fixed-universe breadth and rotating broad discovery are separate; missing coverage is not a signal.'})


def setup_scout(source, now, previous):
    setups=[]
    for symbol,dataset in source['datasets'].items():
        bars=dataset['bars'];last=bars[-1];history=bars[-21:-1]
        mean=statistics.mean(b['close'] for b in history)
        high=max(b['high'] for b in history)
        label='breakout_watch' if last['close']>high else 'pullback_watch' if last['close']>mean and abs(last['close']/mean-1)<.02 else None
        if label:setups.append({'symbol':symbol,'setup':label,'asof':dataset['asof'],'reference_close':last['close'],
                                 'hypothesis':'Compare future outcomes against the unchanged benchmark with predeclared costs.'})
    return result('completed' if source['datasets'] else 'blocked','Daily setup hypotheses for review',
                  ['These completed-bar watches are not entry recommendations or current executable prices.'],
                  {'setups':setups,'scanner_candidates_observed':len(source['candidates']),
                   'expanded_horizon_watches':source.get('broad_market',{}).get('tops',{})})


def edge_researcher(source, now, previous):
    groups=defaultdict(list)
    for row in source['events']:groups[(row['family'],row['regime'])].append(row)
    observations=[];hypotheses=[]
    for (family,regime),rows in sorted(groups.items()):
        train,review,boundary=split(rows,calendar_from(source))
        train_stats,review_stats=summary(train),summary(review)
        record={'family':family,'regime':regime,'train':train_stats,'review':review_stats,'review_start':boundary}
        observations.append(record)
        if train_stats['events']>=30 and (train_stats['mean_pct'] or 0)>0:
            hypotheses.append({'family':family,'regime':regime,'minimum_score':None,
                               'question':'Does this predeclared family/regime retain positive modeled net returns on new observations?',
                               'selection':'positive training mean; retrospective review is already exposed'})
    return result('completed' if observations else 'blocked','Setup-family and regime research',
                  [LIMITATION,'All tested groups are retained, including negative results; favorable subgroups are not proof of an edge.'],
                  {'groups':observations,'tests_performed':len(observations)},hypotheses[:20])


def optimizer(source, now, previous):
    groups=defaultdict(list)
    for row in source['events']:groups[row['family']].append(row)
    proposals=[];hypotheses=[]
    for family,rows in sorted(groups.items()):
        train,review,boundary=split(rows,calendar_from(source));trials=[]
        for threshold in (None,50,60,70,80):
            subset=[r for r in train if threshold is None or (r['score'] is not None and r['score']>=threshold)]
            stats=summary(subset)
            trials.append({'minimum_score':threshold,**stats})
        eligible=[t for t in trials if t['events']>=30 and t['sessions']>=20]
        if not eligible:continue
        selected=max(eligible,key=lambda t:(t['mean_pct'],t['events']))
        threshold=selected['minimum_score']
        exposed=[r for r in review if threshold is None or (r['score'] is not None and r['score']>=threshold)]
        stats=summary(exposed)
        proposals.append({'family':family,'trials':trials,'training_choice':selected,'review_start':boundary,'review':stats,
                          'extra_cost_sensitivity_pct':[{'extra_cost_pct':cost,'mean_net_pct':round(stats['mean_pct']-cost,4) if stats['mean_pct'] is not None else None} for cost in (.1,.25,.5)]})
        hypotheses.append({'family':family,'regime':None,'minimum_score':threshold,
                           'question':'Does the training-selected score filter improve net outcomes on observations arriving after registration?',
                           'selection':'coarse training-only score search; no deployed parameter changed'})
    return result('completed' if proposals else 'blocked','Training-only parameter proposals',
                  [LIMITATION,'This is score-filter sensitivity research, not a replay or optimization of the complete deployed router.'],
                  {'proposals':proposals,'thresholds_tested_per_family':5},hypotheses)


def validator(source, now, previous):
    reports=[];groups=defaultdict(list)
    for row in source['events']:groups[row['family']].append(row)
    calendar=calendar_from(source)
    for family,rows in sorted(groups.items()):
        train,review,boundary=split(rows,calendar)
        stats=summary(review);blocks=independent_blocks(review,calendar);flags=[]
        if stats['events']<60 or len(blocks)<25:flags.append('Insufficient review events or five-session blocks')
        if (stats['mean_pct'] or 0)<=0:flags.append('Nonpositive modeled review mean')
        if stats['profit_factor'] is None or stats['profit_factor']<1.2:flags.append('Profit factor below research screen')
        if stats['symbols']<5:flags.append('Concentrated symbol sample')
        if not calendar:flags.append('Exchange calendar unavailable; purge uses observed event sessions only')
        flags.append('Retrospective data already exposed; genuinely new forward evidence still required')
        reports.append({'family':family,'review':stats,'review_start':boundary,'five_session_blocks':len(blocks),
                        'assessment':'not_approved','concerns':flags})
    return result('needs_review' if reports else 'blocked','Independent evidence challenge',
                  [LIMITATION,'An independent role is a separate check, not independent historical data or a second AI model.'],
                  {'families':reports,'live_promotions':0})


def trader_intelligence(source, now, previous):
    sec=source['sec'];managers=sec.get('managers',[])
    return result('completed' if managers else 'blocked','Institutional discovery and disclosed holdings',
                  ['SEC filer identity verifies a disclosure source, not skill or profitability.',
                   '13F positions are delayed quarterly long holdings; shorts, cash and full strategy returns are not established.',
                   'Managers remain performance-unverified until independent track-record evidence is supplied.'],
                  {'collector_status':sec.get('status','awaiting_collector'),'last_success':sec.get('last_success'),
                   'discovered':sec.get('discovered',0),'managers':managers[:50],'errors':sec.get('errors',[])[:8]})


def bot_observer(source, now, previous):
    health=source['health'];issues=[]
    age=now.timestamp()-health.get('at',0) if isinstance(health.get('at'),(int,float)) else None
    if age is None or not 0<=age<=120:issues.append('Live health report stale or unavailable')
    if health.get('level')=='RED':issues.append('Live health reports RED')
    if health.get('protected') is False:issues.append('Live health reports missing position protection')
    blockers=[r.get('name','Unknown check') for r in health.get('rows',[]) if r.get('hard_red')]
    account=source.get('account',{})
    if account.get('broker_ok') is False:issues.append('Existing account-observer report unavailable; live broker connectivity is not inferred')
    if account.get('failure_code')=='ACCOUNT_AUTH_REJECTED':issues.append('The dedicated account-observer credentials were rejected. Replace them through the private server configuration; do not copy execution credentials into research workers.')
    if account.get('research_block'):issues.append('Entry gate active: '+str(account['research_block'])[:300])
    return result('needs_review' if issues or blockers else 'completed','Read-only bot operations review',
                  issues+blockers+['Paper entry holds and intentionally muted paper notifications are retained.'],
                  {'health_level':health.get('level'),'engine_state':health.get('state'),
                   'health_age_seconds':round(age) if age is not None else None,
                   'positions':health.get('positions'),'protected':health.get('protected'),
                   'paper_healthy':source['operations'].get('healthy'),
                   'paper_alerts_paused':source.get('paper_notifications',{}).get('paused')})


def financial_planning(source,now,previous):
    account=source.get('account',{});equity=account.get('equity');cash=account.get('cash')
    return result('needs_review' if account.get('broker_ok') else 'blocked','Liquidity and financial planning review',
                  ['Planning profile is incomplete: investment horizon, emergency reserves, income needs and loss capacity are not provided.',
                   'This role observes the trading account; it cannot determine the suitability of investing personal savings.',
                   'No allocation, withdrawal, deposit or risk-setting change is applied.'],
                  {'observed_at':account.get('observed_at'),'source':account.get('source'),'account_equity':equity,'account_cash':cash,
                   'planning_profile':'needs_owner_input','current_engine_limits':account.get('limits',[])})


def portfolio_risk(source,now,previous):
    from .inputs import numeric
    account=source.get('account',{});equity=numeric(account.get('equity'));positions=account.get('positions') or []
    available=account.get('broker_ok') and account.get('positions_known') is True
    known=[dict(p,value=numeric(p.get('market_value',p.get('value')))) for p in positions if numeric(p.get('market_value',p.get('value'))) is not None]
    gross=sum(abs(float(p['value'])) for p in known)
    findings=[]
    if len(known)!=len(positions):findings.append('Some position valuations are missing')
    if not available:findings.append('Current positions are unknown because the account observer is unavailable; this is not evidence of an empty account.')
    elif not positions:findings.append('No positions observed; live stop placement has not been exercised by this sample')
    return result('completed' if available else 'blocked','Exposure and concentration review',findings,
                  {'positions':len(positions) if available else None,'health_reported_positions':account.get('health_reported_positions'),
                   'gross_value':gross if available else None,
                   'gross_equity_pct':round(gross/equity*100,3) if equity and available else None,
                   'largest_position_pct':round(max((abs(float(p['value'])) for p in known),default=0)/equity*100,3) if equity and available else None,
                   'position_protection_reported':source['health'].get('protected')})


def execution_quality(source,now,previous):
    observed=source.get('fill_observations',{})
    if observed.get('status')=='available' and 0<=now.timestamp()-observed.get('observed_at',0)<=180:
        count=observed.get('recorded_fills',0)
        return result('needs_review','Observed live-fill ledger coverage',
                      ['Confirmed recorded terminal-order fills are separate from paper research. Open partial orders, fees and full broker reconciliation remain outside this input.',
                       'No recorded fills in this snapshot; no execution performance is established.' if not count else 'Observed fills do not establish profitable performance.'],
                      {'recorded_fills':count,'source':observed.get('source'),'coverage':observed.get('coverage')})
    fills=source.get('account',{}).get('fills')
    if not isinstance(fills,dict):
        if source.get('live_export_available'):
            count=len(source.get('live_fills',[]))
            slips=[r['entry_slip_bps'] for r in source.get('live_fills',[]) if r.get('entry_slip_bps') is not None]
            return result('needs_review','Closed-trade export and execution evidence',
                          ['The existing closed-trade export provides planned-versus-filled entry slippage when available. Open trades, order latency and broker fees are not exposed to this role.',
                           'No closed trades means there is no completed execution sample to evaluate.' if not count else 'Exported returns do not establish measured execution costs.'],
                          {'input_available':True,'matched_closed_trades':count,'avg_closed_trade_entry_slippage_bps':statistics.mean(slips) if slips else None,'source':'existing_live_fills_export'})
        return result('blocked','Execution-quality report unavailable',
                      ['Missing fill telemetry does not establish zero fills or successful execution.'],{'input_available':False})
    count=fills.get('fills',0)
    return result('completed' if count else 'needs_review','Observed execution and cost evidence',
                  ['No real fills observed; execution, slippage and bracket behavior remain untested.' if not count else 'Realized fills and modeled research are tracked separately; small samples remain inconclusive.'],
                  {key:fills.get(key) for key in ('fills','closed_trades','avg_entry_slippage_bps','latency_s','pnl','win_rate','last_error','sample_note')})


def catalyst_analyst(source,now,previous):
    news=source.get('news',{});fresh=[];stale=0;invalid=0
    for row in news.get('news',[])[:100]:
        if not isinstance(row,dict):invalid+=1;continue
        timestamp=row.get('datetime')
        try:
            age=now.timestamp()-float(timestamp);url=urlsplit(row.get('url',''))
            if url.scheme!='https' or not url.hostname or url.username:raise ValueError('Invalid source URL')
            if not 0<=age<=172800:stale+=1;continue
        except (ValueError,TypeError):invalid+=1;continue
        fresh.append({'headline':str(row.get('headline',''))[:240],'source':str(row.get('source',''))[:80],
                      'url':row.get('url'),'published_at':timestamp,'age_hours':round(age/3600,2)})
    return result('completed' if fresh else 'blocked','News and catalyst provenance review',
                  ['News freshness is judged from the actual headline timestamp, not a rewritten report timestamp.',
                   'No fresh news means no claimed current catalyst; this worker does not infer earnings dates from prices.'],
                  {'fresh_headlines':fresh[:15],'stale_headlines_excluded':stale,'invalid_headlines_excluded':invalid,
                   'source_updated_at':news.get('updated_at'),'source_collection_status':news.get('sources',[]),
                   'valuation_coverage':source.get('valuation',{}),
                   'valuation_note':'Current vendor metrics are not intrinsic valuations or point-in-time historical backtests.'})


def security_analyst(source,now,previous):
    from .contracts import run
    report=source.get('security',{});checks=report.get('checks',{});failures=[]
    age=now.timestamp()-report.get('checked_at',0)
    if not 0<=age<=300:failures.append('Security-watch observations are stale or unavailable')
    failures.extend('Security-watch check failed: '+name.replace('_',' ') for name,value in checks.items() if value is False)
    contracts=run()
    failures.extend(c['check'] for c in contracts if not c['passed'])
    return result('needs_review' if failures else 'completed','Defensive security and isolation checks',
                  failures+['Existing security-watch findings require verification; an inventory change alone does not establish compromise.',
                            'These bounded offline checks are not a full penetration test. SSH, firewall and live controls are not automatically rewritten.'],
                  {'source_age_seconds':round(age),'reported_checks':checks,'journal_observation_error':report.get('journal_error'),'offline_contracts':contracts})


def qa_tester(source,now,previous):
    from .contracts import run
    checks=run()
    return result('completed' if all(c['passed'] for c in checks) else 'needs_review','Continuous offline regression checks',
                  ['Synthetic QA fixtures are isolated from the research evidence ledger and never generate orders.'],
                  {'checks':checks,'passed':sum(c['passed'] for c in checks),'total':len(checks),'network_requests':0})


def engineering(source, now, previous):
    issues=[]
    for role,record in previous.items():
        if role=='engineering':continue
        if record.get('status') in ('failed','blocked','needs_review'):
            issues.append({'component':role,'observation':record.get('headline'),'reproduce':'Inspect the linked role result and its source revision.',
                           'proposal':'Repair or reconnect the input, rerun the isolated worker and verify source freshness.',
                           'deployment':'review_required','automatic_live_change':False})
    issues.extend({'component':'data_input','observation':problem,'proposal':'Verify publisher/source identity before rerunning dependent research.',
                   'deployment':'review_required','automatic_live_change':False} for problem in source['problems'][:10])
    return result('needs_review' if issues else 'completed','Engineering issue triage and repair proposals',
                  ['Expired research leases are automatically retried by the queue. Arbitrary production code is never rewritten by these analytical workers.'],
                  {'issues':issues[:30],'repairs_applied_to_live':0})


def research_lead(source, now, previous):
    priorities=[]
    for name in ('data_steward','bot_observer','security_analyst','qa_tester','validator','financial_planning','catalyst_analyst','trader_intelligence','engineering'):
        record=previous.get(name,{})
        if record.get('status') in ('blocked','needs_review','failed'):
            priorities.append({'role':name,'task':record.get('headline'),'status':record['status']})
    return result('completed','Research priorities and next experiments',
                  ['Review data/operational failures first, then frozen experiments on new observations.',
                   'No result grants permission to loosen live risk settings or start trading.'],
                  {'priorities':priorities,'matured_events':len(source['events']),'engine':'reproducible_analytical_workers','paid_model_calls':0,
                   'learning_review':{key:source.get('learning',{}).get(key) for key in ('generated_at','revision','actual','opportunities','lessons','cap_exception')}})


ROLES={name:globals()[name] for name in ('data_steward','market_analyst','setup_scout','edge_researcher','optimizer','validator','trader_intelligence','bot_observer','financial_planning','portfolio_risk','execution_quality','catalyst_analyst','security_analyst','qa_tester','engineering','research_lead')}
