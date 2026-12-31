import ast,json,tempfile,unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
import research_nomination as n

class NominationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.now=datetime(2026,12,31,1,tzinfo=timezone.utc).timestamp()
        self.project=self.root/'project';self.watch=self.root/'watch';self.expansion=self.root/'expansion';self.publish=self.root/'publish';self.cal=self.root/'calendar.json'
        for folder in [self.project/'paper_switch_data',self.project/'static/research',self.watch/'symbols',self.expansion]:folder.mkdir(parents=True)
        dates=['2026-12-28','2026-12-29','2026-12-30','2026-12-31','2027-01-04','2027-01-05','2027-01-06','2027-01-07','2027-01-08']
        sessions=[dict(date=d,open=datetime.fromisoformat(d+'T14:30:00+00:00').timestamp(),close=datetime.fromisoformat(d+'T21:00:00+00:00').timestamp()) for d in dates]
        self.calendar=dict(schema=1,source='alpaca-calendar',fetched_at=self.now-60,start=dates[0],end=dates[-1],sessions=sessions);self.cal.write_text(json.dumps(self.calendar))
        (self.watch/'state.json').write_text(json.dumps({'universe':['AAA','BBB','CCC']}))
        self.shadow={'version':1,'execution_enabled':False,'updated_at':self.now-5,'families':{'shadow_setups':[dict(symbol='BBB',score=90,reference='2026-12-30',observed=self.now-10)]}}
        self.paper={'context':{'endpoint':'https://paper-api.alpaca.markets','now':datetime.fromtimestamp(self.now-10,timezone.utc).isoformat()},
                    'scanner_source_timestamp':datetime.fromtimestamp(self.now-100,timezone.utc).isoformat(),
                    'candidates':[{'symbol':'AAA','score':90}], 'scanner_rows':[{'symbol':'AAA','daily_bar_asof':'2026-12-30'}],
                    'decision':{'version':'paper-entry-filters-v1','paper_only':True,'selected':'trend_continuation_v1'}}
        for symbol in ['AAA','BBB','CCC']:self.price(symbol)
        self.sources()
    def tearDown(self):self.tmp.cleanup()
    def price(self,symbol,asof='2026-12-30',price=10,fetched=None):
        value=dict(status='scored',asof=asof,price=price,fetched_at=fetched or self.now-10,
                   ohlcv=[dict(t=asof+'T05:00:00Z',o=price,h=price+1,l=price-1,c=price,v=100)])
        (self.watch/'symbols'/(symbol+'.json')).write_text(json.dumps(value))
    def sources(self):
        (self.expansion/'rankings.json').write_text(json.dumps(self.shadow));(self.project/'paper_switch_data/latest.json').write_text(json.dumps(self.paper))
    def run_bridge(self,now=None):
        return n.run(project=self.project,watch=self.watch,expansion=self.expansion,publish=self.publish,calendar_path=self.cal,now=now or self.now)
    def test_paper_and_shadow_both_nominate_without_orders_or_boosts(self):
        result=self.run_bridge();self.assertEqual({r['symbol'] for r in result['nominations']},{'AAA','BBB'})
        self.assertFalse(result['execution_enabled']);self.assertFalse(result['automatic_policy_changes'])
        self.assertTrue(all(r['win_probability'] is None and not r['strategy_deployment_approved'] for r in result['flags']))
        self.assertEqual(result['scanner_slots'],4)
    def test_future_and_stale_source_never_revived_by_report_time(self):
        self.shadow['families']['shadow_setups'][0]['observed']=self.now+1;self.sources();result=self.run_bridge()
        self.assertNotIn('BBB',{r['symbol'] for r in result['nominations']})
        self.shadow['families']['shadow_setups'][0]['observed']=self.now-3*86400;self.sources();result=self.run_bridge()
        row=next(r for r in result['flags'] if r['symbol']=='BBB');self.assertEqual(row['reason'],'source_requires_new_observation')
    def test_current_price_finality_and_floor_are_required(self):
        self.price('BBB',price=2);result=self.run_bridge();self.assertEqual(next(r for r in result['flags'] if r['symbol']=='BBB')['reason'],'existing_live_price_floor_not_met')
        self.price('BBB',fetched=self.now+1);result=self.run_bridge();self.assertNotIn('BBB',{r['symbol'] for r in result['nominations']})
        self.price('BBB',fetched=datetime(2026,12,30,22,59,tzinfo=timezone.utc).timestamp());result=self.run_bridge()
        self.assertNotIn('BBB',{r['symbol'] for r in result['nominations']})
    def test_unverified_paper_endpoint_and_missing_session_do_not_actuate(self):
        self.paper['context']['endpoint']='https://api.alpaca.markets';self.sources();result=self.run_bridge()
        self.assertNotIn('AAA',{r['symbol'] for r in result['flags']})
        self.paper['context']['endpoint']='https://paper-api.alpaca.markets';self.paper['scanner_rows'][0].pop('daily_bar_asof');self.sources()
        result=self.run_bridge();self.assertEqual(next(r for r in result['flags'] if r['symbol']=='AAA')['reason'],'source_session_requires_refresh')
    def test_weekend_uses_last_actual_exchange_session(self):
        now=datetime(2027,1,3,17,tzinfo=timezone.utc).timestamp();self.calendar['fetched_at']=now-60;self.cal.write_text(json.dumps(self.calendar))
        self.shadow.update(updated_at=now-5);self.shadow['families']['shadow_setups'][0].update(reference='2026-12-31',observed=now-10)
        self.price('BBB',asof='2026-12-31',fetched=now-20);self.sources();result=self.run_bridge(now)
        self.assertEqual(result['asof'],'2026-12-31');self.assertIn('BBB',{r['symbol'] for r in result['nominations']});self.assertFalse(result['execution_enabled'])
    def test_linked_scanner_outcome_requires_actual_provenance_id(self):
        first=self.run_bridge();flag=next(r for r in first['flags'] if r['symbol']=='BBB')
        scanner={'updated_at':self.now,'decisions':[dict(symbol='BBB',decision='skip',reason='Below liquidity floor')],
                 'research_nominations':[{'symbol':'BBB','origins':[flag]}]}
        (self.project/'static/research/scanner_run_latest.json').write_text(json.dumps(scanner));second=self.run_bridge()
        self.assertEqual(next(r for r in second['flags'] if r['symbol']=='BBB')['last_scanner_result']['decision'],'skip')
        scanner['research_nominations']=[];(self.project/'static/research/scanner_run_latest.json').write_text(json.dumps(scanner));third=self.run_bridge()
        self.assertIsNone(next(r for r in third['flags'] if r['symbol']=='BBB')['last_scanner_result'])
    def test_scanner_rejects_stale_reports_and_keeps_download_budget(self):
        from market_scanner_v2 import research_symbols,merge_research_discovery,SYMBOLS
        result=self.run_bridge();path=self.publish/'latest.json'
        nominations=research_symbols('2026-12-30',path,self.now);self.assertEqual(len(nominations),2)
        self.assertEqual(research_symbols('2026-12-29',path,self.now),[]);self.assertEqual(research_symbols(None,path,self.now),[])
        self.assertEqual(research_symbols('2026-12-30',path,self.now+1801),[])
        expanded=merge_research_discovery(SYMBOLS,[str(i) for i in range(40)],nominations)
        self.assertEqual(len(expanded),40);self.assertIn('AAA',expanded);self.assertIn('BBB',expanded);self.assertEqual(len(SYMBOLS),31)
    def test_source_scores_do_not_affect_native_score_or_sizing(self):
        from market_scanner_v2 import select_candidates
        rows=[dict(symbol='AAA',price=10,final_score=50,entry_score=75,research_nomination={'source_score':100}),dict(symbol='BBB',price=10,final_score=80,entry_score=75)]
        out=select_candidates(rows,500);self.assertEqual(out[0]['symbol'],'BBB');self.assertEqual(out[1]['final_score'],50)
    def test_native_reader_cannot_use_a_research_score_to_bypass_live_floor(self):
        import importlib.util,time
        source=Path('deployment/ponder-live/ponder_live/signals.py');spec=importlib.util.spec_from_file_location('nomination_native_signals',source)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        feed=self.root/'candidates.json';feed.write_text(json.dumps([dict(symbol='AAA',price=10,final_score=50,entry_score=90,entry_zone='Healthy Entry Zone',research_nomination={'source_score':100})]))
        limits={'signal_max_age_s':900,'min_final_score':72,'min_entry_score':74}
        self.assertEqual(module.load_candidates(feed,limits,time.time()),[])

    def test_bridge_module_has_no_network_or_order_client_import(self):
        tree=ast.parse(Path(n.__file__).read_text());imports=[]
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):imports.extend(alias.name.split('.')[0] for alias in node.names)
            if isinstance(node,ast.ImportFrom):imports.append((node.module or '').split('.')[0])
        self.assertFalse(set(imports)&{'requests','urllib','alpaca','alpaca_trade_api','bot','socket','subprocess'})

if __name__=='__main__':unittest.main()
