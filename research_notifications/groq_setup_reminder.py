"""One owner-requested reminder, with independent channel receipts and bounded retries."""
import fcntl
import json
import os
from pathlib import Path
from .delivery import send_ntfy,send_discord

ROOT=Path('/var/lib/ponder-research-notify/reminders/groq-setup-20261217')
MESSAGE=('Reminder: connect Ponder’s free conversational fallback today. Open '
         'https://dashboard.ponderinvestai.com/command/voice and enter a key from your Groq Free account '
         'in the private setup form. Create a key at https://console.groq.com/keys if needed. '
         'Do not paste the key into a chat. No paid billing is enabled by Ponder.')


def run(root=ROOT,environ=None,senders=None):
    environ=os.environ if environ is None else environ
    senders=senders or {'ntfy':send_ntfy,'discord':send_discord}
    with (root/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:value=json.loads((root/'receipts.json').read_text())
        except FileNotFoundError:value={}
        def save():
            temporary=root/'receipts.tmp';temporary.write_text(json.dumps(value));temporary.replace(root/'receipts.json')
        for channel,key in [('ntfy','NTFY_TOPIC'),('discord','DISCORD_WEBHOOK_URL')]:
            receipt=value.get(channel,{})
            if receipt.get('status')=='server_accepted' or receipt.get('attempts',0)>=3:continue
            receipt={'attempts':receipt.get('attempts',0)+1,'status':'unconfirmed'};value[channel]=receipt;save()
            result=senders[channel](environ.get(key),'Ponder setup reminder',MESSAGE)
            receipt.update(result);save()
        return value
