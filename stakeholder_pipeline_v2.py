import json
import os
from insider_tracker import get_insider_signal
from politician_tracker import get_politician_signal
from institutional_tracker import get_institutional_signal
from options_flow_tracker import get_options_flow_signal
from stakeholder_score import calculate_stakeholder_score

OUT='static/research/stakeholder_latest.json'

def build_stakeholder_snapshot(symbol):
 symbol=symbol.upper()
 insider=get_insider_signal(symbol)
 politician=get_politician_signal(symbol)
 institutional=get_institutional_signal(symbol)
 options=get_options_flow_signal(symbol)
 score=calculate_stakeholder_score(insider_buy=insider.get('insider_buy'),insider_sell=insider.get('insider_sell'),institutional_change_pct=institutional.get('institutional_change_pct',0),politician_count=politician.get('politician_count',0),options_flow=options.get('options_flow','neutral'))
 payload={'symbol':symbol,'stakeholder_score':score,'insider':insider,'institutional':institutional,'politician':politician,'options':options,'research_only':True}
 os.makedirs('static/research',exist_ok=True)
 with open(OUT,'w') as f: json.dump(payload,f,indent=2)
 return payload
