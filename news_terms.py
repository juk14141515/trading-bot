"""Existing headline/summary term heuristic; attention flags, not return odds."""
GROUPS=(('macro',('fed','rate','inflation','cpi','pce','jobs','payroll'),20),
        ('ai/semis',('nvidia','ai','chip','semiconductor','amd','intel'),15),
        ('risk',('war','oil','tariff','china','geopolitical'),15),
        ('earnings',('earnings','guidance','revenue','profit'),10))
def from_flags(value):
    if not isinstance(value,dict) or set(value)!={g[0] for g in GROUPS} or any(type(v) is not bool for v in value.values()):raise ValueError('Invalid legacy term flags')
    return min(100,50+sum(weight for tag,_,weight in GROUPS if value[tag])),[tag for tag,_,_ in GROUPS if value[tag]]
def derive(headline,summary='',related=''):
    text=' '.join(x if isinstance(x,str) else '' for x in (headline,summary,related)).lower()
    flags={tag:any(w in text for w in words) for tag,words,_ in GROUPS};score,tags=from_flags(flags)
    return {'method':'legacy-impact-v1','flags':flags,'impact_score':score,'tags':tags}
