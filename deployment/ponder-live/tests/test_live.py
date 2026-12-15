import json, os, tempfile, time, unittest
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D
from ponder_live.broker import BrokerError, UncertainOrder, LiveBroker
from ponder_live.config import LIMITS
from ponder_live.control import Control, StartRefused, PAUSED, RUNNING, REVIEW
from ponder_live.engine import Engine
from ponder_live.intents import Intents
from ponder_live.risk import RiskState

NOW = datetime(2026, 12, 14, 16, 30, tzinfo=timezone.utc)   # Mon 11:30 ET


class Fake:
    def __init__(self):
        self.equity, self.cash = '500', '500'
        self.pos, self.orders, self.submitted = [], [], []
        self.fail_reads = False; self.uncertain = False; self.reject = False
        self.price = '80.00'; self.closed = False; self.status = 'ACTIVE'
    def account(self):
        if self.fail_reads: raise BrokerError('down')
        return {'status': self.status, 'trading_blocked': False, 'account_blocked': False, 'currency': 'USD',
                'equity': self.equity, 'cash': self.cash, 'buying_power': self.cash}
    def clock(self):
        return {'timestamp': NOW.isoformat(), 'is_open': True, 'next_close': (NOW + timedelta(hours=4)).isoformat()}
    def positions(self): return self.pos
    def open_orders(self): return self.orders
    def asset(self, s): return {'tradable': True, 'status': 'active'}
    def latest_trade(self, s): return {'p': self.price, 't': NOW.isoformat()}
    def order_by_client_id(self, cid):
        for o in self.submitted:
            if o['client_order_id'] == cid: return dict(o, id='B1', status='new')
        raise BrokerError('not found')
    def submit_order(self, p):
        if self.uncertain: raise UncertainOrder('x')
        if self.reject: raise BrokerError('HTTP 403')
        self.submitted.append(p); return {'id': 'B' + str(len(self.submitted))}
    def close_all_positions(self): self.closed = True
    spy = -0.2
    def snapshot(self, sym):
        return {'latestTrade': {'p': 500 * (1 + self.spy / 100)}, 'prevDailyBar': {'c': 500}}


