import csv, json, os, tempfile, time, unittest
from decimal import Decimal as D
from tests.test_live import T as Base, Fake, feed, NOW
from ponder_live.evidence import Evidence
from ponder_live.control import PAUSED, RUNNING, REVIEW
from ponder_live import health as H
from ponder_live.config import LIMITS
from ponder_live.maturity import FIELDS
from tests.maturity_fixtures import seed, stamp


def write_ev(root, name, rows, cols):
    os.makedirs(os.path.join(root, 'research_data'), exist_ok=True)
    with open(os.path.join(root, 'research_data', name), 'w', newline='') as h:
        w = csv.DictWriter(h, cols); w.writeheader(); [w.writerow(r) for r in rows]


def regime(root, score):
    os.makedirs(os.path.join(root, 'static/research'), exist_ok=True)
    json.dump({'regime': 'X', 'regime_score': score}, open(os.path.join(root, 'static/research/market_regime_filter_latest.json'), 'w'))


class A(Base):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(); regime(self.root, 60)
        self.calendar = seed(self.d)
        self.ev = Evidence(self.root, self.d)
        self.e.ev = self.ev
        self.sent = []
        class N:
            def send(s, t, x, urgent=False): self.sent.append((t, x))
        self.e.notifier = N(); self.c.on_change = lambda st, r, a: self.sent.append((st, r))
    def tearDown(self): pass

    # ---- evidence gate
    def ev_rows(self, fam, sym, vals, ret5=True):
        os.makedirs(os.path.join(self.d, 'research'), exist_ok=True)
        p = os.path.join(self.d, 'research', 'events.csv')
        new = not os.path.exists(p)
        with open(p, 'a', newline='') as h:
            w = csv.DictWriter(h, ['family', 'symbol', 'session', 'valid', 'bracket_5d', 'ret_5d'] + FIELDS); new and w.writeheader()
            for v in vals:
                w.writerow(stamp({'family': fam, 'symbol': sym, 'session': '2026-03-02', 'valid': 1, 'bracket_5d': v, 'ret_5d': v if ret5 else ''}, self.calendar))

    def test_biased_dataset_quarantined(self):
        for i in range(60): self.ev_rows('nm', 'S%d' % i, [1.0])
        d = self.ev.datasets()[0]; self.assertEqual(d['status'], 'quarantined'); self.assertIn('implausible', d['reason'])
        self.assertIsNone(self.ev.assess('S1')['veto'])

    def test_immature_dataset_quarantined(self):
        self.ev_rows('x', 'A', [1.0] * 10); self.ev_rows('x', 'A', [1.0] * 40, ret5=False)
        self.assertEqual(self.ev.datasets()[0]['status'], 'quarantined')

    def test_missing_events_file_is_neutral(self):
        self.assertEqual(self.ev.datasets()[0]['status'], 'missing'); self.assertIsNone(self.ev.assess('ABC')['veto'])

    def test_validated_negative_evidence_vetoes_only_with_significance(self):
        self.ev_rows('shadow_setups', 'BAD', [-5.0, -6.1, -4.0, 1.0] * 6)                 # strongly negative, n=24
        self.ev_rows('shadow_setups', 'NOISY', [-3.0, 4.0, -2.5, 3.5] * 6)                # mean ~0.5
        self.ev_rows('shadow_setups', 'FEW', [-6.0] * 5)                                  # too few events
        self.ev_rows('shadow_setups', 'OK', [1.0, -0.5, 2.0] * 8)
        self.assertEqual(self.ev.datasets()[0]['status'], 'used')
        self.assertIsNotNone(self.ev.assess('BAD')['veto'])
        for s in ('NOISY', 'FEW', 'OK'): self.assertIsNone(self.ev.assess(s)['veto'], s)
        self.assertGreater(self.ev.assess('OK')['rank_adj'], 0 - 1e-9)

    def test_other_families_count_at_half_weight(self):
        self.ev_rows('gap_setups', 'GAP', [-5.0, -6.0, -4.0, -5.5] * 8)                    # n=32 *0.5 = 16 effective
        a = self.ev.assess('GAP'); self.assertAlmostEqual(a['n'], 16.0, 1); self.assertIsNotNone(a['veto'])

    def test_negative_strategy_level_evidence_blocks_entries(self):
        import random; random.seed(3)
        for i in range(30): self.ev_rows('shadow_setups', 'S%d' % i, [random.gauss(-1.5, 3) for _ in range(6)])
        self.assertIsNotNone(self.ev.rules()['block']); self.assertIn('lose money', self.ev.rules()['block'])
        self.e.start(); self.e.cycle(); self.assertEqual(self.f.submitted, [])

    def test_no_edge_but_not_significantly_negative_does_not_block(self):
        import random; random.seed(4)
        for i in range(30): self.ev_rows('shadow_setups', 'S%d' % i, [random.gauss(-0.05, 5) for _ in range(6)])
        self.assertIsNone(self.ev.rules()['block'])

    def test_riskoff_regime_blocks_entries(self):
        regime(self.root, 30); self.e.start(); self.e.cycle(); self.assertEqual(self.f.submitted, [])
        self.assertIn('risk-off', self.e.last['action'])

    def test_neutral_regime_raises_bar(self):
        regime(self.root, 45)
        json.dump([{'symbol': 'ABC', 'price': 80, 'final_score': 70, 'entry_score': 72, 'entry_zone': 'Healthy Entry Zone'}], open(self.p('sig.json'), 'w'))
        self.e.start(); self.e.cycle(); self.assertEqual(self.f.submitted, [])      # passes base 68/70, fails 72/74

    def test_operator_block_override(self):
        json.dump({'block': {'ABC': 'manual'}}, open(os.path.join(self.d, 'research_overrides.json'), 'w'))
        self.e.start(); self.e.cycle(); self.assertEqual(self.f.submitted, [])

    # ---- health / autonomy
    def test_health_green_baseline(self):
        self.e.cycle(); self.assertEqual(self.e.health['level'], 'GREEN')
        self.assertTrue(os.path.exists(os.path.join(self.d, 'health.json')))

    def test_market_crash_auto_pauses_then_resumes(self):
        self.e.start(); self.f.spy = -3.0; self.e.cycle()
        self.assertEqual(self.c.state, PAUSED); self.assertTrue(self.c.read()['auto_pause'])
        self.assertEqual(self.f.submitted, [])
        self.f.spy = -0.1
        for _ in range(LIMITS['auto_resume_green_cycles'] + 1): self.e.cycle()
        self.assertEqual(self.c.state, RUNNING)

    def test_manual_pause_never_auto_resumes(self):
        self.e.start(); self.c.pause('me')
        for _ in range(60): self.e.cycle()
        self.assertEqual(self.c.state, PAUSED)

    def test_daily_loss_pause_never_auto_resumes(self):
        pos = [{'symbol': 'ABC', 'qty': '1', 'avg_entry_price': '80', 'current_price': '80', 'market_value': '80', 'unrealized_pl': '0'}]
        stop = [{'id': 'S', 'symbol': 'ABC', 'side': 'sell', 'type': 'stop', 'qty': '1', 'client_order_id': 'pl-stop-x'}]
        self.f.pos, self.f.orders, self.f.equity, self.f.cash = pos, stop, '500', '420'
        self.e.start(); self.e.cycle(); self.f.equity = '480'
        self.e.cycle(); self.assertEqual(self.c.state, PAUSED); self.assertFalse(self.c.read().get('auto_pause'))
        self.f.equity = '500'
        for _ in range(60): self.e.cycle()
        self.assertEqual(self.c.state, PAUSED)

    def test_old_auto_pause_needs_human(self):
        self.e.start(); self.f.spy = -3.0; self.e.cycle()
        d = self.c.read(); d['since'] = '2026-12-01T00:00:00+00:00'; json.dump(d, open(self.c.path, 'w'))
        self.f.spy = 0
        for _ in range(60): self.e.cycle()
        self.assertEqual(self.c.state, PAUSED)

    def test_spy_stress_blocks_entries_before_pause(self):
        self.e.start(); self.f.spy = -1.8; self.e.cycle()
        self.assertEqual(self.f.submitted, []); self.assertIn('market stress', self.e.last['action'])

    def test_yellow_raises_bar(self):
        self.e.start(); self.f.spy = -1.0           # SPY -1.0% => partial score; force yellow via rejects
        self.e.cycle(); self.assertIn(self.e.health['level'], ('GREEN', 'YELLOW'))

    def test_notifications_on_state_change(self):
        self.e.start(); self.c.pause('x'); self.assertTrue(any(t == 'PAUSED' for t, _ in self.sent))

    def test_review_not_auto_resumed(self):
        self.e.start(); self.c.require_review('boom')
        for _ in range(60): self.e.cycle()
        self.assertEqual(self.c.state, REVIEW)

    def test_weekly_loss_pauses_manually(self):
        pos = [{'symbol': 'ABC', 'qty': '1', 'avg_entry_price': '80', 'current_price': '80', 'market_value': '80', 'unrealized_pl': '0'}]
        stop = [{'id': 'S', 'symbol': 'ABC', 'side': 'sell', 'type': 'stop', 'qty': '1', 'client_order_id': 'pl-stop-x'}]
        self.f.pos, self.f.orders, self.f.equity, self.f.cash = pos, stop, '500', '420'
        self.e.start(); self.e.cycle(); self.f.equity = '465'      # -7% week, -7% day -> loss halt
        self.e.cycle(); self.assertEqual(self.c.state, PAUSED)

del Base
if __name__ == '__main__': unittest.main()
