"""Research rotation recommendations from source-matched reports; no execution path."""
import json,time
from datetime import datetime
from pathlib import Path


def review(audit,team,home,now=None):
    now=time.time() if now is None else now
    path=Path(home)/'data/research/promotion.json'
    try:
        if path.is_symlink() or path.stat().st_size>200_000:raise ValueError('Invalid report')
        formal=json.loads(path.read_text());at=datetime.fromisoformat(formal['generated_at'].replace('Z','+00:00')).timestamp()
        matched=(0<=now-at<=7200 and formal.get('source_sha256')==audit.get('source_sha256')
                 and formal.get('calendar_digest')==audit.get('calendar_digest') and not formal.get('maturity_error'))
    except (OSError,ValueError,KeyError,TypeError,AttributeError):formal={};matched=False
    rows=[]
    for item in audit.get('families',[]):
        family=item['family'];history=item['full_history'];stats=history['review'];gate=formal.get('families',{}).get(family,{}) if matched else {}
        experiments=[e for e in team.get('experiments',[]) if e.get('spec',{}).get('family')==family
                     and e.get('spec',{}).get('data_assumptions')]
        if stats['events']<60 or stats['sessions']<25 or stats['symbols']<5:
            action='collect_more_evidence';reason='Review sample or diversification is insufficient.';priority=3
        elif stats['mean_pct'] is None or stats['mean_pct']<=0 or stats['profit_factor'] is None or stats['profit_factor']<1:
            action='rework_and_compare';reason='Modeled review results are weak or negative; keep a control comparison, not a live addition.';priority=3
        else:
            action='forward_review_rotation';reason='Positive retrospective evidence merits frozen forward review, not live activation.';priority=1 if stats['profit_factor']>=1.2 else 2
        expensive=next((c for c in history.get('review_cost_sensitivity',[]) if c.get('round_trip_cost_pct')==.5),{})
        if expensive.get('mean_pct') is not None and expensive['mean_pct']<=0:
            reason+=' The 0.50% round-trip cost scenario is nonpositive.'
        rows.append({'family':family,'priority':priority,'research_action':action,'reason':reason,
                     'review_events':stats['events'],'review_mean_pct':stats['mean_pct'],'review_profit_factor':stats['profit_factor'],
                     'formal_status':gate.get('status','unavailable' if not matched else 'INSUFFICIENT'),
                     'formal_failures':gate.get('failed',[]),'visible_frozen_experiments':len(experiments),
                     'largest_visible_forward_sample':max((e.get('new_matured_events',0) for e in experiments),default=0),
                     'live_rotation_enabled':False})
    return {'status':'research_review','generated_at':now,'formal_report_source_matched':matched,
            'rows':sorted(rows,key=lambda r:(r['priority'],r['family'])),
            'live_additions':0,'automatic_promotion':False,
            'note':'Research rotation recommendations are advisory priorities for existing analytical workers and frozen trials; they do not add live strategy routing. Visible experiments may omit older trials; overlapping trials are not independent samples. Formal promotion and purged retrospective review use different methods and remain labeled separately.'}
