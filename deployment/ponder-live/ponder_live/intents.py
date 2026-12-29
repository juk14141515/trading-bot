"""Durable order intents: written BEFORE any order leaves, so a crash cannot lose one."""
import sqlite3, threading
from datetime import datetime, timezone

OPEN_STATES = ('PENDING_SUBMIT', 'UNCERTAIN')


class Intents:
    def __init__(self, path):
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('''CREATE TABLE IF NOT EXISTS intents(
            client_order_id TEXT PRIMARY KEY, symbol TEXT, qty INTEGER, side TEXT,
            status TEXT, broker_order_id TEXT, detail TEXT, day TEXT, created TEXT)''')

    def create(self, cid, symbol, qty, side='buy'):
        now = datetime.now(timezone.utc)
        with self._lock:
            self.db.execute('INSERT INTO intents VALUES(?,?,?,?,?,?,?,?,?)',
                            (cid, symbol, qty, side, 'PENDING_SUBMIT', None, '', now.date().isoformat(), now.isoformat()))

    def update(self, cid, status, broker_order_id=None, detail=''):
        with self._lock:
            self.db.execute('UPDATE intents SET status=?, broker_order_id=COALESCE(?,broker_order_id), detail=? WHERE client_order_id=?',
                            (status, broker_order_id, detail[:300], cid))

    def unresolved(self):
        with self._lock:
            q = ','.join('?' * len(OPEN_STATES))
            return self.db.execute(f'SELECT client_order_id,symbol,status FROM intents WHERE status IN ({q})', OPEN_STATES).fetchall()

    def active(self):
        with self._lock:
            return self.db.execute("SELECT client_order_id,symbol,broker_order_id FROM intents WHERE status='SUBMITTED'").fetchall()

    def count_today(self, day=None):
        day = day or datetime.now(timezone.utc).date().isoformat()
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM intents WHERE day=? AND side='buy' AND status NOT IN ('REJECTED','NOT_PLACED')", (day,)).fetchone()[0]

    def known_broker_ids(self):
        with self._lock:
            return {r[0] for r in self.db.execute("SELECT broker_order_id FROM intents WHERE broker_order_id IS NOT NULL")}

    def latest_entry(self, symbol):
        # One entry per symbol position; identify its parent from durable intent.
        with self._lock:
            row = self.db.execute("SELECT broker_order_id FROM intents WHERE symbol=? AND side='buy' AND broker_order_id IS NOT NULL AND status IN ('SUBMITTED','FILLED','PARTIAL') ORDER BY created DESC LIMIT 1", (symbol,)).fetchone()
        return row[0] if row else None

    def recent_symbol_reject(self, symbol, since_iso):
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM intents WHERE symbol=? AND status='REJECTED' AND created>=?", (symbol, since_iso)).fetchone()[0] > 0

    def recent_rejects(self, since_iso):
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM intents WHERE status='REJECTED' AND created>=?", (since_iso,)).fetchone()[0]

    def recent(self, n=10):
        with self._lock:
            rows = self.db.execute('SELECT created,symbol,side,qty,status,detail FROM intents ORDER BY created DESC LIMIT ?', (n,)).fetchall()
        return [dict(at=r[0], symbol=r[1], side=r[2], qty=r[3], status=r[4], detail=r[5]) for r in rows]
