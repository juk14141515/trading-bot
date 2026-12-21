"""Optional bounded cloud fallback. Runs separately from the dashboard and trading."""
import json
from pathlib import Path
import time
from .model import generate
from .store import Store


def tick(root=Path('/var/lib/ponder-conversation')):
    store=Store(root/'conversation.sqlite3')
    with store.connect() as db:
        db.execute('DELETE FROM messages WHERE at<?',(time.time()-30*86400,))
        db.execute('DELETE FROM jobs WHERE at<?',(time.time()-86400,))
    if not (root/'cloud-enabled').is_file():return
    settings=json.loads((root/'cloud.json').read_text())
    if settings.get('owner_consented') is not True or settings.get('provider')!='groq':return
    job=store.claim('cloud',cloud=True)
    if not job:return
    try:
        answer=generate(job['payload'],settings['model'],'groq',settings['key'])
        store.complete(job['id'],job['lease'],'cloud',answer,'cloud_groq')
    except Exception:
        store.complete(job['id'],job['lease'],'cloud','The conversational model is unavailable or its quota was reached. No action was applied. Check the status report or try again later.','model_unavailable')


if __name__=='__main__':tick()
