import csv
import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from research_team import analysts
from research_team.inputs import digest, load
from research_team.queue import Queue
from research_team.statistics import split, independent_blocks
from research_team.sec_collector import PublicSEC, parse_index, xml_holdings, compare, recent_filings
from research_team.worker import tick

NOW=datetime(2026,12,15,12,tzinfo=timezone.utc)


def event(index,score=70,value=1):
    day=(datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(days=index)).date().isoformat()
    return {'id':str(index),'session':day,'at':day+'T15:00:00+00:00','symbol':'ABC',
            'family':'test','regime':'neutral','score':score,'net_pct':value}


def source(events=None):
    return {'events':events or [],'datasets':{},'market':{},'problems':[],'candidates':[],
            'manifest':{},'sec':{},'health':{},'bot':{},'operations':{},'rejected_events':0}


class ResearchStatistics(unittest.TestCase):
    def test_unknown_positions_are_not_reported_as_zero_exposure(self):
        data=source();data['account']={'broker_ok':True,'equity':'500','positions':None,'positions_known':False}
        result=analysts.portfolio_risk(data,NOW,{})
        self.assertIsNone(result['metrics']['gross_equity_pct'])
        self.assertTrue(any('unknown' in finding for finding in result['findings']))
        self.assertFalse(any('No positions observed' in finding for finding in result['findings']))
        data['account'].update(positions_known=True,positions=[{'market_value':'100'}])
        self.assertEqual(analysts.portfolio_risk(data,NOW,{})['metrics']['gross_equity_pct'],20)

    def test_split_purges_five_sessions_not_five_rows(self):
        rows=[event(i) for i in range(100)]
        train,review,boundary=split(rows)
        self.assertEqual(len(train),55);self.assertEqual(len(review),40)
        self.assertLess(max(r['session'] for r in train),boundary)

    def test_session_blocks_do_not_count_correlated_rows_as_independent(self):
        rows=[event(i) for i in range(50)]*10
        self.assertEqual(len(independent_blocks(rows)),10)

    def test_optimizer_does_not_select_on_review_results(self):
        rows=[event(i,score=50 if i%2 else 80,value=-1 if i%2 else 2) for i in range(150)]
        initial=analysts.optimizer(source(rows),NOW,{})
        _,review,_=split(rows);review_ids={r['id'] for r in review}
        changed=[dict(r,net_pct=-50 if r['score']==80 else 50) if r['id'] in review_ids else r for r in rows]
        later=analysts.optimizer(source(changed),NOW,{})
        self.assertEqual(initial['metrics']['proposals'][0]['training_choice'],later['metrics']['proposals'][0]['training_choice'])

    def test_no_role_can_declare_execution_or_promotion(self):
        for function in analysts.ROLES.values():
            result=function(source(),NOW,{})
            self.assertIs(result['execution_enabled'],False)
            self.assertIs(result['automatic_promotion'],False)


