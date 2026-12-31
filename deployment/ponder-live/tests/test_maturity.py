import copy
import csv
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from ponder_live import dataset, promotion
from ponder_live.evidence import Evidence
from ponder_live.maturity import Calendar, MaturityError, PUBLICATION_BUFFER
from ponder_live.maturity_calendar import refresh
from tests.maturity_fixtures import calendar, stamp
from tests import test_live as live_fixture


def utc(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()


class Finality(unittest.TestCase):
    def setUp(self):
        self.now = utc('2026-12-24T18:00:00Z')  # 13:00 ET early close
        self.payload, _ = calendar(self.now)
        self.payload['sessions'] = [r for r in self.payload['sessions'] if r['date'] != '2026-12-25']
        self.record = next(r for r in self.payload['sessions'] if r['date'] == '2026-12-24')
        self.record['close'] = self.now

    def test_actual_early_close_and_publication_buffer(self):
        cal = Calendar(self.payload, self.now + PUBLICATION_BUFFER - 1)
        self.assertEqual(cal.completed_through(), '2026-12-23')
        cal = Calendar(self.payload, self.now + PUBLICATION_BUFFER)
        self.assertEqual(cal.completed_through(), '2026-12-24')

    def test_holiday_weekend_and_five_sessions_not_elapsed_days(self):
        cal = Calendar(self.payload, self.now)
        self.assertEqual(cal.horizon('2026-12-23'), ['2026-12-24', '2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31'])

    def test_stale_future_duplicate_unsorted_nonfinite_calendar(self):
        for mutate in (
            lambda p: p.update(fetched_at=self.now - 72*3600 - 1),
            lambda p: p.update(fetched_at=self.now + 301),
            lambda p: p['sessions'].append(p['sessions'][-1]),
            lambda p: p['sessions'].reverse(),
            lambda p: p['sessions'][0].update(close=float('nan')),
            lambda p: p.update(end='2026-12-20'),
        ):
            payload = copy.deepcopy(self.payload); mutate(payload)
            with self.subTest(mutate=mutate), self.assertRaises(MaturityError): Calendar(payload, self.now)

    def test_complete_horizon_requires_valid_bars_observed_after_close(self):
        cal = Calendar(self.payload, self.now + PUBLICATION_BUFFER)
        row = dict(session='2026-12-17', valid=1, ret_5d=1, bracket_5d=1)
        bars = {d: dict(o=100, h=101, l=99, c=100) for d in cal.horizon(row['session'])}
        self.assertEqual(cal.attest(row, bars, self.now - 1), {})
        row.update(cal.attest(row, bars, cal.now))
        self.assertTrue(cal.accepts(row))
        bars.pop('2026-12-22')
        self.assertEqual(cal.attest(row, bars, cal.now), {})

    def test_consumer_rejects_unfinished_forged_or_nonfinite_returns(self):
        cal = Calendar(self.payload, self.now)
        base = stamp(dict(session='2026-12-16', valid=1, ret_5d=1, bracket_5d=1), cal)
        self.assertTrue(cal.accepts(base))
        for change in ({'ret_5d': ''}, {'bracket_5d': 'nan'}, {'ret_5d': 'inf'},
                       {'horizon_end': '2026-12-22'}, {'calendar_digest': 'wrong'},
                       {'outcome_observed_at': self.now + 10}, {'outcome_observed_at': self.now - 86400*10},
                       {'maturity_version': ''}, {'session': '2026-12-17'}):
            with self.subTest(change=change): self.assertFalse(cal.accepts({**base, **change}))

    def test_calendar_refresh_is_bounded_get_only_and_preserves_old_on_failure(self):
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        class Opener:
            def __init__(self): self.requests=[]
            def open(self, req, timeout):
                self.requests.append(req)
                records=[dict(date=r['date'], open='09:30', close='13:00' if r['date']=='2026-12-24' else '16:00')
                         for r in self_payload['sessions'] if '2026-12-17' <= r['date'] <= '2027-01-22']
                # Intentionally incomplete coverage must be rejected.
                return Response(json.dumps(records).encode())
        self_payload=self.payload
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'calendar.json'; path.write_text('previous')
            opener=Opener()
            with self.assertRaises(MaturityError): refresh(path,'fake-key','fake-secret',self.now,opener)
            self.assertEqual(path.read_text(),'previous')
            self.assertEqual(opener.requests[0].get_method(),'GET')
            self.assertTrue(opener.requests[0].full_url.startswith('https://paper-api.alpaca.markets/v2/calendar?'))

    def test_early_stop_remains_pending_and_missing_bar_does_not_skip_session(self):
        days=['2026-12-16','2026-12-17','2026-12-18','2026-12-21','2026-12-22','2026-12-23']
        bars={d:dict(o=100,h=101,l=99,c=100) for d in days}
        bars[days[1]]['l']=90
        partial=dataset.outcomes(bars,days,0,100,True,days[2])
        self.assertIsNotNone(partial['bracket_5d']);self.assertIsNone(partial['ret_5d'])
        bars.pop(days[2])
        self.assertIsNone(dataset.outcomes(bars,days,0,100,True,days[-1])['ret_5d'])

    def test_curator_does_not_promote_a_preclose_cached_bar_when_clock_advances(self):
        payload, cal=calendar(utc('2026-03-10T23:00:00Z'))
        days=cal.sessions[cal.index['2026-03-03']:cal.index['2026-03-10']+1]
        class CachedBars:
            data={'AAA':{d:dict(o=100,h=101,l=99,c=100) for d in days}}
            errors=[]
            observed_at={'AAA':utc('2026-03-10T17:00:00Z')}
            def load(self,*args): pass
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'research_data').mkdir()
            (root/'research_data/shadow_setups.csv').write_text('timestamp,symbol,entry_price\n2026-03-03T15:00:00Z,AAA,100\n')
            bars=CachedBars()
            manifest=dataset.build(tmp,str(root/'out'),'','',bars=bars,now_fn=lambda:cal.now,calendar=cal)
            self.assertEqual(manifest['events_matured'],0)
            with (root/'out/events.csv').open() as h: row=next(csv.DictReader(h))
            self.assertEqual(row['ret_5d'],'');self.assertFalse(cal.accepts(row))
            bars.observed_at['AAA']=cal.now
            manifest=dataset.build(tmp,str(root/'out'),'','',bars=bars,now_fn=lambda:cal.now,calendar=cal)
            self.assertEqual(manifest['events_matured'],1)
            with (root/'out/events.csv').open() as h: row=next(csv.DictReader(h))
            self.assertTrue(cal.accepts(row))

    def test_replay_does_not_silently_use_elapsed_days_or_neutral_gates(self):
        from ponder_live.replay import PIT
        with self.assertRaisesRegex(MaturityError,'verified calendar'):
            PIT([],[]).at('2026-12-28')

    def test_invalid_duplicate_or_non_numeric_price_cache_is_withheld(self):
        good=dict(d='2026-12-18',o=100,h=101,l=99,c=100)
        for bars in ([good,good], [{**good,'c':'100'}], [{**good,'c':float('inf')}], [{k:v for k,v in good.items() if k!='c'}]):
            with self.subTest(bars=bars), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp)/'AAA.json').write_text(json.dumps(dict(start='2026-01-01',fetched_at=self.now,bars=bars)))
                def unavailable(*args): raise OSError('offline fixture')
                loader=dataset.Bars(tmp,fetch=unavailable,now_fn=lambda:self.now)
                loader.load(['AAA'],'2026-01-01','2026-12-24')
                self.assertEqual(loader.data['AAA'],{})
                self.assertTrue(loader.errors)

    def test_reader_requires_rebuild_and_fails_closed_on_missing_calendar(self):
        with tempfile.TemporaryDirectory() as tmp:
            research=Path(tmp)/'research';research.mkdir()
            (research/'events.csv').write_text('valid,family,bracket_5d\n1,shadow_setups,12\n')
            ev=Evidence(tmp,tmp,now_fn=lambda:self.now)
            self.assertIn('finality unavailable',ev.rules()['block'])
            (research/'calendar.json').write_text(json.dumps(self.payload))
            self.assertEqual(ev.datasets()[0]['status'],'quarantined')
            with self.assertRaisesRegex(MaturityError,'Legacy'):
                promotion._load(str(research/'events.csv'),calendar=Calendar(self.payload,self.now))
            result=promotion.evaluate(str(research/'events.csv'),str(research/'promotion.json'),str(research/'approved.json'))
            self.assertTrue(result['maturity_error']); self.assertEqual(result['families'],{})

    def test_evidence_cache_invalidates_when_calendar_expires_without_csv_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            research=Path(tmp)/'research';research.mkdir()
            (research/'calendar.json').write_text(json.dumps(self.payload))
            with (research/'events.csv').open('w') as h:
                w=csv.DictWriter(h,fieldnames=dataset.COLUMNS);w.writeheader()
                w.writerow(stamp(dict(valid=1,family='shadow_setups',symbol='AAA',session='2026-12-16',ts_utc='2026-12-16T15:00:00Z',ret_5d=1,bracket_5d=1),Calendar(self.payload,self.now)))
            clock=[self.now]; ev=Evidence(tmp,tmp,now_fn=lambda:clock[0])
            self.assertIsNone(ev.rules()['block'])
            clock[0]+=72*3600+1
            self.assertIn('finality unavailable',ev.rules()['block'])


