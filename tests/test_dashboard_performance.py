import gzip,json,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch,Mock
from flask import Flask,Response
from new_ponder_site import performance as perf
from new_ponder_site.command_center.data import Data,CollectionBusy

class AssetPerformance(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.path=self.root/'app.js';self.path.write_text('const app = true;\n'*2000)
        self.patch=patch.object(perf,'ASSETS',{'/static/':self.root});self.patch.start();self.addCleanup(self.patch.stop)
        self.app=Flask(__name__)
    def test_versions_change_with_assets_and_never_rewrite_external_or_private_urls(self):
        html='<script src="/static/app.js?v=1"></script><a href="https://example.org/static/app.js">News</a><a href="/static/private.json">Private</a>'
        first=perf.version_assets(html);self.assertIn('pv=',first);self.assertIn('https://example.org/static/app.js',first);self.assertIn('/static/private.json',first)
        self.path.write_text('changed');self.assertNotEqual(first,perf.version_assets(html))
        self.assertIsNone(perf.asset('/static/../outside.js'))
    def test_versioned_code_is_cached_compressed_and_revalidates_its_representation(self):
        version=perf.asset('/static/app.js')[1]
        with self.app.test_request_context('/static/app.js?pv='+version,headers={'Accept-Encoding':'gzip'}):
            from flask import request
            request.url_rule=type('Rule',(),{'endpoint':'static'})()
            r=Response(self.path.read_bytes());r.set_etag('code');self.assertTrue(perf.asset_response(r))
            self.assertIn('immutable',r.headers['Cache-Control']);self.assertEqual(gzip.decompress(r.data),self.path.read_bytes());self.assertLess(len(r.data),self.path.stat().st_size//4)
            tag=r.headers['ETag']
        with self.app.test_request_context('/static/app.js?pv='+version,headers={'Accept-Encoding':'gzip','If-None-Match':tag}):
            from flask import request
            request.url_rule=type('Rule',(),{'endpoint':'static'})()
            r=Response(self.path.read_bytes());r.set_etag('code');perf.asset_response(r);self.assertEqual(r.status_code,304)
    def test_private_json_html_and_disabled_gzip_are_not_compressed_or_publicly_cached(self):
        for path,endpoint in [('/api/site/summary','product_summary'),('/static/private.json','static'),('/command/live','page')]:
            with self.app.test_request_context(path,headers={'Accept-Encoding':'gzip'}):
                from flask import request
                request.url_rule=type('Rule',(),{'endpoint':endpoint})()
                r=Response('{"private":true}',headers={'Cache-Control':'private, no-store'});self.assertFalse(perf.asset_response(r));self.assertNotIn('Content-Encoding',r.headers);self.assertEqual(r.headers['Cache-Control'],'private, no-store')
        with self.app.test_request_context('/static/app.js',headers={'Accept-Encoding':'gzip;q=0'}):
            from flask import request
            request.url_rule=type('Rule',(),{'endpoint':'static'})()
            r=Response(self.path.read_bytes());perf.asset_response(r);self.assertNotIn('Content-Encoding',r.headers);self.assertNotIn('immutable',r.headers['Cache-Control'])
    def test_identity_304_keeps_its_original_encoding(self):
        with self.app.test_request_context('/static/app.js',headers={'Accept-Encoding':'gzip','If-None-Match':'"code"'}):
            from flask import request
            request.url_rule=type('Rule',(),{'endpoint':'static'})()
            r=Response(status=304);r.set_etag('code');perf.asset_response(r);self.assertNotIn('Content-Encoding',r.headers);self.assertEqual(r.get_etag()[0],'code')

class WorkspacePerformance(unittest.TestCase):
    def test_local_workspace_never_requests_broker_or_inherits_old_paper_balances(self):
        with tempfile.TemporaryDirectory() as root:
            data=Data(root);data.workspace.snapshot=Mock(side_effect=AssertionError('No broker'))
            data.workspace.broker=Mock(side_effect=AssertionError('No broker'));data.services=lambda:[]
            data.last['workspace']={'connected':True,'account':{'equity':10000}}
            data.last['open_orders']={'items':[{'symbol':'OLD'}]}
            r=data.collect(include_broker=False);self.assertTrue(r['workspace']['collection_skipped']);self.assertEqual(r['workspace']['account'],{});self.assertEqual(r['open_orders']['items'],[])
            data.workspace.snapshot.assert_not_called();data.workspace.broker.assert_not_called()
    def test_duplicate_collection_does_not_wait_and_local_reports_use_a_separate_lock(self):
        with tempfile.TemporaryDirectory() as root:
            data=Data(root);data.services=lambda:[]
            data.locks[True].acquire()
            try:
                with self.assertRaises(CollectionBusy):data.collect()
                self.assertTrue(data.collect(include_broker=False)['workspace']['collection_skipped'])
            finally:data.locks[True].release()

class SchedulerPriority(unittest.TestCase):
    def test_only_heavy_studies_receive_background_priority(self):
        import research_scheduler as scheduler
        with patch.object(scheduler.shutil,'which',side_effect=lambda x:'/usr/bin/'+x):
            heavy=next(job for job in scheduler.JOBS if job.name=='day_trade_shadow_evaluator')
            normal=next(job for job in scheduler.JOBS if job.name=='market_intelligence')
            self.assertEqual(scheduler.job_command(normal),[scheduler.PYTHON,normal.script])
            self.assertEqual(scheduler.job_command(heavy),['/usr/bin/nice','-n','10','/usr/bin/ionice','-c','3',scheduler.PYTHON,heavy.script])

class StaticSessionIsolation(unittest.TestCase):
    def test_public_code_does_not_refresh_or_publish_a_session_cookie(self):
        import time
        from new_ponder_site.security_guard import install as install_security_guard
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'code').mkdir();(root/'code/app.js').write_text('const app=true;')
            app=Flask(__name__,static_folder=str(root/'code'),static_url_path='/static');app.secret_key='test-only'
            app.add_url_rule('/login','login',lambda:'login')
            app.after_request(lambda r:(perf.asset_response(r),r)[1])
            install_security_guard(app,'owner','test-password',root/'auth')
            client=app.test_client()
            with client.session_transaction() as s:s.update(authenticated=True,security_login_at=time.time(),security_seen_at=time.time()-5)
            with patch.object(perf,'ASSETS',{'/static/':root/'code'}):
                version=perf.asset('/static/app.js')[1];r=client.get('/static/app.js?pv='+version)
            self.assertEqual(r.status_code,200);self.assertNotIn('Set-Cookie',r.headers);self.assertNotIn('Cookie',r.headers.get('Vary',''));self.assertIn('immutable',r.headers['Cache-Control']);r.close()
