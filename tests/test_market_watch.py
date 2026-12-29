import copy
import io
import json
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError

from research_market_watch import analyze, discover, refresh
from research_news_refresh import refresh_multiple, parse_rss, importance
from research_valuation_refresh import evidence,compare_peers,company_news,refresh as valuation_refresh


def history(n=300):
    day=datetime(2025,1,2,5,tzinfo=timezone.utc)
    rows=[]
    while len(rows)<n:
        if day.weekday()<5:
            p=10+len(rows)*.05
            rows.append(dict(t=day.isoformat(),o=p,h=p+.2,l=p-.2,c=p,v=10000))
        day+=timedelta(days=1)
    return rows


class MarketWatch(unittest.TestCase):
    def test_trends_use_completed_history_and_keep_valuation_unknown(self):
        rows=history();asof=rows[-1]['t'][:10]
        report=analyze('ABC',rows,asof)
        self.assertEqual(report['status'],'scored')
        self.assertEqual(report['trend'],'up')
        self.assertIsNone(report['market_cap'])
        self.assertIsNone(report['fundamental_value_score'])
        self.assertEqual(len(report['graph']),300)
        self.assertGreater(report['returns_pct']['63'],0)
        with_future=rows+[dict(rows[-1],t='2030-01-02T05:00:00Z',c=999,h=1000)]
        self.assertEqual(analyze('ABC',with_future,asof)['price'],report['price'])

    def test_new_listing_is_not_assigned_long_term_score(self):
        rows=history(100)
        report=analyze('ABC',rows,rows[-1]['t'][:10])
        self.assertEqual(report['status'],'scored')
        self.assertIsNotNone(report['scores']['short'])
        self.assertIsNone(report['scores']['medium'])
        self.assertIsNone(report['scores']['long'])
        self.assertIsNone(report['returns_pct']['251'])

    def test_missing_recent_session_withholds_score(self):
        self.assertEqual(analyze('ABC',history(),'2030-01-01')['status'],'stale_history')

    def test_invalid_duplicate_bars_rejected(self):
        rows=history()
        with self.assertRaises(ValueError):analyze('ABC',rows+[rows[-1]],rows[-1]['t'][:10])
        rows[-1]['h']=0
        with self.assertRaises(ValueError):analyze('ABC',rows,rows[-1]['t'][:10])

    def test_discovery_is_not_a_large_cap_list_or_a_price_filter(self):
        base=dict(symbol='TINY',status='active',tradable=True,exchange='NASDAQ',**{'class':'us_equity'})
        rows=[base,dict(base,symbol='ETF'),dict(base,symbol='BAD/../PATH'),dict(base,symbol='OTC',exchange='OTC'),dict(base,symbol='OLD',status='inactive')]
        self.assertEqual(discover(rows),['ETF','TINY'])

    def test_resumable_batches_report_unscanned_and_withhold_stale_rankings(self):
        bars=history();asof=bars[-1]['t'][:10]
        now=datetime.fromisoformat(asof+'T23:00:00+00:00').timestamp()
        class Api:
            def get(self,kind,params):
                if kind=='assets':return [dict(symbol=s,status='active',tradable=True,exchange='NASDAQ',**{'class':'us_equity'}) for s in ('ABC','DEF','SPY')]
                if kind=='calendar':return [dict(date=b['t'][:10],close='16:00') for b in bars]
                if kind=='bars':return {'bars':{s:copy.deepcopy(bars) for s in params['symbols'].split(',')}}
                raise AssertionError('mutating endpoint')
        with tempfile.TemporaryDirectory() as directory:
            store=Path(directory)
            first=refresh(Api(),store,now,1)
            self.assertEqual(first['coverage']['eligible_listed_us_symbols'],3)
            self.assertEqual(first['coverage']['seen'],2) # first asset + benchmark
            self.assertEqual(first['coverage']['unscanned'],1)
            second=refresh(Api(),store,now+1,1)
            self.assertEqual(second['coverage']['seen'],3)
            self.assertFalse(second['execution_enabled'])
            self.assertIn('20',second['price_bands'])
            self.assertTrue((store/'symbols/ABC.json').exists())

    def test_exchange_session_gaps_withhold_trend_scores(self):
        rows=history();asof=rows[-1]['t'][:10]
        report=analyze('ABC',rows[:100]+rows[101:],asof,session_dates=[r['t'][:10] for r in rows])
        self.assertEqual(report['status'],'insufficient_session_coverage')
        self.assertNotIn('scores',report)