class FractionalProtection(unittest.TestCase):
    def setUp(self):
        self.fixture=live_fixture.T('test_default_paused_no_entry');self.fixture.setUp()
        self.e=self.fixture.e;self.f=self.fixture.f

    def position(self,qty):
        self.f.pos=[dict(symbol='ABC',qty=qty,avg_entry_price='80',current_price='80',market_value='80',unrealized_pl='0')]

    def test_fractional_positions_fail_protection_checks_even_with_exact_stop(self):
        self.position('0.3125')
        self.f.orders=[dict(symbol='ABC',id='S',client_order_id='pl-stop-x',side='sell',type='stop',qty='0.3125')]
        checks=self.e.checks(self.e.snapshot())
        self.assertFalse(next(c for c in checks if c['name']=='Every position has exact stop protection')['ok'])

    def test_fractional_or_partial_fill_stays_manual_in_every_control_state(self):
        for state in ('PAUSED','RUNNING','REVIEW_REQUIRED'):
            with self.subTest(state=state):
                self.position('0.031003137')
                # Set only the temporary fixture state, never production controls.
                payload=self.e.c.read();payload['state']=state
                Path(self.e.c.path).write_text(json.dumps(payload))
                self.e.protect(self.e.snapshot())
                self.assertEqual(self.f.submitted,[])
                self.assertIn('fractional',self.e.c.read()['reason'])

    def test_expired_stop_and_restart_cannot_make_fractional_position_supported(self):
        self.position('0.5');self.f.orders=[]
        self.e.protect(self.e.snapshot());self.fixture.mk()
        self.fixture.e.protect(self.fixture.e.snapshot())
        self.assertEqual(self.f.submitted,[])
        self.assertIn('manual',self.fixture.c.read()['reason'])

    def test_partial_fractional_stop_shortfall_never_submits_zero_quantity(self):
        self.position('1')
        self.f.orders=[dict(symbol='ABC',id='S',client_order_id='pl-stop-x',side='sell',type='stop',qty='0.5')]
        self.e.protect(self.e.snapshot())
        self.assertEqual(self.f.submitted,[])
        self.assertIn('fractional stop shortfall',self.e.c.read()['reason'])

    def test_oversized_exit_conflict_does_not_add_another_stop(self):
        self.position('1')
        self.f.orders=[dict(symbol='ABC',id='S',client_order_id='pl-stop-x',side='sell',type='stop',qty='1.5')]
        self.e.protect(self.e.snapshot())
        self.assertEqual(self.f.submitted,[])
        self.assertIn('conflicting',self.e.c.read()['reason'])