class DurableQueue(unittest.TestCase):
    def test_latest_notes_query_uses_index_and_keeps_chronology(self):
        with tempfile.TemporaryDirectory() as folder:
            queue=Queue(pathlib.Path(folder)/'queue.sqlite')
            with queue.db:
                queue.db.executemany('INSERT INTO notes VALUES (?,?,?,?,?)',[(str(i),i,'test','r',json.dumps({'metrics':{}})) for i in range(100)])
            plan=' '.join(str(tuple(r)) for r in queue.db.execute('EXPLAIN QUERY PLAN SELECT at,role,revision,payload FROM notes ORDER BY at DESC LIMIT 30'))
            self.assertIn('notes_latest',plan)
            notes=queue.dashboard()['notes']
            self.assertEqual([r['at'] for r in notes],list(range(99,69,-1)))
            queue.close()

    def test_code_update_rechecks_a_completed_role_without_waiting_for_next_cadence(self):
        with tempfile.TemporaryDirectory() as folder:
            queue=Queue(pathlib.Path(folder)/'queue.sqlite');roles=[{'id':'test','cadence':3600}]
            queue.schedule(roles,10000,'old');task=queue.claim(10000)
            queue.finish(task,{'status':'completed','headline':'Done','revision':'r','code_version':'old'},10000)
            queue.schedule(roles,10001,'old');self.assertIsNone(queue.claim(10001))
            queue.schedule(roles,10002,'new');self.assertIsNotNone(queue.claim(10002));queue.close()

    def test_assignments_deduplicate_and_expired_leases_recover(self):
        with tempfile.TemporaryDirectory() as folder:
            queue=Queue(pathlib.Path(folder)/'queue.sqlite')
            roles=[{'id':'test','cadence':300}]
            queue.schedule(roles,10000);queue.schedule(roles,10000)
            self.assertEqual(queue.dashboard()['task_total'],1)
            first=queue.claim(10000);self.assertIsNone(queue.claim(10000))
            queue.schedule(roles,10121);recovered=queue.claim(10121)
            self.assertEqual(first['id'],recovered['id']);queue.close()

    def test_experiments_never_count_historical_data_as_forward(self):
        with tempfile.TemporaryDirectory() as folder:
            queue=Queue(pathlib.Path(folder)/'queue.sqlite')
            queue.schedule([{'id':'test','cadence':300}],NOW.timestamp());task=queue.claim(NOW.timestamp())
            queue.finish(task,{'status':'completed','headline':'Frozen','revision':'r',
                'hypotheses':[{'family':'test','regime':None,'minimum_score':None}]},NOW.timestamp())
            queue.observe_forward([event(1)])
            self.assertEqual(queue.dashboard()['experiments'][0]['new_matured_events'],0)
            future=dict(event(1),id='new',at='2026-12-16T15:00:00+00:00')
            queue.observe_forward([future],as_of=NOW.timestamp());self.assertEqual(queue.dashboard()['experiments'][0]['new_matured_events'],0)
            queue.observe_forward([future],as_of=NOW.timestamp()+10*86400);queue.observe_forward([future],as_of=NOW.timestamp()+10*86400)
            self.assertEqual(queue.dashboard()['experiments'][0]['new_matured_events'],1);queue.close()


