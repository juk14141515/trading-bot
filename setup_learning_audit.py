"""Chronological setup-family audit of existing local shadow/paper evidence.

No market downloads, broker client or strategy writer. Historical results are
retrospective daily proxies; family names do not verify earnings/news catalysts.
"""
import collections,csv,hashlib,io,json,math
from datetime import datetime,timezone
from pathlib import Path
import market_review as review
from research_team.statistics import split,summary,independent_blocks


def numeric(value):
    try:
        result=float(value)
        return result if math.isfinite(result) else None
    except (ValueError,TypeError,OverflowError):return None


def paper_journal(path):
    path=Path(path)
    if not path.is_file() or path.is_symlink() or path.stat().st_size>5_000_000:return {'status':'unavailable'}
    with path.open('rb') as stream:raw=stream.read(5_000_001)
    if len(raw)>5_000_000:return {'status':'withheld_size_limit'}
    with io.StringIO(raw.decode('utf-8-sig')) as stream:
        rows=[]
        for i,row in enumerate(csv.DictReader(stream)):
            if i>=50000:return {'status':'withheld_row_limit'}
            rows.append(row)
    groups=collections.defaultdict(list);sell_ids=set();duplicates=0
    buys={row.get('trade_id'):row for row in rows if row.get('side','').lower()=='buy' and row.get('trade_id')}
    linked=0;quantity_differences=0;entry_labels=collections.Counter()
    for row in rows:
        if row.get('side','').lower()!='sell':continue
        identity=row.get('trade_id') or ''
        if identity and identity in sell_ids:duplicates+=1;continue
        sell_ids.add(identity)
        entry=buys.get(identity)
        if entry and entry.get('symbol')==row.get('symbol'):
            linked+=1;entry_labels[entry.get('setup') or entry.get('strategy') or 'unknown']+=1
            if numeric(entry.get('qty'))!=numeric(row.get('qty')):quantity_differences+=1
        value=numeric(row.get('pnl'));ret=numeric(row.get('pnl_pct'))
        if value is None:continue
        groups[row.get('setup') or row.get('strategy') or 'unknown'].append((value,ret))
    result=[]
    for family,values in sorted(groups.items()):
        positives=sum(v>0 for v,_ in values);negatives=sum(v<0 for v,_ in values)
        result.append({'journal_label':family,'reported_sell_records':len(values),'reported_wins':positives,'reported_losses':negatives,
                       'reported_win_rate':positives/len(values),'reported_pnl':round(sum(v for v,_ in values),4),
                       'scope':'Journal-reported exit figures, not independently reconciled broker realized returns.'})
    return {'status':'available','source_sha256':hashlib.sha256(raw).hexdigest(),'rows':len(rows),
            'first_timestamp':min((r.get('timestamp','') for r in rows),default=None),'last_timestamp':max((r.get('timestamp','') for r in rows),default=None),
            'sides':dict(collections.Counter(r.get('side','unknown') for r in rows)),'duplicate_sell_ids_excluded':duplicates,'groups':result,
            'sell_records_with_entry_id_link':linked,'linked_quantity_differences':quantity_differences,'linked_entry_labels':dict(entry_labels),
            'limitations':['Local journal, not a broker-confirmed execution ledger.','Timestamps may lack timezone; fees and cash flows are not reconciled.','Best-effort trade IDs and entry links cannot establish portfolio or tax accounting.','Different paired quantities can represent partial exits or incomplete prior inventory; they are not assumed completed round trips.','Reported P/L groups use exit-record labels, which can differ from entry setup labels.']}


def family_window(rows,calendar):
    train,test,boundary=split(rows,calendar)
    out={'events':len(rows),'sessions':len({r['session'] for r in rows}),'train':summary(train),'review':summary(test),
         'review_start':boundary,'review_five_session_blocks':len(independent_blocks(test,calendar))}
    costs=[]
    for cost in (.1,.25,.5):
        adjusted=[dict(r,net_pct=r['net_pct']-(cost-.1)) for r in test]
        costs.append({'round_trip_cost_pct':cost,**summary(adjusted)})
    out['review_cost_sensitivity']=costs
    stats=out['review'];sample=stats['events']>=60 and stats['sessions']>=25 and stats['symbols']>=5 and out['review_five_session_blocks']>=25
    positive=stats['mean_pct'] is not None and stats['mean_pct']>0 and stats['profit_factor'] is not None and stats['profit_factor']>=1.2
    out['assessment']='retrospective_candidate_needs_fresh_validation' if sample and positive else 'weak_or_insufficient_retrospective_evidence'
    out['deployment_approved']=False
    return out


