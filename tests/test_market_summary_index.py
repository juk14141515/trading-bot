import json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tests.test_market_watch import history
from research_market_watch import SummaryIndex,analyze,refresh
from datetime import datetime

class SummaryIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Path(self.temp.name);(self.store/'symbols').mkdir();self.now=1000
    def tearDown(self):self.temp.cleanup()
    def put(self,symbol='ABC',price=10,fetched=1000,status='scored'):
        value={'symbol':symbol,'analysis_version':2,'status':status,'asof':'2026-12-30','price':price,'fetched_at':fetched,
               'scores':{'short':70,'medium':60,'long':None},'ohlcv':[{'c':price}],'graph':[{'close':price}]}
        p=self.store/'symbols'/(symbol+'.json');tmp=p.with_suffix('.new');tmp.write_text(json.dumps(value));tmp.replace(p);return value
    def test_second_pass_does_not_reparse_unchanged_full_histories(self):
        raw=self.put()
        with SummaryIndex(self.store/'index.sqlite3') as index:
            first=index.summaries(['ABC'],self.store,'2026-12-30',self.now)
            self.assertEqual(first[4]['full_history_files_read'],1)
            with patch.object(index,'sync',side_effect=AssertionError('Unchanged raw history reparsed')):
                second=index.summaries(['ABC'],self.store,'2026-12-30',self.now)
            self.assertEqual(first[:4],second[:4]);self.assertEqual(second[4]['full_history_files_read'],0)
            self.assertNotIn('ohlcv',second[0][0]);self.assertNotIn('graph',second[0][0]);self.assertEqual(second[0][0]['fetched_at'],raw['fetched_at'])
    def test_atomic_replacement_invalidates_even_with_restored_time_and_size(self):
        self.put();p=self.store/'symbols/ABC.json';old=p.stat()
        with SummaryIndex(self.store/'index.sqlite3') as index:
            index.summaries(['ABC'],self.store,'2026-12-30',1000)
            self.put(price=11);os.utime(p,ns=(old.st_atime_ns,old.st_mtime_ns))
            result=index.summaries(['ABC'],self.store,'2026-12-30',1000)
            self.assertEqual(result[0][0]['price'],11);self.assertEqual(result[4]['full_history_files_read'],1)
    def test_future_or_old_price_times_do_not_become_fresh_after_indexing(self):
        self.put('AAA',fetched=1001);self.put('OLD',fetched=1)
        with SummaryIndex(self.store/'index.sqlite3') as index:
            first=index.summaries(['AAA','OLD'],self.store,'2026-12-30',1000)
            self.assertEqual([r['symbol'] for r in first[0]],['OLD'])
            second=index.summaries(['OLD'],self.store,'2026-12-30',172802)
            self.assertEqual(second[2],0);self.assertEqual(second[0],[])
    def test_bounded_bootstrap_discloses_pending_instead_of_reusing_wrong_rankings(self):
        for s in ('AAA','BBB','CCC'):self.put(s)
        with SummaryIndex(self.store/'index.sqlite3') as index:
            result=index.summaries(['AAA','BBB','CCC'],self.store,'2026-12-30',1000,maximum_sync=1)
            self.assertEqual(result[3],3);self.assertEqual(result[4]['pending'],2);self.assertEqual(len(result[0]),1)
            self.put('AAA',price=12)
            result=index.summaries(['AAA'],self.store,'2026-12-30',1000,maximum_sync=0)
            self.assertEqual(result[0],[]);self.assertEqual(result[4]['pending'],1)
    def test_corrupt_cache_isolated_and_symlinks_not_followed(self):
        p=self.store/'symbols/BAD.json';p.write_text('{not json')
        (self.store/'symbols/LINK.json').symlink_to(p)
        with SummaryIndex(self.store/'index.sqlite3') as index:
            result=index.summaries(['BAD','LINK'],self.store,'2026-12-30',1000)
            self.assertEqual(result[1],{'invalid_history':1});self.assertEqual(result[3],1)
    def test_compact_projection_matches_original_analyzer_fields(self):
        bars=history();raw=analyze('ABC',bars,bars[-1]['t'][:10]);raw.update(fetched_at=1000,ohlcv=bars)
        (self.store/'symbols/ABC.json').write_text(json.dumps(raw))
        with SummaryIndex(self.store/'index.sqlite3') as index:
            reports,counts,fresh,seen,_=index.summaries(['ABC'],self.store,raw['asof'],1000)
            self.assertEqual(reports[0],{k:v for k,v in raw.items() if k not in ('graph','ohlcv')});self.assertEqual((counts,fresh,seen),({'scored':1},1,1))
    def test_publication_timestamp_is_completion_and_prices_keep_original_time(self):
        bars=history();asof=bars[-1]['t'][:10];started=datetime.fromisoformat(asof+'T23:00:00+00:00').timestamp()
        class Api:
            def get(self,kind,params):
                if kind=='assets':return [dict(symbol='SPY',status='active',tradable=True,exchange='ARCA',**{'class':'us_equity'})]
                if kind=='calendar':return [dict(date=b['t'][:10],close='16:00') for b in bars]
                if kind=='bars':return {'bars':{'SPY':bars}}
                raise AssertionError('Unexpected endpoint')
        with patch('research_market_watch.time.time',side_effect=[started,started+40]):result=refresh(Api(),self.store,batch_size=1)
        self.assertEqual(result['analysis_started_at'],started);self.assertEqual(result['updated_at'],started+40)
        cached=json.loads((self.store/'symbols/SPY.json').read_text());self.assertEqual(cached['fetched_at'],started)

if __name__=='__main__':unittest.main()
