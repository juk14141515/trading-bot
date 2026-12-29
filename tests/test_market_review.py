import csv,hashlib,json,sqlite3,tempfile,unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import market_review as review

NY=ZoneInfo('America/New_York')
NOW=datetime(2026,12,22,23,1,tzinfo=timezone.utc).timestamp()


def seed_calendar(home,now=NOW):
    dates=['2026-12-14','2026-12-15','2026-12-16','2026-12-17','2026-12-18','2026-12-21','2026-12-22']
    payload=dict(schema=1,source='alpaca-calendar',start=dates[0],end=dates[-1],fetched_at=now,
                 sessions=[dict(date=d,open=datetime.fromisoformat(d+'T09:30:00').replace(tzinfo=NY).timestamp(),
                                close=datetime.fromisoformat(d+'T16:00:00').replace(tzinfo=NY).timestamp()) for d in dates])
    p=home/'data/research/calendar.json';p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(payload))
    return review.calendar(home,now)


class Review(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.home=self.root/'home';self.cal=seed_calendar(self.home)
        self.bars=[dict(d=d,o=100,h=110,l=98,c=105,v=1000) for d in self.cal.sessions]
        self.event=dict(observed_at=self.cal.records['2026-12-14']['open']+60,reference_price=99)

    def test_horizon_does_not_mature_early_when_stop_touched(self):
        self.bars[1].update(l=90,c=92)
        early=self.cal.records['2026-12-16']['close']+7201
        cal=seed_calendar(self.home,early)
        outcome=review.modeled_outcome(self.event,self.bars,cal,early)
        self.assertEqual(outcome['status'],'pending_full_five_session_horizon')
        self.assertEqual(outcome['entry_session'],'2026-12-15')
        self.assertEqual(outcome['horizon_end'],'2026-12-21')

    def test_model_uses_future_open_and_conservative_same_bar_stop(self):
        self.bars[1].update(h=115,l=90,c=110)
        outcome=review.modeled_outcome(self.event,self.bars,self.cal,NOW)
        self.assertEqual(outcome['status'],'modeled_matured')
        self.assertEqual(outcome['reference_entry'],100)
        self.assertEqual(outcome['exit_reason'],'stop_touch')
        self.assertAlmostEqual(outcome['proxy_return_pct'],-6.1)

    def test_calendar_completion_does_not_make_unobserved_prices_final(self):
        early=self.cal.records['2026-12-16']['close']+7201
        self.assertEqual(review.modeled_outcome(self.event,self.bars,self.cal,early)['status'],'pending_full_five_session_horizon')

    def test_missing_completed_price_withholds_result(self):
        result=review.modeled_outcome(self.event,[b for b in self.bars if b['d']!='2026-12-18'],self.cal,NOW)
        self.assertEqual(result['status'],'withheld_missing_session_bars')

    def test_exact_open_time_does_not_use_already_passed_open(self):
        event=dict(self.event,observed_at=self.cal.records['2026-12-14']['open'])
        self.assertEqual(review.modeled_outcome(event,self.bars,self.cal,NOW)['entry_session'],'2026-12-15')

    def test_observations_are_first_seen_not_backdated_and_deduplicate(self):
        report=dict(updated_at=1000,decisions=[dict(symbol='ABC',decision='candidate',reason='Trend and entry qualify')])
        rows=[dict(symbol='ABC',price=100,final_score=78,entry_score=75,daily_bar_asof='2026-12-14')]
        store=self.root/'observations'
        with patch.object(review.time,'time',return_value=1005):review.record_observations(report,rows,store)
        with patch.object(review.time,'time',return_value=1010):review.record_observations(report,rows,store)
        seen=review.observations('ABC',store)
        self.assertEqual(len(seen),1)
        self.assertEqual(seen[0]['observed_at'],1005)
        self.assertEqual(seen[0]['source_reported_at'],1000)
        with patch.object(review.time,'time',return_value=900),self.assertRaises(ValueError):review.record_observations(report,rows,store)

    def test_read_only_live_fill_matching_preserves_ledger_and_original_plan(self):
        path=self.home/'data/fills.sqlite3'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE plans(cid TEXT,expected REAL,stop REAL,take REAL,score REAL,entry_score REAL)')
            db.execute('INSERT INTO plans VALUES(?,?,?,?,?,?)',('buy',100,94,112,78,75))
            db.execute('CREATE TABLE fills(symbol TEXT,side TEXT,kind TEXT,qty REAL,price REAL,filled_ts REAL,filled_at TEXT,cid TEXT)')
            for side,qty,price,stamp,cid in [('buy',2,100,NOW-3600,'buy'),('sell',1,110,NOW-1800,'sell1'),('sell',1,95,NOW-60,'sell2')]:
                db.execute('INSERT INTO fills VALUES(?,?,?,?,?,?,?,?)',('ABC',side,'entry' if side=='buy' else 'other_exit',qty,price,stamp,datetime.fromtimestamp(stamp,timezone.utc).isoformat(),cid))
        before=hashlib.sha256(path.read_bytes()).hexdigest();result=review.actual_fills('ABC',self.home)
        self.assertEqual(result['status'],'available');self.assertEqual(result['gross_pnl'],5)
        self.assertEqual(len(result['matches']),2);self.assertEqual(result['open_lots'],[])
        self.assertEqual(result['fills'][0]['recorded_plan']['score'],78)
        self.assertIsNone(result['fills'][1]['recorded_plan'])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),before)
        truncated=review.actual_fills('ABC',self.home,limit=1)
        self.assertEqual(truncated['outcome_status'],'withheld_incomplete_ledger_or_chronology')
        self.assertIsNone(truncated['gross_pnl'])
        self.assertEqual(truncated['matches'],[])

    def test_missing_fill_ledger_is_unavailable_not_zero_performance(self):
        result=review.actual_fills(home=self.home)
        self.assertEqual(result['status'],'unavailable')
        self.assertNotIn('gross_pnl',result)

    def test_candles_use_only_completed_observed_history(self):
        store=self.home/'data/research/bars';store.mkdir()
        data=dict(fetched_at=NOW,bars=self.bars+[dict(self.bars[-1],d='2026-12-23')])
        (store/'ABC.json').write_text(json.dumps(data))
        rows,source,cal=review.history('ABC',self.home,self.root/'missing',NOW)
        self.assertEqual(rows[-1]['d'],'2026-12-22')
        self.assertEqual(len(rows),7)
        self.assertFalse(source['live_quote'])
        with self.assertRaises(ValueError):review.history('../secret',self.home,self.root,NOW)

    def test_historical_proxy_requires_the_real_maturity_attestation(self):
        horizon=self.cal.horizon('2026-12-14')
        row=dict(family='shadow_setups',symbol='ABC',session='2026-12-14',valid='1',maturity_version='1',
                 horizon_end=horizon[-1],outcome_observed_at=NOW-10,calendar_digest=self.cal.digest,ret_5d=2,bracket_5d=1.9)
        path=self.home/'data/research/events.csv'
        with path.open('w',newline='') as handle:
            writer=csv.DictWriter(handle,fieldnames=list(row));writer.writeheader();writer.writerow(row);writer.writerow(dict(row,symbol='BAD',maturity_version='0'))
        result=review.historical_examples(self.home,NOW)
        self.assertEqual(result['matured'],1)
        self.assertEqual(result['pending_or_unattested'],1)
        self.assertIn('not a live fill',result['examples'][0]['source'])

    def test_moving_averages_do_not_use_future_candles(self):
        rows=[dict(d=str(i),o=i+100,h=i+101,l=i+99,c=i+100,v=100) for i in range(60)]
        first,_=review.trends(rows);later,_=review.trends(rows+[dict(rows[-1],d='future',c=999,h=1000)])
        self.assertEqual(first[30]['sma20'],later[30]['sma20'])
        self.assertEqual(first[-1]['sma200'],None)

    def test_review_routes_are_authenticated(self):
        from flask import Flask
        from new_ponder_site.research_team_views import register
        app=Flask('review-test',template_folder=str(review.ROOT/'new_ponder_site/templates'));app.secret_key='offline-test';register(app)
        client=app.test_client();self.assertEqual(client.get('/api/research/review').status_code,401)
        self.assertEqual(client.get('/command/review').status_code,302)
        with client.session_transaction() as session:session['authenticated']=True
        self.assertEqual(client.get('/command/review').status_code,200)
        self.assertEqual(client.get('/api/research/review/BAD:PATH').status_code,400)


if __name__=='__main__':unittest.main()