def analyse(home=review.HOME,root=review.ROOT,now=None):
    now=__import__('time').time() if now is None else now
    cal=review.calendar(home,now);path=Path(home)/'data/research/events.csv'
    if path.is_symlink() or path.stat().st_size>32_000_000:raise ValueError('Event input exceeds audit bounds')
    with path.open('rb') as stream:raw=stream.read(32_000_001)
    if len(raw)>32_000_000:raise ValueError('Event input exceeds audit bounds')
    by_family=collections.defaultdict(list);excluded=collections.Counter();seen=set();source_count=0;family_source=collections.Counter()
    with io.StringIO(raw.decode('utf-8-sig')) as stream:
        for i,row in enumerate(csv.DictReader(stream)):
            if i>=100000:raise ValueError('Event audit row limit')
            source_count+=1;family_source[row.get("family","unknown")]+=1
            by_family.setdefault(row.get("family","unknown"),[])
            if not cal.accepts(row):excluded['invalid_unattested_or_pending']+=1;continue
            try:
                entered=datetime.fromisoformat(row['ts_utc'].replace('Z','+00:00'))
                if entered.tzinfo is None or entered.timestamp()>now:raise ValueError
            except (KeyError,ValueError,TypeError):excluded['invalid_or_future_entry_time']+=1;continue
            family=row.get('family','unknown');identity=(family,row.get('event_id'),row.get('session'))
            if identity in seen:excluded['duplicate_within_family']+=1;continue
            seen.add(identity)
            by_family[family].append({'id':row['event_id'],'session':row['session'],'symbol':row['symbol'],
                                      'net_pct':float(row['bracket_5d']),'score':numeric(row.get('score'))})
    families=[]
    for family,rows in sorted(by_family.items()):
        rows.sort(key=lambda r:(r['session'],r['symbol'],r['id']))
        periods={}
        for year in (2025,2026):
            subset=[r for r in rows if f'{year}-06-01'<=r['session']<=f'{year}-08-31']
            periods[f'summer_{year}']=family_window(subset,cal.sessions)
        families.append({'family':family,'full_history':family_window(rows,cal.sessions),'summer':periods})
    return {'version':1,'generated_at':now,'source_sha256':hashlib.sha256(raw).hexdigest(),'calendar_digest':cal.digest,
            'completed_through':cal.completed_through(),'source_rows':source_count,'accepted_matured_rows':sum(len(v) for v in by_family.values()),
            'excluded':dict(excluded),'family_source_counts':dict(family_source),'families':families,'paper':paper_journal(Path(root)/'trade_history.csv'),
            'method':{'split':'60% of observed entry sessions train; remainder exposed retrospective review; five actual exchange sessions purged before boundary.',
                      'baseline_round_trip_cost_pct':.1,'sensitivity_costs_pct':[.1,.25,.5],
                      'definition':'6% stop / 12% target daily proxy through a fully mature five-session horizon; not a replay of the expanded live scanner.',
                      'confidence':'Session t statistics are descriptive heuristics, not independent-observation significance or calibrated win probabilities.'},
            'limitations':['Reused review history is already exposed; no result authorizes live promotion.','Multiple symbols and overlapping five-session outcomes are correlated.',
                           'Historical publication-time news, fundamentals, quotes and exact intraday entry gates are unavailable.','Family labels do not independently verify an earnings or medical catalyst.',
                           'Adjusted history may include revisions; original summer observation vintages are not independently pinned.','Paper journal figures are not live-account performance or tax results.'],
            'execution_enabled':False,'automatic_live_changes':False}
