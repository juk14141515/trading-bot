import unittest
from decimal import Decimal as D
from ponder_live.sizing import ramp_scale, plan_entry
from ponder_live.config import LIMITS

def T(n, pnl=1.0, ret=1.0): return [dict(pnl=pnl, ret_pct=ret)] * n

class R(unittest.TestCase):
    def test_half_until_ten(self):
        self.assertEqual(ramp_scale([], 500)[0], D('0.5')); self.assertEqual(ramp_scale(T(9), 500)[0], D('0.5'))
    def test_full_when_results_hold(self):
        self.assertEqual(ramp_scale(T(10), 500)[0], D(1))
    def test_stays_half_when_weak(self):
        self.assertEqual(ramp_scale(T(10, pnl=-2, ret=-2), 500)[0], D('0.5'))
    def test_half_scale_halves_size(self):
        full = plan_entry('X', 50, 50, 500, 500, 500, 0, 0, LIMITS)['dollars']
        L2 = dict(LIMITS, risk_per_trade_pct=LIMITS['risk_per_trade_pct']/2, max_position_pct=LIMITS['max_position_pct']/2)
        half = plan_entry('X', 50, 50, 500, 500, 500, 0, 0, L2)['dollars']
        self.assertLess(half, full)
    def test_deposit_scales_size_and_not_counted_as_profit(self):
        import tempfile, os
        from ponder_live.risk import RiskState
        r = RiskState(os.path.join(tempfile.mkdtemp(), 'r.json'))
        r.update(500, 500, 'x', '2026-12-14'); k = r.update(1500, 1500, 'x', '2026-12-14')
        self.assertEqual(k['day_loss_pct'], 0); self.assertEqual(D(r.s['flows']), 1000)
        a = plan_entry('X', 50, 50, 500, 500, 500, 0, 0, LIMITS)['qty']; b = plan_entry('X', 50, 50, 1500, 1500, 1500, 0, 0, LIMITS)['qty']
        self.assertGreater(b, a)
