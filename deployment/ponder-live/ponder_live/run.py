import json, logging, os, sys, threading, time
from pathlib import Path
from .broker import LiveBroker
from .config import LIMITS
from .control import Control
from .engine import Engine
from .evidence import Evidence
from .notify import Notifier
from .fills import Fills
from .intents import Intents
from .risk import RiskState
from .web import create_app

HOME = Path(os.environ.get('PONDER_LIVE_HOME', '/home/ubuntu/ponder-live'))
CREDS = Path('/home/ubuntu/.ponder-live/live-readonly.json')
SIGNALS = Path('/home/ubuntu/trading-bot/top_10_candidates_v2.json')


def build():
    (HOME / 'data').mkdir(exist_ok=True, mode=0o700)
    v = json.loads(CREDS.read_text())
    eng = Engine(LiveBroker(v['key_id'], v['secret_key']), Control(HOME / 'data/control.json'),
                 Intents(str(HOME / 'data/intents.sqlite3')), RiskState(str(HOME / 'data/risk.json')), str(SIGNALS),
                 evidence=Evidence('/home/ubuntu/trading-bot', str(HOME / 'data')),
                 notifier=Notifier.from_env(),
                 fills=Fills(str(HOME / 'data/fills.sqlite3'), str(HOME / 'data/research/live_fills.csv')))
    return eng


def loop(eng):
    while True:
        try:
            eng.cycle()
            (HOME / 'data/heartbeat').write_text(str(time.time()))
        except Exception:
            logging.exception('loop')
        time.sleep(LIMITS['cycle_seconds'])


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    eng = build()
    threading.Thread(target=loop, args=(eng,), daemon=True).start()
    user = os.environ['PONDER_DASHBOARD_USERNAME']; pw = os.environ['PONDER_DASHBOARD_PASSWORD']
    create_app(eng, user, pw).run(host='127.0.0.1', port=5051, threaded=True)


if __name__ == '__main__':
    main()
