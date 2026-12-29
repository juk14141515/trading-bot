import math
import statistics
from collections import defaultdict


def summary(rows):
    values=[r['net_pct'] for r in rows];by_session=defaultdict(list)
    for row in rows:by_session[row['session']].append(row['net_pct'])
    clusters=[statistics.mean(v) for _,v in sorted(by_session.items())]
    deviation=statistics.stdev(clusters) if len(clusters)>1 else 0
    losses=-sum(v for v in values if v<0);gains=sum(v for v in values if v>0)
    return {'events':len(rows),'sessions':len(clusters),'mean_pct':round(statistics.mean(values),4) if values else None,
            'win_rate':round(sum(v>0 for v in values)/len(values),4) if values else None,
            'profit_factor':round(gains/losses,4) if losses else None,
            'session_t':round(statistics.mean(clusters)/(deviation/math.sqrt(len(clusters))),3) if deviation else None,
            'symbols':len({r['symbol'] for r in rows})}


def split(rows, calendar=None):
    sessions=sorted({r['session'] for r in rows})
    if len(sessions)<10:return [],[],None
    boundary=sessions[int(len(sessions)*.6)]
    # Purge the five exchange sessions before the review start, not five events.
    all_sessions=sorted(set(calendar or sessions)|set(sessions))
    cut=all_sessions.index(boundary);purged=set(all_sessions[max(0,cut-5):cut])
    return ([r for r in rows if r['session']<boundary and r['session'] not in purged],
            [r for r in rows if r['session']>=boundary],boundary)


def independent_blocks(rows, calendar=None):
    sessions=sorted(set(calendar or [r['session'] for r in rows]))
    positions={s:i for i,s in enumerate(sessions)};blocks=defaultdict(list)
    for row in rows:
        if row['session'] in positions:blocks[positions[row['session']]//5].append(row['net_pct'])
    return [statistics.mean(v) for _,v in sorted(blocks.items())]


def calendar_from(source):
    return source.get('calendar_sessions') or [r['timestamp'][:10] for r in source['datasets'].get('SPY',{}).get('bars',[])]
