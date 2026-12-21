import os, random, tempfile, unittest, json
from ponder_live import promotion as P
from ponder_live.fills import Fills
from ponder_live.dataset import COLUMNS
from tests.maturity_fixtures import seed, stamp
from datetime import date, timedelta
import csv


def rows(fam, n, mean, sd=4.0, seed=1, syms=8):
    rnd = random.Random(seed); out = []
    days = []; day = date(2025, 1, 2)
    while len(days) <= n // 10:
        if day.weekday() < 5: days.append(day.isoformat())
        day += timedelta(days=1)
    for i in range(n):
        out.append((f'{days[i // 10]}T{i % 10:02d}:00:00Z', days[i // 10], f'SYM{i % syms}', fam, rnd.gauss(mean, sd)))
    return out


class Promo(unittest.TestCase):
    def test_strong_edge_is_candidate(self):
        self.assertEqual(P.evaluate_family(rows('a', 900, 1.5))['status'], 'CANDIDATE')

    def test_no_edge_not_candidate(self):
        self.assertNotEqual(P.evaluate_family(rows('a', 900, 0.0, seed=3))['status'], 'CANDIDATE')

    def test_negative_rejected(self):
        self.assertEqual(P.evaluate_family(rows('a', 900, -1.5))['status'], 'REJECTED')

    def test_small_sample_insufficient(self):
        self.assertEqual(P.evaluate_family(rows('a', 40, 3.0))['status'], 'INSUFFICIENT')

    def test_edge_only_in_training_fails(self):
        r = rows('a', 900, 0.0); cut = int(900 * .6)
        r = [(a, b, c, d, v + 3 if i < cut else v - 1) for i, (a, b, c, d, v) in enumerate(sorted(r))]
        self.assertNotEqual(P.evaluate_family(r)['status'], 'CANDIDATE')

    def test_single_symbol_dependence_fails(self):
        r = sorted(rows('a', 900, -0.2))
        r = [(a, b, c, d, (v + 40 if c == 'SYM0' and i % 5 == 0 else v)) for i, (a, b, c, d, v) in enumerate(r)]
        m = P.evaluate_family(r)
        self.assertNotEqual(m['status'], 'CANDIDATE')

    def test_approval_flow_and_revoke(self):
        with tempfile.TemporaryDirectory() as d:
            cal = seed(d)
            ev, out, ap = d + '/research/e.csv', d + '/p.json', d + '/a.json'
            with open(ev, 'w') as h:
                writer = csv.DictWriter(h, fieldnames=COLUMNS); writer.writeheader()
                for a, s, sym, f, v in rows('good', 900, 1.5) + rows('flat', 900, 0.0, seed=9):
                    writer.writerow(stamp(dict(event_id='x', family=f, symbol=sym, session=s, ts_utc=a, valid=1, ret_5d=0, bracket_5d=v), cal))
            r = P.evaluate(ev, out, ap)
            self.assertEqual(r['families']['good']['status'], 'CANDIDATE')   # candidate until YOU approve
            json.dump({'approved': ['good', 'flat']}, open(ap, 'w'))
            r = P.evaluate(ev, out, ap)
            self.assertEqual(r['families']['good']['status'], 'APPROVED')
            self.assertEqual(r['families']['flat']['status'], 'REVOKED')      # approval never overrides failing evidence


class FakeB:
    def __init__(self, orders): self.o = orders
    def closed_orders(self): return self.o


class FillsT(unittest.TestCase):
    def test_slippage_trade_matching_and_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            f = Fills(d + '/f.sqlite3', d + '/t.csv')
            f.record_plan('pl-X-1', 'X', 80.00, 75.2, 89.6, 1)
            o = [{'id': 'P', 'client_order_id': 'pl-X-1', 'symbol': 'X', 'side': 'buy', 'type': 'market', 'qty': '1', 'filled_qty': '1',
                  'filled_avg_price': '80.08', 'submitted_at': '2026-12-14T14:31:00Z', 'filled_at': '2026-12-14T14:31:02Z',
                  'legs': [{'id': 'T', 'client_order_id': 'c2', 'symbol': 'X', 'side': 'sell', 'type': 'limit', 'qty': '1', 'filled_qty': '1',
                            'filled_avg_price': '89.60', 'submitted_at': '2026-12-14T14:31:00Z', 'filled_at': '2026-12-16T15:00:00Z'},
                           {'id': 'S', 'client_order_id': 'c3', 'symbol': 'X', 'side': 'sell', 'type': 'stop', 'qty': '1', 'filled_qty': '0',
                            'filled_avg_price': None, 'status': 'canceled'}]}]
            self.assertTrue(f.sync(FakeB(o), force=True)); f.sync(FakeB(o), force=True)
            s = f.summary()
            self.assertEqual((s['fills'], s['closed_trades']), (2, 1))
            self.assertAlmostEqual(s['avg_entry_slippage_bps'], 10.0, places=1)
            self.assertEqual(s['by_exit'], {'target': 1}); self.assertGreater(s['pnl'], 9)
            self.assertTrue(os.path.exists(d + '/t.csv'))

    def test_broker_error_is_swallowed(self):
        with tempfile.TemporaryDirectory() as d:
            f = Fills(d + '/f.sqlite3')
            class Bad:
                def closed_orders(self): raise RuntimeError('x')
            self.assertFalse(f.sync(Bad(), force=True)); self.assertEqual(f.summary()['last_error'], 'RuntimeError')


if __name__ == '__main__':
    unittest.main()


class RecentBlock(unittest.TestCase):
    def _ev(self, d, early, late):
        from ponder_live.evidence import Evidence
        cal = seed(d)
        with open(d + '/research/events.csv', 'w') as h:
            writer = csv.DictWriter(h, fieldnames=COLUMNS); writer.writeheader()
            for i, (a, s, sym, f, v) in enumerate(sorted(rows('shadow_setups', 600, 0))):
                v = v + (early if i < 360 else late)
                writer.writerow(stamp(dict(event_id='x', family=f, symbol=sym, session=s, ts_utc=a, valid=1, ret_5d=0, bracket_5d=v), cal))
        return Evidence(d, d)

    def test_blocks_when_recent_losing(self):
        with tempfile.TemporaryDirectory() as d:
            r = self._ev(d, 1.0, -3.0).rules()
            self.assertIn('recent evidence', r['block'] or '')

    def test_no_block_when_recent_fine(self):
        with tempfile.TemporaryDirectory() as d:
            r = self._ev(d, -1.0, 1.0).rules()
            self.assertNotIn('recent evidence', r['block'] or '')


class LiveFillsLearn(unittest.TestCase):
    def test_real_losses_veto_symbol_and_weight(self):
        from ponder_live.evidence import Evidence
        with tempfile.TemporaryDirectory() as d:
            seed(d)
            with open(d + '/research/events.csv', 'w') as h: csv.DictWriter(h, fieldnames=COLUMNS).writeheader()
            with open(d + '/research/live_fills.csv', 'w') as h:
                h.write('symbol,qty,entry,exit,exit_kind,pnl,ret_pct,held_days,entry_slip_bps,closed_ts\n')
                for i in range(6):
                    h.write(f'ZZZ,1,10,9.4,stop,-0.6,{-6.0 - i * 0.1},1,5,{i}\n')
            ev = Evidence(d, d)
            names = {f['name']: f for f in ev.datasets()}
            self.assertEqual(names['live_fills']['status'], 'used')
            self.assertIsNotNone(ev.assess('ZZZ')['veto'])      # 6 real stop-outs x weight 3 => vetoed