class CuratorClockProgress(unittest.TestCase):
    def run_case(self,started,delay,observed_offset):
        payload,cal=calendar(started);clock=[started]
        days=cal.sessions[cal.index['2026-03-03']:cal.index['2026-03-10']+1]
        class SlowBars:
            data={'AAA':{d:dict(o=100,h=101,l=99,c=100) for d in days}}
            errors=[]
            observed_at={}
            def load(self,*args):
                clock[0]+=delay;self.observed_at['AAA']=started+observed_offset
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'research_data').mkdir()
            (root/'research_data/shadow_setups.csv').write_text('timestamp,symbol,entry_price\n2026-03-03T15:00:00Z,AAA,100\n')
            manifest=dataset.build(tmp,str(root/'out'),'','',bars=SlowBars(),now_fn=lambda:clock[0],calendar=cal)
            with (root/'out/events.csv').open() as stream:row=next(csv.DictReader(stream))
            return manifest,row
    def test_real_fetch_after_build_start_keeps_original_observation_and_matures(self):
        started=utc('2026-03-10T23:00:00Z');manifest,row=self.run_case(started,8,8)
        self.assertEqual(manifest['events_matured'],1)
        self.assertEqual(float(row['outcome_observed_at']),started+8)
    def test_future_dated_price_cache_is_still_rejected(self):
        manifest,row=self.run_case(utc('2026-03-10T23:00:00Z'),8,3600)
        self.assertEqual(manifest['events_matured'],0)
    def test_later_processing_does_not_make_prebuffer_prices_final(self):
        manifest,row=self.run_case(utc('2026-03-10T21:59:55Z'),10,0)
        self.assertEqual(manifest['events_matured'],0)