class News(unittest.TestCase):
    def test_rss_retains_original_date_and_rejects_entity_documents(self):
        raw=b'<rss><channel><item><title>Decision</title><link>https://example.org/a</link><pubDate>Mon, 28 Dec 2026 16:00:00 GMT</pubDate></item></channel></rss>'
        rows=parse_rss(raw,'Official')
        self.assertEqual(rows[0]['source'],'Official')
        self.assertEqual(rows[0]['datetime'],datetime(2026,12,28,16,tzinfo=timezone.utc).timestamp())
        with self.assertRaises(ValueError):parse_rss(b'<!DOCTYPE rss><rss/>','Official')

    def test_partial_news_outage_is_visible_without_relabeling_old_dates(self):
        now=datetime(2026,12,28,17,tzinfo=timezone.utc).timestamp()
        class Opener:
            def open(self,request,timeout):
                self.last=request
                if 'finnhub' in request.full_url:
                    raise HTTPError(request.full_url,403,'private error',{},None)
                return io.BytesIO(b'<rss><channel><item><title>Policy decision</title><link>https://example.org/a</link><pubDate>Mon, 28 Dec 2026 16:00:00 GMT</pubDate></item></channel></rss>')
        with tempfile.TemporaryDirectory() as directory:
            report=refresh_multiple(Path(directory)/'news.json','SECRET',Opener(),now)
            self.assertEqual(report['status'],'current')
            self.assertEqual(len(report['news']),1)
            self.assertEqual(sum(r['status']=='unavailable' for r in report['sources']),3)
            self.assertNotIn('SECRET',json.dumps(report))
            self.assertFalse(report['execution_enabled'])

    def test_attention_is_not_bullishness_and_rumors_are_labeled(self):
        row=importance(dict(headline='Unconfirmed merger rumor',datetime=1000),1001)
        self.assertEqual(row['reporting_state'],'unverified_language')
        self.assertNotIn('buy',row)


class Valuation(unittest.TestCase):
    def test_cheap_price_or_low_pe_is_not_intrinsic_undervaluation(self):
        row=evidence('ABC',{'ticker':'ABC','finnhubIndustry':'Hardware','currency':'USD'},
                     {'metric':{'peTTM':4,'epsTTM':1,'pbQuarterly':float('nan')}},1000)
        self.assertEqual(row['valuation_label'],'unknown_intrinsic_value')
        self.assertIsNone(row['metrics']['price_to_book_quarterly'])
        self.assertIsNone(row['potential_score'])
        self.assertEqual(row['observed_at'],1000)
        self.assertFalse(row['execution_enabled'])

    def test_peer_comparison_requires_coverage_and_does_not_make_fair_value_claim(self):
        row=evidence('ABC',{'ticker':'ABC','finnhubIndustry':'Hardware','currency':'USD'},{'metric':{'peTTM':4}},1000)
        self.assertEqual(compare_peers(row,[],1001)['status'],'insufficient_profitable_peer_coverage')
        peers=[dict(row,symbol='P'+str(i),metrics={'pe_ttm':10+i}) for i in range(10)]
        comparison=compare_peers(row,peers,1001)
        self.assertEqual(comparison['flag'],'low_relative_multiple_review')
        self.assertIsNone(comparison['intrinsic_value'])
        self.assertEqual(compare_peers(row,peers,200000)['status'],'insufficient_profitable_peer_coverage')

    def test_company_news_cannot_supply_future_or_unsafe_links(self):
        valid=dict(datetime=1000,url='https://example.org/news',headline='Reported contract',source='Example')
        rows=company_news([valid,dict(valid),dict(valid,datetime=1002),dict(valid,url='javascript:alert(1)')],1001)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['published_at'],1000)

    def test_current_metrics_are_archived_without_backdating_and_news_failure_is_separate(self):
        class Feed:
            calls=[]
            def get(self,kind,symbol):
                self.calls.append(kind)
                if kind=='company-news':raise ValueError('News unavailable')
                return {'ticker':symbol,'name':'Example'} if kind=='profile2' else {'metric':{'peTTM':9}}
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory);watch=base/'watch';(watch/'symbols').mkdir(parents=True)
            (watch/'symbols'/'ABC.json').write_text('{}')
            (watch/'latest.json').write_text(json.dumps({'updated_at':200000,'price_bands':{}}))
            feed=Feed();report=valuation_refresh(feed,base/'value',watch,200001)
            self.assertEqual(report['metrics_available'],1)
            self.assertEqual(len(list((base/'value/snapshots').glob('*.json'))),1)
            row=json.loads((base/'value/symbols/ABC.json').read_text())
            self.assertEqual(row['company_news_status'],'unavailable')
            self.assertEqual(row['observed_at'],200001)
            valuation_refresh(feed,base/'value',watch,200002)
            self.assertEqual(len(feed.calls),3,'Do not recollect a current snapshot or retry a news failure immediately')


