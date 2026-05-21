"""Research-only forward simulation tracker."""
import json,os
from datetime import datetime
OUT='static/research/forward_simulation_latest.json'

def track(symbol,entry_price,current_price,hours=0):
 pct=round(((current_price-entry_price)/entry_price)*100,2) if entry_price else 0
 payload={'symbol':symbol,'entry_price':entry_price,'current_price':current_price,'pct_change':pct,'hours_forward':hours,'timestamp':datetime.utcnow().isoformat(),'research_only':True}
 os.makedirs('static/research',exist_ok=True)
 json.dump(payload,open(OUT,'w'),indent=2)
 return payload