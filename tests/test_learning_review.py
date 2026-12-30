import csv,json,sqlite3,tempfile,unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
import research_learning as learning
import setup_learning_audit as audit
from tests.test_market_review import seed_calendar,NOW

class Learning(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.home=self.root/'home';self.store=self.root/'review';self.store.mkdir()
        self.cal=seed_calendar(self.home);self.j=learning.Journal(self.root/'journal.sqlite3',NOW);self.addCleanup(self.j.close)
    def event(self,at=None,**kw):
        return dict(symbol='ABC',decision='candidate',reference_session='2026-12-14',reference_price=100,
                    observed_at=at or self.cal.records['2026-12-14']['open']+1,**kw)
    def seed_source(self,events):
        with sqlite3.connect(self.store/'observations.sqlite3') as d:
            d.execute('CREATE TABLE observations(id TEXT PRIMARY KEY,symbol TEXT,observed REAL,payload TEXT)')
            d.executemany('INSERT INTO observations VALUES(?,?,?,?)',[(str(i),e['symbol'],e['observed_at'],json.dumps(e)) for i,e in enumerate(events)])
    def test_cursor_freezes_first_cohort_without_backdating_or_future_poisoning(self):
        first=self.event();later=self.event(at=first['observed_at']+10);future=self.event(at=NOW+100)
        self.seed_source([first,later,future])
        r=learning.import_opportunities(self.j,self.store,NOW);self.assertEqual(r['examined_this_run'],2)
        row=self.j.db.execute('select observed,payload from facts').fetchall();self.assertEqual(len(row),1);self.assertEqual(row[0][0],first['observed_at'])
        self.assertEqual(learning.import_opportunities(self.j,self.store,NOW)['examined_this_run'],0)
        self.assertLessEqual(self.j.meta('scanner_cursor')[0],NOW)
    def test_fact_payload_is_immutable_on_duplicate(self):
        self.j.fact('a','scanner','ABC',1,{'first':True});self.j.fact('a','scanner','ABC',2,{'changed':True})
        self.assertEqual(json.loads(self.j.db.execute('select payload from facts').fetchone()[0]),{'first':True})
    def test_pending_horizon_never_becomes_an_early_win(self):
        event=self.event();self.j.fact('a','scanner','ABC',event['observed_at'],event)
        early=self.cal.records['2026-12-16']['close']+7201;cal=seed_calendar(self.home,early)
        with patch.object(learning.review,'calendar',return_value=cal),patch.object(learning.review,'history') as history:
            result=learning.mature_opportunities(self.j,self.home,self.root,early)
        history.assert_not_called();self.assertEqual(self.j.db.execute('select count(*) from outcomes').fetchone()[0],0)
        self.assertEqual(result['reviewed_states']['pending_five_sessions'],1)
    def test_only_final_complete_price_horizon_is_recorded(self):
        event=self.event();self.j.fact('a','scanner','ABC',event['observed_at'],event)
        bars=[dict(d=d,o=100,h=113,l=98,c=105) for d in self.cal.sessions]
        with patch.object(learning.review,'history',return_value=(bars,{'fetched_at':NOW},self.cal)):
            result=learning.mature_opportunities(self.j,self.home,self.root,NOW)
        value=json.loads(self.j.db.execute('select payload from outcomes').fetchone()[0]);self.assertEqual(value['status'],'modeled_matured')
        self.assertIn('calendar_digest',value);self.assertEqual(result['evaluated_this_run'],1)
    def test_unavailable_histories_are_bounded_and_do_not_starve_later_cases(self):
        for i in range(3):self.j.fact(str(i),'scanner','ABC',self.event()['observed_at'],self.event())
        with patch.object(learning.review,'history',side_effect=ValueError('unavailable')) as history:
            first=learning.mature_opportunities(self.j,self.home,self.root,NOW,limit=2)
            self.assertEqual(history.call_count,2)
            second=learning.mature_opportunities(self.j,self.home,self.root,NOW,limit=2)
        self.assertEqual(first['evaluated_this_run'],2);self.assertEqual(second['evaluated_this_run'],1)
    def test_partial_exits_are_not_separate_completed_trade_episodes(self):
        def row(side,qty,price,at):return dict(symbol='ABC',side=side,qty=str(qty),price=price,timestamp=at,recorded_plan={'score':95})
        actual={'status':'available','outcome_status':'recorded_fifo_reconstruction','fills':[row('buy',10,100,1),row('sell',4,110,2)]}
        self.assertEqual(learning.episodes(actual),[])
        actual['fills'].append(row('sell',6,90,3));closed=learning.episodes(actual)
        self.assertEqual(len(closed),1);self.assertEqual(closed[0]['gross_pnl'],-20)
    def test_unreconciled_ledger_does_not_report_zero_completed_trades(self):
        self.assertIsNone(learning.episodes({'status':'unavailable'}))
        self.assertIsNone(learning.episodes({'status':'available','outcome_status':'withheld_incomplete_ledger_or_chronology'}))
    def test_saturday_review_excludes_later_daily_replay(self):
        p=self.home/'data/research/learning_log.jsonl';p.write_text(json.dumps({'at':'2026-12-26T17:00:02Z','data_through':'2026-12-24'})+'\n'+json.dumps({'at':'2026-12-26T22:30:01Z','data_through':'2026-12-24'})+'\n')
        self.assertEqual(learning.saturday_review(self.home)['latest']['at'],'2026-12-26T17:00:02Z')
    def test_report_preserves_runs_and_never_activates_cap_exception(self):
        self.seed_source([self.event()])
        state=self.root/'state';publish=self.root/'public'
        r=learning.run(self.root,self.home,self.root,self.store,state,publish,NOW)
        self.assertFalse(r['execution_enabled']);self.assertFalse(r['cap_exception']['live_enabled'])
        with sqlite3.connect(state/'learning.sqlite3') as d:self.assertEqual(d.execute('select count(*) from runs').fetchone()[0],1)
    def test_opportunity_cohorts_are_not_labeled_live_missed_trades(self):
        self.seed_source([self.event()]);learning.import_opportunities(self.j,self.store,NOW)
        r=learning.report(self.j,self.home,self.root,NOW,{}, {'status':'unavailable'})
        self.assertIn('not proven live missed',r['opportunities'][0]['scope'])

    def test_audit_rejects_unattested_future_and_duplicate_events(self):
        p=self.home/'data/research/events.csv'
        fields=['event_id','family','symbol','session','ts_utc','valid','bracket_5d','ret_5d','score','maturity_version','calendar_digest','horizon_end','outcome_observed_at']
        good={'event_id':'a','family':'test','symbol':'ABC','session':'2026-12-14','ts_utc':'2026-12-14T15:00:00Z','valid':'1','bracket_5d':1,'ret_5d':1,'score':90,
              'maturity_version':'1','calendar_digest':self.cal.digest,'horizon_end':'2026-12-21','outcome_observed_at':NOW}
        rows=[good,dict(good),dict(good,event_id='unattested',maturity_version=''),dict(good,event_id='future',ts_utc='2027-01-01T15:00:00Z')]
        with p.open('w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(rows)
        result=audit.analyse(self.home,self.root,NOW)
        self.assertEqual(result['accepted_matured_rows'],1)
        self.assertEqual(result['excluded'],{'duplicate_within_family':1,'invalid_unattested_or_pending':1,'invalid_or_future_entry_time':1})
    def test_heartbeat_does_not_create_new_semantic_report_revision(self):
        self.assertEqual(learning.semantic({'generated_at':1,'source':{'updated_at':2,'value':3}}),{'source':{'value':3}})

class ExceptionExperiment(unittest.TestCase):
    def setUp(self):
        self.context=dict(daily_trades=3,open_positions=3,extra_entries_today=0,health='GREEN',**{k:True for k in learning.CONFIG['exception_experiment']['hard_controls']+learning.CONFIG['exception_experiment']['evidence_controls']})
        self.candidate={'final_score':88.5,'entry_score':75,'entry_zone':'Healthy Entry Zone'}
    def test_fourth_scenario_requires_every_hard_control_and_never_enables_live(self):
        r=learning.exception_check(self.candidate,self.context);self.assertTrue(r['scenario_eligible']);self.assertFalse(r['live_enabled']);self.assertFalse(r['score_is_probability'])
        for key in learning.CONFIG['exception_experiment']['hard_controls']:
            r=learning.exception_check(self.candidate,dict(self.context,**{key:False}));self.assertFalse(r['scenario_eligible'])
    def test_fifth_position_or_trade_and_second_exception_are_rejected(self):
        for key,value in [('daily_trades',4),('open_positions',4),('extra_entries_today',1),('health','RED')]:
            self.assertFalse(learning.exception_check(self.candidate,dict(self.context,**{key:value}))['scenario_eligible'])
    def test_nonfinite_high_or_missing_scores_and_unknown_context_are_rejected(self):
        for value in [float('nan'),float('inf'),101,None,90,95]:
            self.assertFalse(learning.exception_check(dict(self.candidate,final_score=value),self.context)['scenario_eligible'])
        self.assertFalse(learning.exception_check(self.candidate,{})['scenario_eligible'])

class Audit(unittest.TestCase):
    def test_paper_journal_is_reported_as_unverified_and_duplicates_are_excluded(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'paper.csv'
            p.write_text('timestamp,symbol,side,pnl,trade_id,setup\n2026-08-25,ABC,sell,10,id1,test\n2026-08-25,ABC,sell,10,id1,test\n2026-08-26,ABC,sell,-4,id2,test\n')
            r=audit.paper_journal(p);self.assertEqual(r['groups'][0]['reported_pnl'],6);self.assertEqual(r['duplicate_sell_ids_excluded'],1)
            self.assertIn('not independently reconciled',r['groups'][0]['scope'])
    def test_chronological_split_purges_five_exchange_sessions_and_never_approves(self):
        days=[f'2026-{m:02d}-{d:02d}' for m in range(1,5) for d in range(1,26)]
        rows=[dict(id=str(i),session=day,symbol='ABC',net_pct=1,score=90) for i,day in enumerate(days)]
        r=audit.family_window(rows,days)
        self.assertEqual(r['train']['events'],55);self.assertEqual(r['review']['events'],40);self.assertFalse(r['deployment_approved'])
        self.assertLess(r['review_cost_sensitivity'][-1]['mean_pct'],r['review_cost_sensitivity'][0]['mean_pct'])
    def test_http_auth_and_template_escaping_for_learning_page(self):
        from flask import Flask
        from new_ponder_site.research_team_views import register
        app=Flask(__name__,template_folder=str(Path(__file__).resolve().parents[1]/'new_ponder_site/templates'));app.secret_key='fixture';register(app)
        client=app.test_client();self.assertEqual(client.get('/command/learning').status_code,302)
        self.assertEqual(client.get('/api/research/learning').status_code,401)
        with client.session_transaction() as session:session['authenticated']=True
        with patch('market_review.read_json',return_value={'generated_at':NOW,'revision':'<script>bad</script>'}):
            page=client.get('/command/learning');self.assertEqual(page.status_code,200)
            self.assertNotIn(b'<script>bad',page.data);self.assertIn(b'&lt;script&gt;',page.data)

class SourcePolicy(unittest.TestCase):
    def test_current_weights_and_declared_raw_limits_are_source_backed(self):
        from scoring_policy import weights,limits,entry_rules_signature
        root=Path(__file__).resolve().parents[1]
        self.assertEqual(weights(root/'market_scanner_v2.py'),{'trend_score':.35,'momentum_score':.30,'volume_score':.15,'entry_score':.20})
        values=limits(root/'deployment/ponder-live/ponder_live/config.py')
        self.assertEqual(values['max_positions'],3);self.assertEqual(values['min_final_score'],68)
    def test_legacy_score_ceilings_match_the_actual_scanner(self):
        import pandas as pd
        from market_scanner_v2 import score_symbol
        closes=[100]*15+[110,110,110,110,110.8]
        index=pd.date_range('2026-11-01',periods=20,freq='B')
        for values,expected,entry in [(closes,88.5,75),([100]*15+[120,120,120,120,116],84.5,90)]:
            df=pd.DataFrame({'Close':values,'Volume':[1000000]*19+[4000000]},index=index)
            with patch('market_scanner_v2.yf.download',return_value=df):r=score_symbol('ABC')
            self.assertEqual(r['final_score'],expected);self.assertEqual(r['entry_score'],entry)
    def test_unknown_account_is_not_empty_or_an_automatic_exit(self):
        from scoring_policy import supervise
        result=supervise({}, {},Path('/missing'),Path('/missing'),Path('/missing'),NOW)
        self.assertIsNone(result['positions']);self.assertFalse(result['automatic_sales'])
    def test_order_expiry_does_not_produce_a_sell_or_long_term_thesis(self):
        from scoring_policy import supervise
        account={'connected':True,'identity_verified':True,'positions_known':True,'collected_at':datetime.fromtimestamp(NOW,timezone.utc).isoformat(),
                 'positions':[{'symbol':'ABC','qty':'2','current_price':'100'}],'open_orders':[{'symbol':'ABC','time_in_force':'day','expires_at':'2026-12-22T21:00:00Z'}]}
        with patch('market_review.history',side_effect=ValueError('missing')):
            value=supervise(account,{},Path('/missing'),Path('/missing'),Path('/missing'),NOW)
        row=value['positions'][0];self.assertFalse(row['automatic_sale']);self.assertFalse(row['longer_horizon_authorized_by_evidence'])
        self.assertTrue(row['observed_day_exit_expirations']);self.assertIsNone(row['assigned_holding_horizon'])
