import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from flask import Flask
from new_ponder_site import site_views as site
from research_market_movers import build

class SiteViews(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.app=Flask(__name__,template_folder=str(Path('new_ponder_site/templates').resolve()));self.app.secret_key='test';site.register(self.app);self.client=self.app.test_client()
    def auth(self):
        with self.client.session_transaction() as s:s['authenticated']=True
    def test_private_views_require_authentication(self):
        for path in ['/command/overview','/command/news','/command/movers']:self.assertEqual(self.client.get(path).status_code,302)
        for path in ['/api/site/health','/api/site/summary','/api/research/news']:self.assertEqual(self.client.get(path).status_code,401)
    def test_overview_is_private_fast_local_data_and_has_one_shared_navigation(self):
        self.auth()
        with patch.object(site,'summary',return_value={'engine':{'fresh':False,'state':'UNKNOWN','health':'UNKNOWN','protected':False},'account':{'fresh':False,'equity':None,'cash':None,'positions':[]},'coverage':{}}):
            r=self.client.get('/command/overview');self.assertEqual(r.status_code,200)
            self.assertEqual(r.data.count(b'data-ponder-shell'),1);self.assertIn(b'private, no-store',r.headers['Cache-Control'].encode());self.assertNotIn(b'command.js',r.data)
    def test_current_request_does_not_refresh_an_old_engine_observation(self):
        (self.root/'health.json').write_text(json.dumps({'at':1,'level':'GREEN','protected':True}))
        (self.root/'control.json').write_text(json.dumps({'state':'RUNNING'}))
        with patch.object(site,'HOME',self.root),patch.object(site,'ROOT',self.root):r=site.summary(now=1000)
        self.assertFalse(r['engine']['fresh']);self.assertFalse(r['account']['verified']);self.assertIsNone(r['account']['equity'])
    def test_news_filters_original_dates_escapes_headlines_and_rejects_unknown_topics(self):
        now=time.time();p=self.root/'news.json';p.write_text(json.dumps({'updated_at':now,'news':[
            {'headline':'<script>alert(1)</script>','url':'https://example.org/story','source':'Agency','datetime':now-60,'topics':['technology'],'evidence_kind':'newsroom_reporting'},
            {'headline':'Old','url':'https://example.org/old','source':'Agency','datetime':now-200000,'topics':['technology']}]}))
        self.auth()
        with patch.object(site,'NEWS',p):
            r=self.client.get('/command/news?topic=technology');self.assertEqual(r.status_code,200);self.assertNotIn(b'<script>alert',r.data);self.assertIn(b'&lt;script&gt;',r.data)
            self.assertEqual(len(self.client.get('/api/research/news?topic=technology').json['rows']),1)
            self.assertEqual(self.client.get('/api/research/news?topic=unknown').status_code,400)
    def test_mover_snapshots_require_timed_prices_and_do_not_change_candidates(self):
        now=1798655400
        r=build({'gainers':[{'symbol':'ABC','price':2,'percent_change':5}]},{'IONQ':{'latestTrade':{'p':10,'t':'2026-12-30T18:30:00Z'},'prevDailyBar':{'c':8}}},now)
        q=next(row for row in r['watch'] if row['symbol']=='IONQ');self.assertEqual(q['change_pct'],25)
        absent=next(row for row in r['watch'] if row['symbol']=='CRWD');self.assertFalse(absent['fresh']);self.assertIsNone(absent['change_pct'])
        self.assertFalse(r['affects_live_candidates']);self.assertFalse(r['execution_enabled'])

    def test_budget_paused_rss_never_reports_current(self):
        now=time.time();p=self.root/'news.json';p.write_text(json.dumps({'updated_at':now,'validated_feeds':13,'budget_exhausted':True}))
        self.auth()
        with patch.object(site,'NEWS',p):
            value=site.news_view(now=now);self.assertFalse(value['fresh'])
            r=self.client.get('/command/news');self.assertIn('RSS collection paused'.encode(),r.data);self.assertNotIn(b'Collector current',r.data)
