import json
import os
from insider_tracker import get_insider_signal
from politician_tracker import get_politician_signal
from stakeholder_score import calculate_stakeholder_score

OUT='static/research/stakeholder_latest.json'

def build_stakeholder_snapshot(symbol):
    insider=get_insider_signal(symbol)
    politician=get_politician_signal(symbol)
    score=calculate_stakeholder_score(insider_buy=insider.get('insider_buy'),insider_sell=insider.get('insider_sell'),politician_count=politician.get('politician_count',0))
    payload={'symbol':symbol,'stakeholder_score':score,'insider':insider,'politician':politician,'research_only':True}
    os.makedirs('static/research',exist_ok=True)
    with open(OUT,'w') as f:
        json.dump(payload,f,indent=2)
    return payload
