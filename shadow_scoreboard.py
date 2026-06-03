"""Research-only shadow scoreboard.
Produces side-by-side comparison of Core, Day and IPO labs.
"""
import json,os
OUT='static/research/shadow_scoreboard_latest.json'

def build(core=None,day=None,ipo=None):
    payload={
      'research_only':True,
      'core':core or {'status':'collecting_data'},
      'day':day or {'status':'collecting_data'},
      'ipo':ipo or {'status':'collecting_data'}
    }
    os.makedirs('static/research',exist_ok=True)
    json.dump(payload,open(OUT,'w'),indent=2)
    return payload

if __name__=='__main__':
    print(json.dumps(build(),indent=2))