def feed(path, price=80.0, age=0):
    json.dump([{'symbol': 'ABC', 'price': price, 'final_score': 72, 'entry_score': 80, 'entry_zone': 'Healthy Entry Zone'}], open(path, 'w'))
    t = time.time() - age; os.utime(path, (t, t))


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = lambda n: os.path.join(self.d, n)
        self.f = Fake(); feed(self.p('sig.json'))
        self.mk()
    def mk(self):
        self.c = Control(self.p('c.json'))
        self.e = Engine(self.f, self.c, Intents(self.p('i.db')), RiskState(self.p('r.json')), self.p('sig.json'),
                        now_fn=lambda: NOW)
        self.e.cooldown = {}
    def run_start(self): self.e.start()

    def test_default_paused_no_entry(self):
        self.e.cycle(); self.assertEqual(self.f.submitted, []); self.assertEqual(self.c.state, PAUSED)

    def test_start_then_bracket_entry_within_limits(self):
        # the signal timestamps use real time; patch mtime check via fresh file
        self.run_start(); self.assertEqual(self.c.state, RUNNING)
        r = self.e.cycle(); self.assertEqual(len(self.f.submitted), 1, r.get('action'))
        o = self.f.submitted[0]
        self.assertEqual(o['order_class'], 'bracket'); self.assertEqual(o['qty'], '1')
        self.assertLessEqual(float(o['qty']) * 80, 150)
        self.assertEqual(o['stop_loss']['stop_price'], '75.20'); self.assertTrue(o['client_order_id'].startswith('pl-'))

    def test_pause_persists_restart(self):
        self.run_start(); self.c.pause(); self.mk(); self.assertEqual(self.c.state, PAUSED)
        self.e.cycle(); self.assertEqual(self.f.submitted, [])

    def test_start_refused_foreign_order(self):
        self.f.orders = [{'id': 'X', 'symbol': 'ZZ', 'side': 'buy', 'client_order_id': 'manual', 'qty': '1', 'type': 'limit'}]
        with self.assertRaises(StartRefused): self.e.start()
        self.assertEqual(self.c.state, PAUSED)

    def test_start_refused_when_account_blocked(self):
        self.f.status = 'INACTIVE'
        with self.assertRaises(StartRefused): self.e.start()

    def test_uncertain_order_forces_review_and_survives_restart(self):
        self.run_start(); self.f.uncertain = True; self.e.cycle()
        self.assertEqual(self.c.state, REVIEW); self.mk(); self.assertEqual(self.c.state, REVIEW)
        with self.assertRaises(StartRefused): self.e.start()
        self.f.uncertain = False
        self.e.clear_review()                      # not at broker, no position -> NOT_PLACED
        self.assertEqual(self.c.state, PAUSED)    # cleared to PAUSED, never straight to RUNNING
        n = len(self.f.submitted); self.e.cycle(); self.assertEqual(len(self.f.submitted), n)

    def test_missing_stop_gets_protected_even_when_paused(self):
        self.f.pos = [{'symbol': 'ABC', 'qty': '2', 'avg_entry_price': '80', 'current_price': '80', 'market_value': '160', 'unrealized_pl': '0'}]
        self.e.cycle()
        s = [o for o in self.f.submitted if o['side'] == 'sell']
        self.assertEqual(len(s), 1); self.assertEqual(s[0]['type'], 'stop'); self.assertEqual(s[0]['qty'], '2')
        self.assertEqual(self.c.state, PAUSED)

    def test_conflicting_exit_review(self):
        self.f.pos = [{'symbol': 'ABC', 'qty': '2', 'avg_entry_price': '80', 'current_price': '80', 'market_value': '160', 'unrealized_pl': '0'}]
        self.f.orders = [{'id': 'M', 'symbol': 'ABC', 'side': 'sell', 'type': 'market', 'qty': '2', 'client_order_id': 'x'}]
        self.e.cycle(); self.assertEqual(self.c.state, REVIEW)

    def test_daily_loss_pauses_and_drawdown_reviews(self):
        pos = [{'symbol': 'ABC', 'qty': '1', 'avg_entry_price': '80', 'current_price': '80', 'market_value': '80', 'unrealized_pl': '0'}]
        stop = [{'id': 'S', 'symbol': 'ABC', 'side': 'sell', 'type': 'stop', 'qty': '1', 'client_order_id': 'pl-stop-x', 'parent_order_id': None}]
        self.f.pos, self.f.orders = pos, stop
        self.f.equity, self.f.cash = '500', '420'
        self.run_start(); self.e.cycle()
        self.f.equity = '480'                      # real -4% with cash unchanged
        self.e.cycle(); self.assertEqual(self.c.state, PAUSED)
        self.c._set(RUNNING, 't', 't'); self.f.equity = '400'
        self.e.cycle(); self.assertEqual(self.c.state, REVIEW)

    def test_deposit_not_counted_as_gain_or_loss(self):
        r = RiskState(self.p('r2.json'))
        r.update('500', '500', 'sig', '2026-12-14'); r.update('1000', '1000', 'sig', '2026-12-14')
        s = r.snapshot(D('1000')); self.assertEqual(s['day_loss_pct'], 0)
        r.update('970', '900', 'sig', '2026-12-14'); self.assertGreater(r.snapshot(D('970'))['day_loss_pct'], D('0.029'))

    def test_withdrawal_not_counted_as_loss(self):
        r = RiskState(self.p('r3.json')); r.update('1000', '1000', 's', '2026-12-14'); r.update('600', '600', 's', '2026-12-14')
        self.assertEqual(r.snapshot(D('600'))['day_loss_pct'], 0)

    def test_unreadable_control_file_is_review(self):
        open(self.p('c.json'), 'w').write('{garbage'); self.assertEqual(self.c.state, REVIEW)

    def test_stale_signal_blocks_entry(self):
        feed(self.p('sig.json'), age=3600); self.run_start(); r = self.e.cycle()
        self.assertEqual(self.f.submitted, [])

    def test_price_drift_blocks(self):
        self.f.price = '90'; self.run_start(); self.e.cycle(); self.assertEqual(self.f.submitted, [])

    def test_rejection_puts_symbol_on_cooldown(self):
        self.run_start(); self.f.reject = True; self.e.cycle(); self.f.reject = False
        self.e.cycle(); self.assertEqual(self.f.submitted, [])

    def test_read_failures_pause(self):
        self.run_start(); self.f.fail_reads = True
        for _ in range(5): self.e.cycle()
        self.assertEqual(self.c.state, PAUSED)

    def test_one_entry_then_buy_outstanding_blocks_second(self):
        self.run_start(); self.e.cycle()
        self.f.orders = [{'id': 'B1', 'symbol': 'ABC', 'side': 'buy', 'client_order_id': self.f.submitted[0]['client_order_id'], 'qty': '1', 'type': 'market'}]
        self.e.cycle(); self.assertEqual(len(self.f.submitted), 1)

    def test_close_all_pauses_first(self):
        self.run_start(); self.e.close_all(); self.assertTrue(self.f.closed); self.assertEqual(self.c.state, PAUSED)

    def test_broker_allowlist_blocks_transfers(self):
        b = LiveBroker('K', 'S', opener=object())
        for m, path in (('POST', '/v2/account/transfers'), ('GET', '/v1/transfers'), ('DELETE', '/v2/orders/abc'), ('POST', '/v2/positions')):
            with self.assertRaises(BrokerError): b._call(m, 'https://api.alpaca.markets', path)

    def test_oversize_for_small_account_skips(self):
        self.f.price = '400'; feed(self.p('sig.json'), price=400); self.run_start(); self.e.cycle()
        self.assertEqual(self.f.submitted, [])

if __name__ == '__main__':
    unittest.main()
