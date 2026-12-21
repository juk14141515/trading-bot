import csv
from datetime import datetime,timezone
from decimal import Decimal as D
import json
import os
from pathlib import Path
import tempfile
import unittest

from gate_audit.analysis import completed_horizon,legacy_summary,load_limits,purged_summary,reference_outcome,sizing_example,verify_snapshot
import hashlib
from gate_audit.forward import capture,SOURCE_NAMES

CONFIG="LIMITS={'stop_loss_pct':D('0.06'),'risk_per_trade_pct':D('0.015'),'max_position_pct':D('0.30'),'max_gross_pct':D('0.60'),'min_order_dollars':D('25'),'min_final_score':68,'min_entry_score':70,'yellow_bump':3}"


class GateAudit(unittest.TestCase):
    def test_authenticated_audit_refresh_changes_etag(self):
        from flask import Flask
        from new_ponder_site.research_team_views import register
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);report=root/'team.json'
            report.write_text(json.dumps({'version':1,'last_tick':__import__('time').time(),'roles':[]}))
            (root/'audit.json').write_text(json.dumps({'version':1,'conclusion':'review required'}))
            app=Flask(__name__);app.secret_key='test-only';register(app,report,audit_root=root);client=app.test_client()
            self.assertEqual(client.get('/api/research/team').status_code,401)
            with client.session_transaction() as session:session['authenticated']=True
            first=client.get('/api/research/team');self.assertEqual(first.json['gate_audit']['audit']['conclusion'],'review required')
            (root/'forward.json').write_text(json.dumps({'version':1,'publications_observed':1}))
            second=client.get('/api/research/team',headers={'If-None-Match':first.headers['ETag']})
            self.assertEqual(second.status_code,200);self.assertEqual(second.json['gate_audit']['forward']['publications_observed'],1)

    def test_strict_maturity_rejects_early_exit_and_partial_fifth_session(self):
        calendar=['2026-12-14','2026-12-15','2026-12-16','2026-12-17','2026-12-18','2026-12-21']
        self.assertFalse(completed_horizon({'session':calendar[0],'ret_5d':''},calendar,calendar[-1]))
        self.assertFalse(completed_horizon({'session':calendar[0],'ret_5d':'2'},calendar,calendar[-2]))
        self.assertTrue(completed_horizon({'session':calendar[0],'ret_5d':'2'},calendar,calendar[-1]))

    def test_gap_target_precedes_later_low_touch(self):
        bars=[{'o':115,'l':90,'h':116,'c':100}]*5
        value,reason=reference_outcome(100,bars)
        self.assertEqual(reason,'target_gap');self.assertAlmostEqual(value,14.9)

    def test_intraday_both_touched_stays_conservative(self):
        bars=[{'o':100,'l':93,'h':113,'c':105}]*5
        self.assertEqual(reference_outcome(100,bars),(-6.1,'stop'))

    def test_fractional_budget_arithmetic_does_not_enable_execution(self):
        limits=load_limits(CONFIG)
        small=sizing_example('806.37',limits,ticket='25')
        self.assertFalse(small['whole_share_usable']);self.assertTrue(small['within_current_budget'])
        self.assertFalse(small['execution_enabled']);self.assertFalse(small['bracket_support_verified'])
        self.assertLessEqual(D(small['estimated_planned_stop_loss_dollars']),D('3.75'))
        self.assertFalse(sizing_example('806.37',limits,ticket='5')['within_current_budget'])
        self.assertFalse(sizing_example('806.37',limits,ticket='100')['within_current_budget'])

    def test_code_literals_are_not_executed(self):
        with self.assertRaises((ValueError,TypeError,SyntaxError)):
            load_limits("LIMITS={'x':__import__('os').system('false')}")

    def test_snapshot_tampering_fails_before_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'source.txt').write_bytes(b'original')
            (root/'snapshot.json').write_text(json.dumps({'files':{'source.txt':{'size':8,'sha256':hashlib.sha256(b'original').hexdigest()}}}))
            verify_snapshot(root)
            (root/'source.txt').write_bytes(b'modified')
            with self.assertRaises(ValueError):verify_snapshot(root)

    def test_session_split_purges_sessions_and_exposes_overlap(self):
        calendar=[f'2026-01-{d:02d}' for d in range(1,31)]
        rows=[{'session':day,'ts_utc':day+'T15:00:00Z','symbol':'ABC','family':'shadow_setups','bracket_5d':'-1'} for day in calendar for _ in range(3)]
        report=purged_summary(rows,calendar)
        self.assertEqual(len(report['purged_calendar_sessions']),5)
        self.assertEqual(report['train_events'],39)
        self.assertLess(report['five_session_blocks'],report['review_sessions'])


class ForwardCapture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.inputs=self.root/'inputs';self.inputs.mkdir()
        for name in SOURCE_NAMES:(self.inputs/name).write_text(CONFIG if name=='config.py' else '# frozen source')
        self.now=1800000000
        for name,value in [('candidates.json',[{'symbol':'ABC','price':800,'final_score':85,'entry_score':85,'entry_zone':'Healthy Entry Zone'}]),
                           ('health.json',{'at':self.now,'equity':'500','level':'GREEN'}),
                           ('risk.json',{'last_cash':'500'}),('regime.json',{'regime_score':50})]:
            path=self.inputs/name;path.write_text(json.dumps(value));os.utime(path,(self.now,self.now))
    def tearDown(self):self.temp.cleanup()
    def run_capture(self,now):return capture(self.inputs,self.root/'state',self.root/'publish',now)

    def test_no_backfill_duplicate_publication_or_live_execution(self):
        first=self.run_capture(self.now+1)
        self.assertEqual(first['publications_observed'],0)
        os.utime(self.inputs/'candidates.json',(self.now+2,self.now+2))
        current=self.run_capture(self.now+3)
        self.assertEqual(current['publications_observed'],1)
        self.assertFalse(current['execution_enabled'])
        self.assertEqual(self.run_capture(self.now+4)['publications_observed'],1)

    def test_changed_live_code_invalidates_frozen_arm(self):
        self.run_capture(self.now+1)
        (self.inputs/'engine.py').write_text('# changed')
        os.utime(self.inputs/'candidates.json',(self.now+2,self.now+2))
        current=self.run_capture(self.now+3)
        self.assertFalse(current['source_code_matches']);self.assertEqual(current['publications_observed'],0)

    def test_stale_signal_cannot_become_new_forward_evidence(self):
        self.run_capture(self.now+1)
        current=self.run_capture(self.now+2000)
        self.assertFalse(current['fresh_scanner']);self.assertEqual(current['publications_observed'],0)


if __name__=='__main__':unittest.main()
