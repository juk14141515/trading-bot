"""Real-fill ledger. Records what the broker actually did (price, time, exit reason) next to what was planned,
so slippage and true results are measured instead of assumed. Read-only against the broker; never raises into the engine."""
import csv, os, sqlite3, threading, time
from datetime import datetime, timezone

ASSUMED_COST_PCT = 0.10          # round-trip friction assumed by research (see dataset.py)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _ts(s):
    try:
        return datetime.fromisoformat(str(s).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


class Fills:
    def __init__(self, path, csv_path=None):
        self.lock = threading.RLock()
        self.csv_path = csv_path
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('''CREATE TABLE IF NOT EXISTS plans(cid TEXT PRIMARY KEY, symbol TEXT, expected REAL, stop REAL,
                           take REAL, qty INTEGER, created REAL)''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS fills(order_id TEXT PRIMARY KEY, parent_id TEXT, cid TEXT, symbol TEXT,
                           side TEXT, kind TEXT, qty REAL, price REAL, submitted_at TEXT, filled_at TEXT, filled_ts REAL,
                           expected REAL, slippage_bps REAL, latency_s REAL)''')
        for col in ('score REAL', 'entry_score REAL'):
            try:
                self.db.execute('ALTER TABLE plans ADD COLUMN ' + col)
            except sqlite3.OperationalError:
                pass
        self.last_sync = 0.0
        self.last_error = None

    # ---- planned side
    def record_plan(self, cid, symbol, expected, stop, take, qty, score=None, entry_score=None):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO plans(cid,symbol,expected,stop,take,qty,created,score,entry_score) VALUES(?,?,?,?,?,?,?,?,?)',
                            (cid, symbol, float(expected), float(stop), float(take), int(qty), time.time(), score, entry_score))

    # ---- broker side
    def _ingest(self, o, parent=None, pcid=None):
        price, qty = _f(o.get('filled_avg_price')), _f(o.get('filled_qty'))
        if price and qty and qty > 0:
            side = o.get('side')
            typ = o.get('type')
            if parent is None and side == 'buy':
                kind = 'entry'
            elif side == 'sell':
                kind = 'target' if typ == 'limit' else 'stop' if typ in ('stop', 'stop_limit') else 'other_exit'
            else:
                kind = 'other'
            cid = o.get('client_order_id') or ''
            plan = self.db.execute('SELECT expected FROM plans WHERE cid=?', (pcid or cid,)).fetchone()
            expected = plan[0] if plan and kind == 'entry' else None
            slip = (price - expected) / expected * 1e4 if expected else None
            sub, fil = _ts(o.get('submitted_at')), _ts(o.get('filled_at'))
            lat = fil - sub if sub and fil and kind == 'entry' else None
            self.db.execute('INSERT OR REPLACE INTO fills VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (o['id'], parent, cid, o.get('symbol'), side, kind, qty, price, o.get('submitted_at'),
                             o.get('filled_at'), fil, expected, slip, lat))
        for leg in o.get('legs') or []:
            self._ingest(leg, parent=o['id'], pcid=o.get('client_order_id'))

    def sync(self, broker, force=False, interval=120):
        if not force and time.time() - self.last_sync < interval:
            return False
        self.last_sync = time.time()
        try:
            orders = broker.closed_orders()
            with self.lock:
                for o in orders:
                    self._ingest(o)
            self.last_error = None
            self._export()
            return True
        except Exception as e:
            self.last_error = type(e).__name__
            return False

    # ---- analysis
    def trades(self):
        """FIFO-match buys to sells per symbol -> closed round trips."""
        with self.lock:
            rows = self.db.execute('SELECT f.symbol,f.side,f.kind,f.qty,f.price,f.filled_ts,f.slippage_bps,p.score FROM fills f LEFT JOIN plans p ON p.cid=f.cid ORDER BY f.filled_ts').fetchall()
        lots, out = {}, []
        for sym, side, kind, qty, price, ts, slip, score in rows:
            if side == 'buy':
                lots.setdefault(sym, []).append([qty, price, ts, slip, score])
            elif side == 'sell':
                need = qty
                while need > 1e-9 and lots.get(sym):
                    lot = lots[sym][0]
                    take = min(need, lot[0])
                    out.append(dict(symbol=sym, qty=take, entry=lot[1], exit=price, exit_kind=kind, pnl=(price - lot[1]) * take,
                                    ret_pct=(price / lot[1] - 1) * 100, held_days=(ts - lot[2]) / 86400 if ts and lot[2] else None,
                                    entry_slip_bps=lot[3], score=lot[4], closed_ts=ts))
                    lot[0] -= take
                    need -= take
                    if lot[0] <= 1e-9:
                        lots[sym].pop(0)
        return out

    def summary(self):
        t = self.trades()
        with self.lock:
            slips = [r[0] for r in self.db.execute("SELECT slippage_bps FROM fills WHERE kind='entry' AND slippage_bps IS NOT NULL")]
            lats = [r[0] for r in self.db.execute("SELECT latency_s FROM fills WHERE kind='entry' AND latency_s IS NOT NULL")]
            n_fills = self.db.execute('SELECT COUNT(*) FROM fills').fetchone()[0]
        n = len(t)
        s = dict(fills=n_fills, closed_trades=n, last_error=self.last_error, assumed_cost_pct=ASSUMED_COST_PCT)
        if n:
            wins = [x for x in t if x['pnl'] > 0]
            s.update(pnl=round(sum(x['pnl'] for x in t), 2), win_rate=round(len(wins) / n, 3),
                     mean_ret_pct=round(sum(x['ret_pct'] for x in t) / n, 3),
                     by_exit={k: sum(1 for x in t if x['exit_kind'] == k) for k in {x['exit_kind'] for x in t}})
        if slips:
            s.update(avg_entry_slippage_bps=round(sum(slips) / len(slips), 2), worst_entry_slippage_bps=round(max(slips), 2))
            # one-way slippage x2 approximates round-trip friction; compare to what research assumed
            if len(slips) >= 5 and 2 * sum(slips) / len(slips) / 100 > ASSUMED_COST_PCT:
                s['warning'] = 'real slippage exceeds the research cost assumption; research results are optimistic'
        if lats:
            s['avg_entry_latency_s'] = round(sum(lats) / len(lats), 1)
        s['sample_note'] = 'fewer than 20 closed trades: results are anecdotal' if n < 20 else 'sample large enough to compare with research'
        return s

    def _export(self):
        if not self.csv_path:
            return
        try:
            t = self.trades()
            tmp = self.csv_path + '.tmp'
            with open(tmp, 'w', newline='') as f:
                w = csv.writer(f)
                w.writerow(['symbol', 'qty', 'entry', 'exit', 'exit_kind', 'pnl', 'ret_pct', 'held_days', 'entry_slip_bps', 'closed_ts'])
                for x in t:
                    w.writerow([x['symbol'], x['qty'], x['entry'], x['exit'], x['exit_kind'], round(x['pnl'], 4), round(x['ret_pct'], 4),
                                x['held_days'], x['entry_slip_bps'], x['closed_ts']])
            os.replace(tmp, self.csv_path)
        except OSError:
            pass

