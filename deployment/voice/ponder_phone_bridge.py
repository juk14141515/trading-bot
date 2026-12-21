"""Reuses existing verified Twilio destination; no arbitrary dialing or model tools."""
import json
from pathlib import Path
import sys
import sqlite3
import time
from urllib.parse import urlencode

sys.path.insert(0,'/opt/ponder-conversation')
from ponder_conversation.store import Store
from ponder_conversation.phone import EXPLANATIONS,document

ROOT=Path('/var/lib/ponder-voice')


def conversation_call(adapter,incident,kind,now):
    if kind not in EXPLANATIONS:raise ValueError('Unknown incident')
    # Count attempts, including uncertain deliveries, toward the daily call budget.
    with sqlite3.connect(adapter.database,timeout=2) as db:
        db.execute('CREATE TABLE IF NOT EXISTS calls (incident TEXT PRIMARY KEY, attempted_at REAL)')
        if db.execute('SELECT count(*) FROM calls WHERE attempted_at>?',(now-86400,)).fetchone()[0]>=3:return 'suppressed'
    if not adapter.claim(incident,now):return 'suppressed'
    store=Store('/var/lib/ponder-conversation/conversation.sqlite3')
    token=store.prepare_phone(kind)
    callback='https://dashboard.ponderinvestai.com/voice/phone/'+token
    text='Ponder calling. '+EXPLANATIONS[kind][0]+' '+EXPLANATIONS[kind][1]+' Ask a question after this message, or press nine to end the call.'
    body=urlencode({'From':adapter.caller,'To':adapter.recipient,'Twiml':document(text,callback),
                    'Record':'false','Timeout':'20','TimeLimit':'120'}).encode()
    outcome=adapter.send(body)
    if outcome=='provider_accepted':store.bind_phone(token,adapter.last_sid)
    return outcome


def test():
    from ponder_voice_alerts import VoiceAlerts
    now=time.time()
    settings=json.loads((ROOT/'twilio.json').read_text())
    adapter=VoiceAlerts(**settings,database=ROOT/'trial-template-calls.sqlite3')
    outcome=conversation_call(adapter,'conversation-test-'+str(int(now)),'manual_test',now)
    target=ROOT/'conversation-test.json';temporary=target.with_suffix('.tmp')
    temporary.write_text(json.dumps({'at':now,'outcome':outcome,'device_receipt':'unconfirmed'}));temporary.chmod(0o600);temporary.replace(target)
    print(json.dumps({'outcome':outcome,'device_receipt':'unconfirmed'}))


if __name__=='__main__':test()
