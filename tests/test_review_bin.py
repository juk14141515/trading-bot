import json,tempfile,unittest
from pathlib import Path
import research_review_bin as r

class ReviewBinTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.db=r.Bin(self.root/'review.sqlite3');self.now=1000
        self.raw=r.issue('protected','Check broker protection',0,'Stop coverage needs verification.','Inspect current source.','/command/live')
    def tearDown(self):self.db.close();self.temp.cleanup()
    def ingest(self,items=None,fresh=True,stamp=None):
        self.db.ingest({'engine':{'fresh':fresh,'observed_at':stamp or self.now,'items':[self.raw] if items is None else items}},self.now)
    def test_deduplication_and_fresh_source_clear(self):
        self.ingest();self.ingest();report=self.db.report(self.now);self.assertEqual(len(report['items']),1);self.assertEqual(len(report['items'][0]['history']),1)
        self.ingest([],False);self.assertEqual(self.db.report(self.now)['items'][0]['condition'],'unknown')
        self.ingest([],True);self.assertEqual(self.db.report(self.now)['items'][0]['condition'],'cleared');self.assertEqual(self.db.report(self.now)['counts']['open'],0)
        self.ingest();self.assertEqual(self.db.report(self.now)['items'][0]['workflow'],'new')
    def test_review_and_snooze_never_clear_an_active_condition(self):
        self.ingest();identity=self.db.report(self.now)['items'][0]['id']
        for action in ['seen','request_assistant','needs_fix','recheck','snooze']:
            self.db.action(identity,action,self.now,'Owner note');item=self.db.report(self.now)['items'][0];self.assertEqual(item['condition'],'active')
        self.assertEqual(item['assignee'],'assistant');self.assertTrue(item['snoozed']);self.assertFalse(self.db.report(self.now+5*3600)['items'][0]['snoozed'])
        with self.assertRaises(ValueError):self.db.action(identity,'resume_live',self.now)
        with self.assertRaises(ValueError):self.db.action(identity,'close',self.now)
    def test_evidence_change_preserves_owner_note_history(self):
        self.ingest();identity=self.db.report(self.now)['items'][0]['id'];self.db.action(identity,'seen',self.now,'Checked original broker evidence')
        self.raw=dict(self.raw,evidence='Changed source finding');self.ingest();item=self.db.report(self.now)['items'][0]
        self.assertTrue(any(e['note']=='Checked original broker evidence' for e in item['history']));self.assertEqual(item['workflow'],'new')
    def test_assistant_queue_does_not_launch_execution_and_heartbeat_is_independent(self):
        self.ingest();identity=self.db.report(self.now)['items'][0]['id'];self.db.action(identity,'request_assistant',self.now)
        report=self.db.report(self.now+500);self.assertEqual(report['counts']['assistant_queue'],1);self.assertFalse(report['execution_enabled']);self.assertFalse(report['fresh']);self.assertEqual(report['collected_at'],1000)
    def test_stale_sources_become_unknown_not_resolved(self):
        path=self.root/'engine.json';path.write_text(json.dumps({'at':self.now,'state':'REVIEW_REQUIRED','protected':False,'level':'RED'}))
        sources=r.collect(self.now,{'engine':path});self.db.ingest(sources,self.now);self.assertGreaterEqual(self.db.report(self.now)['counts']['critical'],3)
        sources=r.collect(self.now+1000,{'engine':path});self.db.ingest(sources,self.now+1000)
        critical=[i for i in self.db.report(self.now+1000)['items'] if i['priority']==0];self.assertTrue(all(i['condition']=='unknown' for i in critical))
    def test_notes_and_actions_are_bounded(self):
        self.ingest();identity=self.db.report(self.now)['items'][0]['id']
        for action,note,hours in [('seen','x'*1001,4),('snooze','',169),('buy','',4)]:
            with self.assertRaises(ValueError):self.db.action(identity,action,self.now,note,hours)
    def test_news_schema_two_collects_refused_sources_without_false_clears(self):
        path=self.root/'news.json';path.write_text(json.dumps({'version':2,'updated_at':self.now,'sources':[{'id':'feed','status':'unavailable','check_fresh':False,'failure_code':'SOURCE_UNAVAILABLE'}]}))
        sources=r.collect(self.now,{'news':path});self.assertTrue(sources['news']['fresh']);self.assertEqual(len(sources['news']['items']),1)
        self.db.ingest(sources,self.now)
        path.write_text(json.dumps({'version':2,'updated_at':self.now,'sources':[]}));self.db.ingest(r.collect(self.now,{'news':path}),self.now)
        row=next(i for i in self.db.report(self.now)['items'] if i['source']=='news');self.assertEqual(row['condition'],'unknown')

    def test_published_review_notes_remain_owner_private(self):
        path=self.root/'private'/'latest.json';r.save(path,{'note':'Owner review note'})
        self.assertEqual(path.stat().st_mode & 0o777,0o600);self.assertEqual(path.parent.stat().st_mode & 0o777,0o700)

    def test_older_critical_items_and_total_counts_survive_a_large_queue(self):
        self.ingest()
        waiting=[r.issue(str(i),'Research flag',3,'Evidence','Review','/command/learning') for i in range(310)]
        self.db.ingest({'waiting':{'fresh':True,'observed_at':2000,'items':waiting}},2000)
        first=self.db.report(2000);self.assertEqual(first['counts']['open'],311);self.assertEqual(first['counts']['critical'],1)
        self.assertIn('Check broker protection',[i['title'] for i in first['items']]);self.assertEqual(first['pagination']['next_offset'],300)
        second=self.db.report(2000,300);self.assertEqual(len(second['items']),11);self.assertEqual(second['counts']['open'],311)
        self.assertEqual(len({i['id'] for i in first['items']}|{i['id'] for i in second['items']}),311)

    def test_missing_paper_source_does_not_prevent_valid_shadow_clear(self):
        rows=[r.issue('paper:AAA','Paper flag',3,'Old','Review','/command/learning'),r.issue('shadow:BBB','Shadow flag',3,'Old','Review','/command/learning')]
        self.db.ingest({'nominations':{'fresh':True,'observed_at':1000,'items':rows}},1000)
        self.db.ingest({'nominations':{'fresh':True,'observed_at':1100,'items':[],'incomplete_prefixes':['paper:']}},1100)
        by_key={i['key']:i for i in self.db.report(1100)['items']}
        self.assertEqual(by_key['paper:AAA']['condition'],'unknown');self.assertEqual(by_key['shadow:BBB']['condition'],'cleared')

    def test_broad_collector_stale_warning_enters_bin_and_fresh_report_clears_it(self):
        path=self.root/'broad.json';path.write_text(json.dumps({'version':1,'updated_at':self.now-1000,'coverage':{'seen':13000}}))
        self.db.ingest(r.collect(self.now,{'broad_market':path}),self.now)
        item=next(i for i in self.db.report(self.now)['items'] if i['key']=='broad_market');self.assertEqual(item['condition'],'active')
        path.write_text(json.dumps({'version':1,'updated_at':self.now,'coverage':{'seen':13000}}))
        self.db.ingest(r.collect(self.now,{'broad_market':path}),self.now)
        item=next(i for i in self.db.report(self.now)['items'] if i['key']=='broad_market');self.assertEqual(item['condition'],'cleared')

    def test_owner_auth_csrf_and_no_live_action_route(self):
        from flask import Flask
        from new_ponder_site.review_bin_views import register,ORIGIN
        self.ingest();identity=self.db.report(self.now)['items'][0]['id'];self.db.close();self.db=r.Bin(self.root/'review.sqlite3')
        app=Flask(__name__);app.secret_key='test';register(app,state=self.root,publish=self.root/'public');client=app.test_client()
        self.assertEqual(client.get('/api/research/review-bin').status_code,401)
        with client.session_transaction() as session:session['authenticated']=True;session['review_bin_csrf']='test-token'
        self.assertEqual(client.get('/api/research/review-bin').status_code,200)
        url='/api/research/review-bin/'+identity
        self.assertEqual(client.post(url,json={'action':'seen'}).status_code,403)
        headers={'Origin':ORIGIN,'X-Ponder-CSRF':'test-token'}
        self.assertEqual(client.post(url,json={'action':'resume_live'},headers=headers).status_code,400)
        self.assertEqual(client.post(url,json={'action':'request_assistant','note':'Investigate this'},headers=headers).status_code,200)
        report=client.get('/api/research/review-bin').get_json();self.assertEqual(report['counts']['assistant_queue'],1);self.assertEqual(report['items'][0]['condition'],'active')

if __name__=='__main__':unittest.main()
