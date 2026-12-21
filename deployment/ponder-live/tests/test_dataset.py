import csv, json, os, tempfile, unittest
from datetime import datetime, timezone
from ponder_live import dataset as ds
from tests.maturity_fixtures import calendar

DAYS = ['2026-03-02', '2026-03-03', '2026-03-04', '2026-03-05', '2026-03-06', '2026-03-09', '2026-03-10']


def bar(d, o, h, l, c):
    return {'d': d, 'o': o, 'h': h, 'l': l, 'c': c}


class FakeBars:
    def __init__(self, data):
        self.data, self.errors = data, []
        self.observed_at = {symbol: datetime(2026, 3, 11, tzinfo=timezone.utc).timestamp() for symbol in data}

    def load(self, *a):
        pass


def flat(sym_closes):
    return {d: bar(d, c, c * 1.01, c * 0.99, c) for d, c in zip(DAYS, sym_closes)}


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.makedirs(f'{self.tmp}/research_data')
        self.now = lambda: datetime(2026, 3, 11, tzinfo=timezone.utc).timestamp()

    def write(self, name, rows):
        with open(f'{self.tmp}/research_data/{name}', 'w', newline='') as h:
            w = csv.DictWriter(h, fieldnames=list(rows[0]))
            w.writeheader(); w.writerows(rows)

    def run_build(self, bars):
        return ds.build(self.tmp, f'{self.tmp}/out', 'k', 's', bars=FakeBars(bars), now_fn=self.now, calendar=calendar(self.now())[1]), \
            list(csv.DictReader(open(f'{self.tmp}/out/events.csv')))

    def test_outcomes_match_bars_and_pending_stays_blank(self):
        self.write('shadow_setups.csv', [{'timestamp': '2026-03-05T15:00:00+00:00', 'symbol': 'AAA', 'score': 75, 'entry_price': 100, 'market_regime': 'open'}])
        aaa = flat([100, 100, 100, 100, 102, 103, 104])
        spy = flat([500] * 7)
        m, ev = self.run_build({'AAA': aaa, 'SPY': spy})
        e = ev[0]
        self.assertEqual(e['valid'], '1'); self.assertEqual(e['session'], '2026-03-05'); self.assertEqual(e['in_session'], '1')
        self.assertAlmostEqual(float(e['ret_1d']), 2 - ds.COST_PCT, 3)
        self.assertAlmostEqual(float(e['ret_3d']), 4 - ds.COST_PCT, 3)
        self.assertEqual(e['ret_5d'], '')   # only 3 sessions after the signal exist so far

    def test_stop_and_target_logic(self):
        self.write('shadow_setups.csv', [{'timestamp': '2026-03-03T15:00:00+00:00', 'symbol': 'AAA', 'score': 75, 'entry_price': 100, 'market_regime': ''},
                                          {'timestamp': '2026-03-03T15:00:00+00:00', 'symbol': 'BBB', 'score': 75, 'entry_price': 100, 'market_regime': ''},
                                          {'timestamp': '2026-03-03T15:00:00+00:00', 'symbol': 'CCC', 'score': 75, 'entry_price': 100, 'market_regime': ''}])
        a = flat([100] * 7); a['2026-03-04'] = bar('2026-03-04', 100, 101, 93, 99)           # stop touched
        b = flat([100] * 7); b['2026-03-05'] = bar('2026-03-05', 100, 113, 99, 110)           # target touched
        c = flat([100] * 7); c['2026-03-04'] = bar('2026-03-04', 100, 113, 93, 100)           # both same day -> stop
        m, ev = self.run_build({'AAA': a, 'BBB': b, 'CCC': c, 'SPY': flat([500] * 7)})
        r = {e['symbol']: e for e in ev}
        self.assertEqual((r['AAA']['bracket_exit'], float(r['AAA']['bracket_5d'])), ('stop', -6 - ds.COST_PCT))
        self.assertEqual((r['BBB']['bracket_exit'], float(r['BBB']['bracket_5d'])), ('target', 12 - ds.COST_PCT))
        self.assertEqual(r['CCC']['bracket_exit'], 'stop')

    def test_gap_through_stop_uses_open(self):
        self.write('shadow_setups.csv', [{'timestamp': '2026-03-03T15:00:00+00:00', 'symbol': 'AAA', 'score': 75, 'entry_price': 100, 'market_regime': ''}])
        a = flat([100] * 7); a['2026-03-04'] = bar('2026-03-04', 90, 91, 88, 89)
        m, ev = self.run_build({'AAA': a, 'SPY': flat([500] * 7)})
        self.assertAlmostEqual(float(ev[0]['bracket_5d']), -10 - ds.COST_PCT, 3)

    def test_bad_rows_are_counted_not_silent_and_dedup(self):
        self.write('shadow_setups.csv', [
            {'timestamp': '2026-03-03T15:00:00+00:00', 'symbol': 'AAA', 'score': 75, 'entry_price': 100, 'market_regime': ''},
            {'timestamp': '2026-03-03T17:00:00+00:00', 'symbol': 'AAA', 'score': 80, 'entry_price': 100, 'market_regime': ''},   # same session
            {'timestamp': '2026-03-03T15:00:00+00:00', 'symbol': 'BTC/USD', 'score': 75, 'entry_price': 100, 'market_regime': ''},
            {'timestamp': '2026-03-03T15:00:00+00:00', 'symbol': 'ZZZ', 'score': 75, 'entry_price': 999, 'market_regime': ''},   # price nowhere near bars
            {'timestamp': '2026-03-03T15:00:00+00:00', 'symbol': 'AAA', 'score': 75, 'entry_price': '', 'market_regime': ''}])
        m, ev = self.run_build({'AAA': flat([100] * 7), 'ZZZ': flat([50] * 7), 'SPY': flat([500] * 7)})
        s = m['sources']['shadow_setups']
        self.assertEqual(len([e for e in ev if e['symbol'] == 'AAA']), 1)
        self.assertEqual(s['unusable'], {'not an equity symbol': 1, 'missing entry price': 1})
        self.assertEqual(s['rejected'], {"entry price outside that session's range": 1})

    def test_unrecognised_schema_reported_and_new_family_picked_up(self):
        self.write('weird_setups.csv', [{'foo': 1, 'bar': 2}])
        self.write('newidea_setups.csv', [{'timestamp': '2026-03-03 00:00:00', 'symbol': 'AAA', 'score': 70, 'entry_price': 100}])
        m, ev = self.run_build({'AAA': flat([100] * 7), 'SPY': flat([500] * 7)})
        self.assertIn('unrecognised', m['sources']['weird_setups']['error'])
        self.assertEqual(ev[0]['family'], 'newidea_setups'); self.assertEqual(ev[0]['in_session'], '0')

    def test_premarket_and_weekend_use_prior_session(self):
        sessions = DAYS
        pre = datetime(2026, 3, 4, 11, 0, tzinfo=timezone.utc)     # 06:00 ET Wednesday
        self.assertEqual(sessions[ds.base_session(sessions, pre)[0]], '2026-03-03')
        sat = datetime(2026, 3, 7, 15, 0, tzinfo=timezone.utc)
        self.assertEqual(sessions[ds.base_session(sessions, sat)[0]], '2026-03-06')


if __name__ == '__main__':
    unittest.main()