class SourceValidation(unittest.TestCase):
    def test_incomplete_horizons_and_future_timestamps_are_excluded(self):
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);(root/'curated').mkdir()
            from datetime import date
            days=[];day=datetime(2026,12,1,tzinfo=timezone.utc)
            while day.month==12:
                if day.weekday()<5:days.append({'date':day.date().isoformat(),'open':day.replace(hour=14,minute=30).timestamp(),'close':day.replace(hour=21).timestamp()})
                day+=timedelta(days=1)
            cal={'schema':1,'source':'alpaca-calendar','start':'2026-12-01','end':'2026-12-31','fetched_at':NOW.timestamp(),'sessions':days}
            (root/'curated/calendar.json').write_text(json.dumps(cal))
            # Server workers consume the observer's sanitized calendar copy;
            # PC exports retain the original curated/calendar.json layout.
            from research_team.inputs import finality
            (root/'maturity_calendar.json').write_text(json.dumps(cal))
            self.assertIsNotNone(finality(root,NOW))
            (root/'maturity_calendar.json').unlink()
            fingerprint=digest([cal['start'],cal['end'],days])
            fields=['event_id','family','symbol','session','ts_utc','valid','bracket_5d','ret_5d','score','maturity_version','horizon_end','outcome_observed_at','calendar_digest']
            with (root/'curated/events.csv').open('w',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
                base={'event_id':'closed','family':'test','symbol':'ABC','session':'2026-12-01','ts_utc':'2026-12-01T15:00:00Z','valid':'1','bracket_5d':'1','ret_5d':'2','score':'70',
                      'maturity_version':1,'horizon_end':'2026-12-08','outcome_observed_at':NOW.timestamp()-10,'calendar_digest':fingerprint}
                writer.writerow(base);writer.writerow(dict(base,event_id='early-stop',ret_5d=''))
                writer.writerow(dict(base,event_id='future',session='2026-12-15',ts_utc='2026-12-15T23:59:00Z'))
                writer.writerow(dict(base,event_id='unattested',maturity_version=''))
            loaded=load(root,NOW);self.assertEqual([r['id'] for r in loaded['events']],['closed'])

    def test_old_headlines_are_not_current_catalysts(self):
        data=source();data['news']={'news':[{'headline':'Old news','url':'https://example.org/story','datetime':NOW.timestamp()-365*86400}]}
        result=analysts.catalyst_analyst(data,NOW,{})
        self.assertEqual(result['status'],'blocked')
        self.assertEqual(result['metrics']['stale_headlines_excluded'],1)

    def test_qa_checks_use_no_network(self):
        from research_team.contracts import run
        with patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('No network allowed')):
            checks=run()
        self.assertEqual(len(checks),7);self.assertTrue(all(row['passed'] for row in checks))

    def test_observer_uses_existing_reports_without_network_or_credentials(self):
        import research_team_observer as observer
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);inputs=root/'inputs';inputs.mkdir()
            (inputs/'health.json').write_text(json.dumps({'equity':'500','positions':0,'credentials':'do-not-export'}))
            with patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('No network allowed')):observer.observe(inputs,root/'output')
            output=(root/'output/account.json').read_text();self.assertNotIn('do-not-export',output)
            self.assertEqual(json.loads(output)['equity'],'500')
            self.assertIsNone(json.loads(output)['cash'])
            self.assertFalse(json.loads(output)['broker_ok'])

    def test_dataset_hash_and_event_validity_are_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);(root/'market').mkdir();(root/'curated').mkdir()
            bars=[{'timestamp':event(i)['session']+'T05:00:00Z','open':10,'high':11,'low':9,'close':10,'volume':10} for i in range(30)]
            data={'metadata':{},'bars':bars};identifier=digest(data)
            (root/'market'/(identifier+'.json')).write_text(json.dumps(data))
            (root/'market/manifest.json').write_text(json.dumps({'datasets':[{'id':identifier,'symbol':'SPY','feed':'iex'}]}))
            self.assertIn('SPY',load(root,NOW)['datasets'])
            data['bars'][0]['close']=100;(root/'market'/(identifier+'.json')).write_text(json.dumps(data))
            checked=load(root,NOW);self.assertFalse(checked['datasets']);self.assertIn('Market dataset hash mismatch',checked['problems'])

    def test_missing_sources_produce_visible_blockers_not_fake_results(self):
        with tempfile.TemporaryDirectory() as folder:
            payload=tick(pathlib.Path(folder)/'inputs',pathlib.Path(folder)/'state',pathlib.Path(folder)/'public',now=NOW)
            self.assertEqual(len(payload['roles']),16)
            self.assertFalse(payload['execution_enabled'])
            self.assertTrue(any(r.get('status')=='blocked' for r in payload['roles']))


class PublicDisclosure(unittest.TestCase):
    def test_only_sec_hosts_are_allowed(self):
        client=PublicSEC('Ponder test@example.org')
        with self.assertRaises(ValueError):client.get('https://example.org/anything')
        self.assertEqual(client.requests,0)

    def test_discovery_accepts_only_explicit_13f_filings(self):
        data=b'123|A Manager|13F-HR|2026-12-14|edgar/data/123/0000000123-26-000001.txt\n124|Other|10-Q|2026-12-14|edgar/data/124/a.txt'
        self.assertEqual([r['cik'] for r in parse_index(data)],[123])

    def test_holdings_changes_use_shares_not_price_appreciation(self):
        row={'key':'a','issuer':'A','cusip':'123456789','shares':10,'reported_value':100}
        self.assertEqual(compare([dict(row,reported_value=200)],[row]),[])
        self.assertEqual(compare([dict(row,shares=20)],[row])[0]['change'],'increased_shares')

    def test_xml_external_entities_are_rejected(self):
        with self.assertRaises(ValueError):xml_holdings(b'<!DOCTYPE a [<!ENTITY b SYSTEM "file:///etc/passwd">]><a/>')

    def test_restatements_are_not_counted_as_distinct_quarters(self):
        value={'filings':{'recent':{'form':['13F-HR/A','13F-HR','13F-HR'],
          'accessionNumber':['0000000123-26-000003','0000000123-26-000002','0000000123-26-000001'],
          'filingDate':['2026-11-20','2026-11-15','2026-08-15'],
          'reportDate':['2026-09-30','2026-09-30','2026-06-30']}}}
        rows=recent_filings(value);self.assertEqual(len(rows),2);self.assertEqual(rows[0]['form'],'13F-HR/A')


