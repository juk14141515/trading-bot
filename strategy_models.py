"""Fixed daily/minute technical models and conservative per-event outcome math."""
import math,hashlib

def finite(value):return float(value) if type(value) in (int,float) and math.isfinite(value) else None

def features(rows):
    if len(rows)<6:raise ValueError('Insufficient bars')
    for r in rows:
        v=[finite(r.get(k)) for k in ('o','h','l','c','v')]
        if None in v or not 0<v[2]<=min(v[0],v[3])<=max(v[0],v[3])<=v[1] or v[4]<0:raise ValueError('Invalid OHLCV')
    closes=[r['c'] for r in rows];last=rows[-1];prior=rows[-2]
    sma=lambda n:sum(closes[-n:])/n if len(closes)>=n else None
    old=rows[-21:-1];avg_v=sum(r['v'] for r in old)/len(old)
    tr=[max(rows[i]['h']-rows[i]['l'],abs(rows[i]['h']-rows[i-1]['c']),abs(rows[i]['l']-rows[i-1]['c'])) for i in range(1,len(rows))]
    total_v=sum(r['v'] for r in rows)
    return {'close':last['c'],'open':last['o'],'previous_close':prior['c'],'sma5':sma(5),'sma20':sma(20),'sma50':sma(50),
      'return5_pct':(closes[-1]/closes[-6]-1)*100,'gap_pct':(last['o']/prior['c']-1)*100,
      'relative_volume':last['v']/avg_v if avg_v else None,'iex_average_dollar_volume20':sum(r['c']*r['v'] for r in old)/len(old),
      'previous_high20':max(r['h'] for r in old),'atr14_pct':sum(tr[-14:])/min(14,len(tr))/last['c']*100,
      'vwap':sum(((r['h']+r['l']+r['c'])/3)*r['v'] for r in rows)/total_v if total_v else None,
      'opening_high30':max(r['h'] for r in rows[:30]),'previous_high10':max(r['h'] for r in rows[-11:-1]),
      'minute_momentum5_pct':(last['c']/rows[-6]['c']-1)*100,'bar_count':len(rows)}

def matches(name,f,symbol='',session='',skip=None):
    c=f['close'];ma=f['sma20'];m50=f['sma50'];volume=f['relative_volume'] or 0
    trend=ma is not None and m50 is not None and c>ma>m50
    predicates={
      'trend':trend,'pullback':trend and -4<=f['return5_pct']<=1 and c/ma<=1.03 if ma else False,
      'breakout':trend and c>f['previous_high20'] and volume>=1.2,
      'relative_strength':trend and f.get('relative_strength5_pct') is not None and f['relative_strength5_pct']>1,
      'gap_follow':1<=f['gap_pct']<=10 and c>=f['open'],
      'gap_reclaim':f['gap_pct']>=1 and c>f['previous_close'] and c>=f['open']*.99,
      'gap_recovery':f['gap_pct']<=-1 and c>f['open'] and c>=f['previous_close'],
      'gap_volume':1<=f['gap_pct']<=10 and c>=f['open'] and volume>=1.5,
      'volume_expansion':trend and volume>=1.5 and f['return5_pct']>0,
      'ma20_reclaim':ma is not None and f['previous_close']<=ma<c,
      'volume_recovery':trend and c>f['open'] and volume>=1.2,
      'early_trend':c>f['sma5'] and f['return5_pct']>0,
      'sampled_control':int(hashlib.sha256((symbol+session).encode()).hexdigest()[:8],16)%10==0,
      'opening_range':f['bar_count']>30 and c>f['opening_high30'] and volume>=1.2,
      'vwap_reclaim':f['vwap'] is not None and f['previous_close']<=f['vwap']<c,
      'minute_breakout':c>f['previous_high10'] and volume>=1.2,
      'minute_momentum':f['minute_momentum5_pct']>=.5 and volume>=1.5}
    if name.startswith('skip_'):
        text=str((skip or {}).get('reason','')).lower();kind=name[5:]
        terms={'score':('score','threshold'),'price':('price','floor'),'volume':('volume','liquidity','spread'),'drift':('drift','moved','tolerance')}
        return (skip or {}).get('decision')=='skip' and any(term in text for term in terms[kind])
    return bool(predicates.get(name,False))

def outcome(rows,stop_pct,target_pct,costs):
    """All required bars must already be present and final before this is called."""
    if not rows or any(finite(r.get(k)) is None for r in rows for k in ('o','h','l','c')):raise ValueError('Incomplete outcome')
    if any(not 0<r['l']<=min(r['o'],r['c'])<=max(r['o'],r['c'])<=r['h'] for r in rows):raise ValueError('Invalid outcome OHLC')
    entry=rows[0]['o'];stop=entry*(1-stop_pct);target=entry*(1+target_pct);exit_price=rows[-1]['c'];reason='time_exit_model'
    for bar in rows:
        if bar['o']<=stop:exit_price=bar['o'];reason='stop_gap_model';break
        if bar['o']>=target:exit_price=bar['o'];reason='target_gap_model';break
        if bar['l']<=stop:exit_price=stop;reason='stop_first_bar_ambiguity';break
        if bar['h']>=target:exit_price=target;reason='target_model';break
    gross=(exit_price/entry-1)*100
    return {'entry_model_price':entry,'exit_model_price':exit_price,'exit_reason':reason,'gross_pct':gross,
            'net_pct_by_cost':{str(cost):round(gross-cost,6) for cost in costs},'actual_fill':False}
