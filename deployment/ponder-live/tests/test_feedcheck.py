import datetime as dt, unittest
from ponder_live import feedcheck as f
U = dt.timezone.utc
class T(unittest.TestCase):
    def test_weekend_and_offhours_skip(self):
        self.assertIsNone(f.check(dt.datetime(2026,12,12,15,0,tzinfo=U), 0))
        self.assertIsNone(f.check(dt.datetime(2026,12,14,10,0,tzinfo=U), 0))
    def test_stale_and_fresh(self):
        n = dt.datetime(2026,12,14,15,0,tzinfo=U)
        self.assertGreater(f.check(n, n.timestamp()-3600), 1200)
        self.assertEqual(f.check(n, n.timestamp()-60), 0)
