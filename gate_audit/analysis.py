import ast
from collections import Counter,defaultdict
from datetime import datetime,timezone
from decimal import Decimal,ROUND_DOWN
import hashlib
import json
import math
from pathlib import Path
import statistics

D=Decimal


def number(value):
    try:
        value=float(value)
        return value if math.isfinite(value) else None
    except (ValueError,TypeError,OverflowError):return None


def load_limits(source):
    """Read Decimal literals without importing or executing deployed code."""
    tree=ast.parse(source)
    node=next(n.value for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='LIMITS' for t in n.targets))
    if not isinstance(node,ast.Dict):raise ValueError('Unsupported limits schema')
    result={}
    for key,value in zip(node.keys,node.values):
        if isinstance(value,ast.Call) and isinstance(value.func,ast.Name) and value.func.id=='D' and len(value.args)==1 and not value.keywords:
            parsed=D(ast.literal_eval(value.args[0]))
        else:parsed=ast.literal_eval(value)
        result[ast.literal_eval(key)]=parsed
    return result


def verify_snapshot(root):
    root=Path(root);metadata=json.loads((root/'snapshot.json').read_text())
    for name,row in metadata['files'].items():
        path=root/name
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):raise ValueError('Unsafe snapshot path')
        data=path.read_bytes()
        if len(data)!=row['size'] or hashlib.sha256(data).hexdigest()!=row['sha256']:raise ValueError('Snapshot content changed: '+name)
    return metadata


def t_stat(values):
    if len(values)<3:return 0.0
    sd=statistics.stdev(values)
    return statistics.mean(values)/(sd/math.sqrt(len(values))) if sd else 0.0


def legacy_summary(rows,frozen_boundary=None):
    ordered=sorted(rows,key=lambda r:(r['ts_utc'],r['session'],r['symbol'],r['family'],float(r['bracket_5d'])))
    cut=int(len(ordered)*.6);train,hold=ordered[:cut],ordered[cut:]
    if frozen_boundary is not None:
        key=lambda r:(r['ts_utc'],r['session'],r['symbol'],r['family'],float(r['bracket_5d']))
        train=[r for r in ordered if key(r)<frozen_boundary];hold=[r for r in ordered if key(r)>=frozen_boundary]
    sessions=defaultdict(list)
    for row in hold:sessions[row['session']].append(float(row['bracket_5d']))
    values=[float(row['bracket_5d']) for row in hold]
    mean=round(statistics.mean(values),3) if values else None
    t=round(t_stat([statistics.mean(v) for _,v in sorted(sessions.items())]),2)
    return {'events':len(rows),'holdout_events':len(hold),'holdout_sessions':len(sessions),
            'holdout_mean_pct':mean,'holdout_t_by_session':t,
            'shared_split_sessions':sorted({r['session'] for r in train}&set(sessions)),
            'negative_recent_screen_triggers':len(hold)>=60 and t<=-2.5 and mean is not None and mean<0,
            'method':('fixed original deployed boundary' if frozen_boundary else 'deployed row-sorted 60/40 diagnostic')+'; already exposed data; no promotion approval'}


