import json, os, tempfile, unittest
from ponder_live import tuning as t
from ponder_live.config import LIMITS

def tr(score, r): return dict(score=score, ret_pct=r)

class T(unittest.TestCase):
    def test_too_few_trades_no_proposal(self):
        self.assertFalse(t.analyse([tr(69, -1)] * 10, 68, 70)['propose'])
    def test_proposes_raise_when_band_loses(self):
        trades = [tr(69, -1.5)] * 10 + [tr(80, 1.0)] * 12
        r = t.analyse(trades, 68, 70)
        self.assertTrue(r['propose']); self.assertEqual((r['min_final_score'], r['min_entry_score']), (70, 72))
    def test_no_proposal_when_band_wins(self):
        self.assertFalse(t.analyse([tr(69, 1.0)] * 10 + [tr(80, 0.5)] * 12, 68, 70)['propose'])
    def test_cap(self):
        r = t.analyse([tr(80, -1)] * 10 + [tr(90, 1)] * 12, 80, 80)
        self.assertFalse(r['propose'])
    def test_override_clamped_and_default(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, 'f.json')
        self.assertEqual(t.effective_floors(p), (68, 70))
        json.dump({'min_final_score': 99, 'min_entry_score': 10}, open(p, 'w'))
        self.assertEqual(t.effective_floors(p), (80, 66))
        json.dump({'min_final_score': 70, 'min_entry_score': 72}, open(p, 'w'))
        self.assertEqual(t.apply_overrides(LIMITS, p)['min_final_score'], 70)
    def test_corrupt_override_ignored(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, 'f.json'); open(p, 'w').write('{bad')
        self.assertEqual(t.effective_floors(p), (68, 70))
