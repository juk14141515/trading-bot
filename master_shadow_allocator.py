"""Research-only allocator for Core/IPO/Day shadow systems."""
import json,os
OUT='static/research/master_shadow_allocator_latest.json'

def build(core=None,ipo=None,day=None):
 core=core or {}
 ipo=ipo or {}
 day=day or {}
 systems={'core':core,'ipo':ipo,'day':day}
 leader=max(systems,key=lambda k:float(systems[k].get('score',0)))
 payload={'systems':systems,'leader':leader,'research_only':True}
 os.makedirs('static/research',exist_ok=True)
 json.dump(payload,open(OUT,'w'),indent=2)
 return payload