class LocalModelBoundary(unittest.TestCase):
    def test_cloud_models_are_refused_before_any_request(self):
        from research_team.local_advisor import advise
        with patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('No network allowed')):
            with self.assertRaises(ValueError):advise('model:cloud','Mission',{})

    def test_remote_metadata_is_refused_before_sending_role_data(self):
        from research_team.local_advisor import advise
        with tempfile.TemporaryDirectory() as folder:
            config=pathlib.Path(folder)/'server.json';config.write_text('{"disable_ollama_cloud":true}')
            class Response:
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def read(self,n):return b'{"remote_host":"https://example.org"}'
            calls=[]
            class Opener:
                def open(self,request,**kwargs):calls.append(request.full_url);return Response()
            with self.assertRaises(ValueError):advise('local-model','Mission',{'private':'data'},config,Opener())
            self.assertEqual(calls,['http://127.0.0.1:11434/api/show'])

    def test_model_code_proposals_remain_inert_unverified_text(self):
        from research_team.local_advisor import advise
        with tempfile.TemporaryDirectory() as folder:
            config=pathlib.Path(folder)/'server.json';config.write_text('{"disable_ollama_cloud":true}')
            class Response:
                def __init__(self,value):self.value=value
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def read(self,n):return json.dumps(self.value).encode()
            class Opener:
                def open(self,request,**kwargs):
                    self_url=request.full_url
                    if self_url.endswith('/show'):return Response({})
                    self_payload=json.loads(request.data)
                    if 'tools' in self_payload:raise AssertionError('Tools must not be supplied')
                    return Response({'message':{'content':json.dumps({'summary':'Hypothesis','code_proposals':['Never execute this proposal']})}})
            result=advise('local-model','Mission',{},config,Opener())
            self.assertTrue(result['advisory_only']);self.assertFalse(result['automatic_execution'])
            self.assertEqual(result['content']['code_proposals'],['Never execute this proposal'])


class DashboardAccess(unittest.TestCase):
    def test_unchanged_reports_use_conditional_get(self):
        from flask import Flask
        from new_ponder_site.research_team_views import register
        import time
        with tempfile.TemporaryDirectory() as folder:
            report=pathlib.Path(folder)/'latest.json';report.write_text(json.dumps({'version':1,'last_tick':time.time()}))
            app=Flask(__name__);app.secret_key='test-only';register(app,report);client=app.test_client()
            with client.session_transaction() as session:session['authenticated']=True
            first=client.get('/api/research/team');self.assertEqual(first.status_code,200)
            self.assertEqual(client.get('/api/research/team',headers={'If-None-Match':first.headers['ETag']}).status_code,304)

    def test_team_is_read_only_and_requires_sign_in(self):
        from flask import Flask
        from new_ponder_site.research_team_views import register
        app=Flask(__name__);app.secret_key='test-only';register(app,pathlib.Path('/missing/report'))
        client=app.test_client()
        self.assertEqual(client.get('/api/research/team').status_code,401)
        self.assertEqual(client.post('/api/research/team').status_code,405)
        self.assertEqual(client.get('/command/team/worker.zip').status_code,302)
        self.assertEqual(client.get('/command/team/inputs.zip').status_code,302)
        with client.session_transaction() as session:session['authenticated']=True
        self.assertFalse(client.get('/api/research/team').json['fresh'])


if __name__=='__main__':unittest.main()
