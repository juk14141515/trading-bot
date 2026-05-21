def compare(live=None,shadow=None):
 live=live or {}
 shadow=shadow or {}

 live_wr=float(live.get('win_rate',0))
 shadow_wr=float(shadow.get('win_rate',0))

 live_pnl=float(live.get('pnl',0))
 shadow_pnl=float(shadow.get('pnl',0))

 verdict='LIVE_LEADING'

 if shadow_pnl>live_pnl and shadow_wr>live_wr:
    verdict='SHADOW_LEADING'
 elif abs(shadow_pnl-live_pnl)<100:
    verdict='CLOSE'

 return {
  'live':live,
  'shadow':shadow,
  'delta_pnl':round(shadow_pnl-live_pnl,2),
  'delta_wr':round(shadow_wr-live_wr,2),
  'verdict':verdict,
  'research_only':True
 }
