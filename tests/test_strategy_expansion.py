import json,sqlite3,tempfile,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
import strategy_expansion as x
from strategy_catalog import definitions,FAMILIES,ROLE_FIELDS,COMMON_FIELDS
from strategy_models import features,matches,outcome
from research_references import directory,earnings
from research_team.worker import compatible_method,attach_expansion
from research_valuation_refresh import evidence

class ExpansionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.now=datetime(2026,12,31,0,30,tzinfo=timezone.utc).timestamp()
        sessions=[];day=datetime(2026,7,1,tzinfo=timezone.utc)
        while day<datetime(2027,6,1,tzinfo=timezone.utc):
            if day.weekday()<5:sessions.append({'date':day.date().isoformat(),'open':day.replace(hour=14,minute=30).timestamp(),'close':day.replace(hour=21).timestamp()})
            day+=timedelta(days=1)
        self.payload={'schema':1,'source':'alpaca-calendar','fetched_at':self.now-60,'start':'2026-07-01','end':'2027-05-31','sessions':sessions}
        self.calendar=self.root/'calendar.json';self.calendar.write_text(json.dumps(self.payload));self.cal=x.calendar(self.calendar,self.now)
        self.watch=self.root/'watch';(self.watch/'symbols').mkdir(parents=True)
        (self.watch/'state.json').write_text(json.dumps({'universe':['AAA','SPY']}))
        rows=[]
        for i,s in enumerate(sessions):
            if s['date']>'2026-12-30':break
            c=10+i*.05;rows.append({'t':s['date']+'T05:00:00Z','o':c-.03,'h':c+.04,'l':c-.05,'c':c,'v':10000})
        self.value={'fetched_at':self.now-10,'asof':'2026-12-30','ohlcv':rows}
        for sym in ['AAA','SPY']:(self.watch/'symbols'/(sym+'.json')).write_text(json.dumps(self.value))
    def tearDown(self):self.tmp.cleanup()
    def run_research(self,now=None):
        return x.run(store=self.root/'store',watch=self.watch,references=self.root/'ref',valuation=self.root/'val',observations=self.root/'obs',
                     intraday=self.root/'minutes',calendar_path=self.calendar,scanner=self.root/'absent.sqlite',now=now or self.now)
    def test_all_families_and_roles_have_contract(self):
        specs=definitions();self.assertEqual(len(specs),36);self.assertEqual(len(FAMILIES),9)
        self.assertIn('shadow_setups',FAMILIES);self.assertIn('news',COMMON_FIELDS);self.assertIn('trading_observation',COMMON_FIELDS)
        self.assertEqual(len(ROLE_FIELDS),16);self.assertTrue(all(s['execution_enabled'] is False and s['automatic_promotion'] is False for s in specs))
    def test_prospective_entry_immutability_and_updates(self):
        report=self.run_research();self.assertEqual(report['variant_count'],36);self.assertGreater(report['new_observations'],0)
        db=sqlite3.connect(self.root/'store/journal.sqlite3');old=db.execute('select id,observed,entry,context from facts order by id').fetchall()
        self.assertTrue(all(r[2]>self.now for r in old));self.assertEqual(db.execute('select count(*) from outcomes').fetchone()[0],0)
        self.assertTrue(all(db.execute('select registered from definitions where id=(select definition from facts where id=?)',(r[0],)).fetchone()[0]<=r[1] for r in old))
        self.run_research(self.now+60);self.assertEqual(old,db.execute('select id,observed,entry,context from facts order by id').fetchall())
        self.assertIn('source_hashes',report['examples'][0]);self.assertEqual((self.root/'store/symbols').stat().st_mode & 0o777,0o755);db.close()
    def test_default_rotation_examines_more_than_one_hundred_symbols(self):
        universe=['A'+chr(65+i//26)+chr(65+i%26) for i in range(130)]
        (self.watch/'state.json').write_text(json.dumps({'universe':universe}))
        report=self.run_research()
        self.assertEqual(report['coverage']['rotating_batch_size'],120)
        self.assertGreaterEqual(report['coverage']['symbols_examined_this_batch'],120)
        self.assertEqual(report['ranking_limit_per_family'],150)
        self.assertEqual(set(report['ranked_symbols_by_family']),set(FAMILIES))

    def test_future_prices_and_missing_sessions_block(self):
        future=dict(self.value,fetched_at=self.now+1);self.assertEqual(x.daily_rows(future,self.cal,self.now)[2],'invalid_price_observation')
        gap=dict(self.value,ohlcv=self.value['ohlcv'][:20]+self.value['ohlcv'][21:]);self.assertEqual(x.daily_rows(gap,self.cal,self.now)[2],'missing_daily_sessions')
    def test_daily_maturity_requires_entire_horizon_and_observation_buffer(self):
        j=x.Journal(self.root/'journal.sqlite3');entry=self.cal.records['2026-12-30']['open'];spec=j.register(entry-2000)[0]
        j.add(spec,'AAA','2026-12-29',entry-1000,entry,{'symbol':'AAA'})
        x.mature(j,self.cal,self.watch,self.root/'minutes',self.now)
        self.assertEqual(j.db.execute('select count(*) from outcomes').fetchone()[0],1)
        self.assertEqual(j.db.execute('select horizon from outcomes').fetchone()[0],1)
        # A candle already touching the target cannot finalize five missing sessions.
        value=dict(self.value,fetched_at=self.cal.records['2026-12-30']['close']+7199)
        (self.watch/'symbols/AAA.json').write_text(json.dumps(value))
        j.db.execute('delete from outcomes');x.mature(j,self.cal,self.watch,self.root/'minutes',self.now)
        self.assertEqual(j.db.execute('select count(*) from outcomes').fetchone()[0],0);j.db.close()
    def test_classification_cannot_be_inferred_from_price_or_name(self):
        spec=next(s for s in definitions() if s['family']=='smallcap_setups')
        self.assertEqual(x.eligible(spec,{},dict(observed_at=self.now,market_cap_vendor_units=500),[],'2026-12-30',self.now,None),'verified_market_cap_units_missing')
        etf=definitions()[0];self.assertEqual(x.eligible(etf,{'etf':True,'observed_at':0},{},[],'2026-12-30',self.now,None),'fresh_etf_classification_missing')
        self.assertIsNone(x.eligible(etf,{'etf':True,'observed_at':self.now},{},[],'2026-12-30',self.now,None))
    def test_earnings_timing_and_actuals(self):
        spec=next(s for s in definitions() if s['family']=='earnings_reaction_setups')
        event={'date':'2026-12-30','observed_at':self.now,'reported_actuals_available':True,'hour':'amc'}
        self.assertIsNotNone(x.eligible(spec,{}, {},[event],'2026-12-30',self.now,None))
        self.assertIsNone(x.eligible(spec,{}, {},[event],'2026-12-31',self.now,None))
        event['reported_actuals_available']=False
        self.assertIsNotNone(x.eligible(spec,{}, {},[event],'2026-12-31',self.now,None))
    def test_actual_near_miss_and_true_gap(self):
        rows=self.value['ohlcv'][-60:];f=features(rows);self.assertAlmostEqual(f['gap_pct'],(rows[-1]['o']/rows[-2]['c']-1)*100)
        self.assertFalse(matches('skip_price',f,skip={'reason':'price floor','decision':'not_observed'}))
        self.assertTrue(matches('skip_price',f,skip={'reason':'price floor','decision':'skip'}))
    def test_conservative_costs_and_gap_stop(self):
        result=outcome([{'o':100,'h':120,'l':90,'c':110}],.06,.12,[.1,.25,.5]);self.assertAlmostEqual(result['gross_pct'],-6)
        self.assertAlmostEqual(result['net_pct_by_cost']['0.5'],-6.5);self.assertFalse(result['actual_fill'])
        result=outcome([{'o':100,'h':101,'l':99,'c':100},{'o':80,'h':90,'l':79,'c':85}],.06,.12,[.1]);self.assertAlmostEqual(result['gross_pct'],-20)
    def test_metadata_parsers_and_ipo_units(self):
        raw=b'Symbol|Security Name|Test Issue|ETF\nABC|ABC fund|N|Y\nZZ|Test|Y|N\nFile Creation Time: test|||\n'
        rows,_=directory(raw,'fixture',self.now);self.assertEqual(list(rows),['ABC']);self.assertTrue(rows['ABC']['etf'])
        with self.assertRaises(ValueError):directory(raw.split(b'File Creation')[0],'fixture',self.now)
        row=evidence('ABC',{'ticker':'ABC','ipo':'2025-01-01','marketCapitalization':123},{},self.now)
        self.assertEqual(row['ipo_date'],'2025-01-01');self.assertNotIn('verified_market_cap_usd',row)
    def test_context_only_worker_retains_frozen_methods(self):
        config=json.loads(Path('research_team/config.json').read_text());old=config['context_only_compatibility']['method_version']
        self.assertEqual(compatible_method(config,'new-code'),old)
        config['context_only_compatibility']['analysis_sha256']['analysts.py']='0'*64
        self.assertEqual(compatible_method(config,'new-code'),'new-code')
        for role in ROLE_FIELDS:
            payload={};attach_expansion(payload,{'expansion':{'available':True,'role_fields':ROLE_FIELDS,'variant_count':36,'examples':[{'news':{},'trading_observation':{}}]}},role)
            self.assertEqual(payload['expanded_research']['role_fields'],ROLE_FIELDS[role]);self.assertIn('trading_observation',payload['expanded_research']['examples'][0])

if __name__=='__main__':unittest.main()

class IntradayTests(unittest.TestCase):
    def test_intraday_collector_has_no_orders_and_retains_session(self):
        import research_intraday as m
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);watch=root/'watch';watch.mkdir();(watch/'state.json').write_text(json.dumps({'universe':['AAA']}))
            now=datetime(2026,12,30,16,tzinfo=timezone.utc).timestamp();opened=now-3600
            cal=root/'calendar.json';cal.write_text(json.dumps({'fetched_at':now,'sessions':[{'date':'2026-12-30','open':opened,'close':now+3600}]}))
            class Feed:
                def bars(self,symbols,day):
                    return {'AAA':[{'t':datetime.fromtimestamp(opened+i*60,timezone.utc).isoformat(),'o':10,'h':11,'l':9,'c':10,'v':10} for i in range(60)]},100
            result=m.collect(Feed(),store=root/'out',watch=watch,now=now,calendar_path=cal)
            self.assertFalse(result['execution_enabled']);self.assertEqual(result['daily_payload_bytes'],100)
            cached=json.loads((root/'out/sessions/2026-12-30/AAA.json').read_text())
            self.assertEqual(len(cached['bars']),59) # Last minute lacks finality buffer.
            self.assertEqual((root/'out/symbols').stat().st_mode & 0o777,0o755)
            self.assertEqual((root/'out/sessions/2026-12-30').stat().st_mode & 0o777,0o755)
    def test_failed_response_charges_budget_and_no_retry(self):
        import research_intraday as m
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'watch').mkdir();(root/'watch/state.json').write_text(json.dumps({'universe':['AAA']}))
            now=datetime(2026,12,30,16,tzinfo=timezone.utc).timestamp();cal=root/'cal.json';cal.write_text(json.dumps({'fetched_at':now,'sessions':[{'date':'2026-12-30','open':now-3600,'close':now+3600}]}))
            class Feed:
                calls=0
                def bars(self,*args):self.calls+=1;raise ValueError('oversized or invalid')
            feed=Feed();r=m.collect(feed,store=root/'out',watch=root/'watch',now=now,calendar_path=cal)
            self.assertEqual(feed.calls,1);self.assertEqual(r['daily_payload_bytes'],2000001);self.assertEqual(r['status'],'provider_unavailable')