class ScannerIntegration(unittest.TestCase):
    def test_discovery_is_bounded_and_rejects_stale_or_invalid_history(self):
        from market_scanner_v2 import discovery_symbols
        rows=[dict(symbol=s,price=10,status='scored',asof='2026-12-28') for s in ('ABC','DEF','BAD/../PATH')]
        payload=dict(version=1,updated_at=1000,asof='2026-12-28',tops={'short':rows},coverage={})
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'report.json';p.write_text(json.dumps(payload))
            self.assertEqual(discovery_symbols(p,1001,1)[0],['ABC'])
            self.assertEqual(discovery_symbols(p,1001)[0],['ABC','DEF'])
            self.assertEqual(discovery_symbols(p,100000)[0],[])
            payload['tops']['short'][0]['status']='stale_history';p.write_text(json.dumps(payload))
            self.assertEqual(discovery_symbols(p,1001)[0],['DEF'])

    def test_affordable_candidates_are_not_crowded_out_by_expensive_leaders(self):
        from market_scanner_v2 import select_candidates
        rows=[dict(symbol='BIG'+str(i),price=500,final_score=95-i/10,entry_score=90) for i in range(25)]
        rows.append(dict(symbol='SMALL',price=12,final_score=75,entry_score=75))
        selected=select_candidates(rows,500)
        self.assertLessEqual(len(selected),20)
        self.assertIn('SMALL',{r['symbol'] for r in selected})
        self.assertEqual(selected[0]['final_score'],95)
        self.assertTrue(all(r['final_score'] in {x['final_score'] for x in rows} for r in selected))

    def test_live_price_and_liquidity_floor_are_preserved(self):
        import market_scanner_v2 as scanner
        import pandas as pd
        dates=pd.date_range('2026-11-01',periods=22)
        frame=pd.DataFrame({'Close':[2.0]*22,'Volume':[2_000_000]*22},index=dates)
        decisions=[]
        with patch.object(scanner.yf,'download',return_value=frame):
            self.assertIsNone(scanner.score_symbol('ABC',decisions))
        self.assertIn('$5',decisions[0]['reason'])
        self.assertEqual(scanner.MIN_AVG_VOLUME,1_000_000)

    def test_markdown_export_contains_reasons_without_claiming_a_fill(self):
        from scanner_journal import export
        report=dict(updated_at=1798491600,legacy_symbols=31,discovered_symbols=4,symbols_attempted=35,
                    decisions=[dict(symbol='ABC',decision='skip',reason='Below volume floor')])
        with tempfile.TemporaryDirectory() as directory:
            p=export(report,[],Path(directory))
            value=p.read_text();self.assertIn('Below volume floor',value)
            self.assertIn('not an order',value)
            self.assertIn('https://finance.yahoo.com/quote/ABC/history/',value)

    def test_dashboard_watch_routes_require_authentication(self):
        from flask import Flask
        from new_ponder_site.research_team_views import register
        root=Path(__file__).resolve().parents[1]
        app=Flask('watch-test',template_folder=str(root/'new_ponder_site/templates'))
        app.secret_key='offline-test-only';register(app)
        client=app.test_client()
        self.assertEqual(client.get('/command/watch').status_code,302)
        self.assertEqual(client.get('/api/research/watch').status_code,401)
        with client.session_transaction() as session:session['authenticated']=True
        self.assertEqual(client.get('/command/watch').status_code,200)
        self.assertEqual(client.get('/api/research/watch/BAD:PATH').status_code,400)


if __name__=='__main__':unittest.main()