def purged_summary(rows,calendar):
    dates=sorted({r['session'] for r in rows})
    if len(dates)<10:return {'status':'insufficient_sessions','events':len(rows)}
    boundary=dates[int(len(dates)*.6)];index={d:i for i,d in enumerate(calendar)}
    if boundary not in index:return {'status':'calendar_unavailable'}
    purge=set(calendar[max(0,index[boundary]-5):index[boundary]])
    train=[r for r in rows if r['session']<boundary and r['session'] not in purge]
    review=[r for r in rows if r['session']>=boundary]
    by_session=defaultdict(list)
    for row in review:by_session[row['session']].append(float(row['bracket_5d']))
    # Fixed nonoverlapping calendar blocks provide a dependence sensitivity check,
    # not a claim that independence or calibrated statistical significance is established.
    blocks=defaultdict(list)
    for day,values in by_session.items():blocks[index[day]//5].append(statistics.mean(values))
    means=[statistics.mean(v) for _,v in sorted(blocks.items())]
    return {'status':'retrospective_review_only','train_events':len(train),'review_events':len(review),
            'review_start':boundary,'purged_calendar_sessions':sorted(purge),'review_sessions':len(by_session),
            'review_event_mean_pct':round(statistics.mean(float(r['bracket_5d']) for r in review),4),
            'five_session_blocks':len(means),'block_mean_pct':round(statistics.mean(means),4),
            'block_t_sensitivity':round(t_stat(means),3),
            'limitation':'Five-session blocks reduce overlap within blocks; adjacent block boundaries can still share outcome information. Not an independent holdout.'}


def completed_horizon(row,calendar,last_complete):
    try:index=calendar.index(row['session']);horizon=calendar[index+1:index+6]
    except ValueError:return False
    return len(horizon)==5 and horizon[-1]<=last_complete and number(row.get('ret_5d')) is not None


def reference_outcome(entry,bars,cost=.1):
    """Five-day daily-bar proxy with gap exits before ambiguous intraday touches."""
    if len(bars)!=5:return None
    stop,take=entry*.94,entry*1.12
    for bar in bars:
        if bar['o']<=stop:return (bar['o']/entry-1)*100-cost,'stop_gap'
        if bar['o']>=take:return (bar['o']/entry-1)*100-cost,'target_gap'
        if bar['l']<=stop:return -6-cost,'stop'
        if bar['h']>=take:return 12-cost,'target'
    return (bars[-1]['c']/entry-1)*100-cost,'time5'


def sizing_example(price,limits,equity='500',cash='500',ticket='25'):
    price,equity,cash,ticket=map(D,map(str,(price,equity,cash,ticket)))
    if not all(v.is_finite() and v>0 for v in (price,equity,cash,ticket)):raise ValueError('Finite positive sizing inputs required')
    scale=D('.5');stop=(price*(1-limits['stop_loss_pct'])).quantize(D('.01'),rounding=ROUND_DOWN)
    risk=price-stop
    if risk<=0:raise ValueError('Invalid stop distance')
    risk_budget=equity*limits['risk_per_trade_pct']*scale
    cap=equity*limits['max_position_pct']*scale
    max_qty=min(risk_budget/risk,cap/price,equity*limits['max_gross_pct']/price,cash/price)
    whole=int(max_qty)
    fractional=(ticket/price).quantize(D('.000000001'),rounding=ROUND_DOWN)
    return {'reference_price':str(price),'current_ramp_scale':str(scale),'position_cap_dollars':str(cap),
            'planned_risk_budget_dollars':str(risk_budget),'whole_share_quantity':whole,
            'whole_share_usable':whole>=1 and whole*price>=limits['min_order_dollars'],
            'hypothetical_ticket_dollars':str(ticket),'estimated_fractional_quantity':str(fractional),
            'estimated_planned_stop_loss_dollars':str((fractional*risk).quantize(D('.0001'))),
            'within_current_budget':ticket>=limits['min_order_dollars'] and ticket<=cap and ticket<=cash and fractional<=max_qty,
            'fractionable_asset_verified':False,'bracket_support_verified':False,'execution_enabled':False,
            'note':'Reference-price arithmetic only; planned stop loss excludes gap risk, fees and actual fill differences. Existing minimum is unchanged.'}


def audit(snapshot):
    import csv
    import sqlite3
    root=Path(snapshot);metadata=verify_snapshot(root);now=metadata['captured_at']
    rows=list(csv.DictReader((root/'live/data/research/events.csv').open()))
    code=root/'live/ponder_live';limits=load_limits((code/'config.py').read_text())
    bars={p.stem:{row['d']:row for row in json.loads(p.read_text())['bars']} for p in (root/'live/data/research/bars').glob('*.json')}
    calendar=sorted(bars.get('SPY',{}))
    market_path=root/'external/market-manifest.json'
    if market_path.exists():last_complete=json.loads(market_path.read_text())['daily_asof']
    else:
        from zoneinfo import ZoneInfo
        day=datetime.fromtimestamp(now,ZoneInfo('America/New_York')).date().isoformat()
        last_complete=max((d for d in calendar if d<day),default='')
    invalid=0;accepted=[]
    for row in rows:
        if row['valid']!='1' or row['family'] not in ('shadow_setups','near_miss_signals') or not row['bracket_5d']:continue
        if number(row['bracket_5d']) is None:invalid+=1;continue
        accepted.append(row)
    mature=[r for r in accepted if number(r['ret_5d']) is not None]
    complete=[r for r in mature if completed_horizon(r,calendar,last_complete)]
    ordered=sorted((r['ts_utc'],r['session'],r['symbol'],r['family'],float(r['bracket_5d'])) for r in accepted)
    fixed_boundary=ordered[int(len(ordered)*.6)] if ordered else None
    intraday=[r for r in complete if r['in_session']=='1']
    changes=[]
    for row in complete:
        index=calendar.index(row['session']);days=calendar[index+1:index+6];symbol_bars=bars.get(row['symbol'],{})
        if any(d not in symbol_bars for d in days):continue
        corrected=reference_outcome(float(row['entry_price']),[symbol_bars[d] for d in days])
        if corrected and abs(corrected[0]-float(row['bracket_5d']))>.0002:
            changes.append({'event_id':row['event_id'],'stored_pct':float(row['bracket_5d']),'reference_pct':round(corrected[0],4),'exit':corrected[1]})
    raw=list(csv.DictReader((root/'server/research_data/shadow_setups.csv').open()))
    missing_fields=[key for key in ('entry_score','entry_zone','final_score') if not raw or key not in raw[0]]
    regime=json.loads((root/'server/static/research/market_regime_filter_latest.json').read_text())
    score=float(regime.get('regime_score',45));bump=4 if score<55 else 0
    age=now-metadata['files']['server/static/research/market_regime_filter_latest.json']['original_mtime']
    utc=datetime.fromtimestamp(now,timezone.utc)
    if age>21600 and utc.weekday()<5 and 13<=utc.hour<22:score=45;bump=4
    health=json.loads((root/'live/data/health.json').read_text());risk=json.loads((root/'live/data/risk.json').read_text())
    with sqlite3.connect('file:'+str(root/'fills.sqlite3')+'?mode=ro',uri=True) as db:
        fills_count=db.execute('SELECT count(*) FROM fills').fetchone()[0]
    if health.get('level')=='YELLOW':bump+=limits['yellow_bump']
    floors={'final_score':limits['min_final_score']+bump,'entry_score':limits['min_entry_score']+bump}
    candidates=json.loads((root/'server/top_10_candidates_v2.json').read_text());sizing=[]
    for row in candidates:
        if not (isinstance(row,dict) and number(row.get('final_score')) is not None and number(row.get('entry_score')) is not None):continue
        if 'Entry Zone' not in str(row.get('entry_zone','')) or row['final_score']<floors['final_score'] or row['entry_score']<floors['entry_score']:continue
        sizing.append({'symbol':row['symbol'],'examples':[sizing_example(row['price'],limits,health['equity'],risk['last_cash'],ticket=t) for t in ('5','10','25','50')] if fills_count==0 else [],'ramp_inference_supported':fills_count==0})
    source_age=now-metadata['files']['server/top_10_candidates_v2.json']['original_mtime']
    return {'version':1,'snapshot':root.name,'as_of':now,'git_head':metadata['git_head'],'live_settings_changed':False,
            'execution_enabled':False,'last_completed_session':last_complete,
            'sample_counts':{'all_curated':len(rows),'deployed_accepted':len(accepted),'nonfinite_outcomes':invalid,
                'missing_full_horizon_value':len(accepted)-len(mature),'horizon_uses_uncompleted_session':len(mature)-len(complete),
                'out_of_session_deployed':sum(r['in_session']!='1' for r in accepted)},
            'comparisons':{'deployed':legacy_summary(accepted),'ret5d_present':legacy_summary(mature),
                           'completed_sessions_only':legacy_summary(complete),'completed_fixed_original_boundary':legacy_summary(complete,fixed_boundary),
                           'completed_intraday':legacy_summary(intraday),
                           'completed_intraday_purged':purged_summary(intraday,calendar)},
            'gap_priority_reference':{'changed_outcomes':len(changes),'examples':changes[:10],'scope':'Diagnostic daily-bar proxy; still excludes signal-day path and imposes a research-only five-session time exit.'},
            'parity_gaps':[{'id':'historical_entry_fields','detail':'Historical shadow rows lack '+', '.join(missing_fields)+'. Exact live selection cannot be reconstructed.'},
                {'id':'signal_day_path','detail':'Daily outcome evaluation starts next session; live brackets can execute on signal day. Daily bars cannot establish post-signal ordering.'},
                {'id':'five_day_exit','detail':'Research/replay imposes a five-session time exit; the deployed engine has no matching five-session exit rule.'},
                {'id':'size_ramp','detail':'Live uses half risk and half position cap before ten closed trades; replay does not call the live ramp.'},
                {'id':'overlap','detail':'Deployed row-level 60/40 boundary can share a session and lacks a five-session purge. Daily session means still have overlapping future outcomes.'},
                {'id':'single_score','detail':'Curated score is a shadow logger score; treating it as both live scores is unsupported.'},
                {'id':'data_provenance','detail':'Curator may fall back from SIP to IEX without recording the selected feed; split-adjusted history and raw signal prices need point-in-time corporate-action checks.'},
                {'id':'daily_bar_finality','detail':'The bar cache can contain today’s incomplete daily bar. ret_5d presence alone is not proof of a completed horizon.'}],
            'scanner_funnel':{'reference_only':True,'source_age_seconds':round(source_age),'fresh_by_live_rule':-5<=source_age<=limits['signal_max_age_s'],
                'effective_floors':floors,'recorded_candidates':len(candidates),'score_zone_pass':len(sizing),
                'whole_share_affordable':sum(bool(row['examples']) and row['examples'][0]['whole_share_usable'] for row in sizing) if fills_count==0 else None,
                'captured_fill_rows':fills_count,'ramp_assumption':'Verified zero fill rows: initial half-size ramp' if fills_count==0 else 'Requires matched closed-trade reconciliation',
                'gate_bypassed_for_diagnostic':True,'remaining_unverified':['asset tradability/fractionability','fresh executable quote and drift','broker orders and protections','all current entry gates']},
            'fractional_examples':sizing,'fractional_readiness':{'current_engine':'whole_shares_only','enabling_live_fractionals':False,
                'blocking_work':['Broker confirmation of fractional bracket/OCO behavior','DAY-only fractional protection across sessions','Decimal quantities throughout intents, fills and reconciliation','Partial fills, exit races, outage recovery and exact remaining-quantity protection'],
                'sources':['https://docs.alpaca.markets/us/docs/fractional-trading','https://docs.alpaca.markets/us/docs/orders-at-alpaca']},
            'conclusion':'Gate/data/replay are not an exact representation of deployed trading. Diagnostic corrections do not approve trading or justify overriding the current block.'}
