import copy,hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,timezone
import regime_inputs as gate
from news_terms import derive,from_flags
from research_news_refresh import refresh_multiple

NOW=datetime(2027,1,1,19,tzinfo=timezone.utc).timestamp()
BAR=datetime(2026,12,31,20,55,tzinfo=timezone.utc).timestamp()
class Calendar:
 records={'2026-12-31':{'open':BAR-23000,'close':BAR+300},'2027-01-04':{'open':NOW+230000,'close':NOW+250000}}

def article(**changes):
 row={'headline':'Fed rates and oil','source':'Agency','url':'https://example.org/a','datetime':NOW-60,'feed_ids':['finnhub_general'],'legacy_signal':derive('Fed rates and oil')}
 row.update(changes);return row

def news(rows=None):return {'updated_at':NOW,'news_schema':2,'sources':[{'source':'finnhub_general','status':'current','fetched_at':NOW}], 'news_by_feed':{'finnhub_general':[article()] if rows is None else rows}}

class Inputs(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.path=self.root/'news.json'
 def write(self,value):self.path.write_text(json.dumps(value));return gate.news_input(self.path,NOW)
 def context(self):
  path=self.root/'static/research';path.mkdir(parents=True,exist_ok=True)
  value={'updated_at':datetime.fromtimestamp(NOW,timezone.utc).isoformat(),'overnight_brief':{'index_moves':[{'symbol':s,'price':100,'change_1d_pct':1,'observed_at':NOW,'daily_bar_asof':'2026-12-31'} for s in ['SPY','QQQ','IWM','DIA']]},'sell_intelligence':{'sell_candidates':[{'symbol':'AAPL','sell_pressure':10,'observed_at':NOW,'bar_at':datetime.fromtimestamp(BAR,timezone.utc).isoformat()}]},'trade_ready':[]}
  (path/'market_intelligence_latest.json').write_text(json.dumps(value));return path,value
 def test_valid_general_original_publication_and_exact_hash(self):
  r=self.write(news());self.assertTrue(r['usable']);self.assertEqual(r['items'][0]['published_at'],NOW-60);self.assertEqual(r['snapshot_sha256'],hashlib.sha256(self.path.read_bytes()).hexdigest())
 def test_provider_must_be_fresh_even_when_report_republished(self):
  for observed in [NOW-901,NOW+1,None,'2027-01-01T19:00:00']:
   value=news();value['sources'][0]['fetched_at']=observed;self.assertFalse(self.write(value)['usable'])
 def test_invalid_or_unverified_articles_never_become_votes(self):
  for changes in [{'datetime':NOW+1},{'datetime':NOW-172801},{'datetime':float('nan')},{'datetime':'2027-01-01'},{'headline':'Unconfirmed war rumor'},{'feed_ids':['finnhub_forex']},{'feed_ids':None},{'url':'http://example.org/a'},{'legacy_signal':{}},{'legacy_signal':None}]:
   self.assertFalse(self.write(news([article(**changes)]))['usable'],changes)
 def test_forex_and_merged_front_page_cannot_replace_general(self):
  value=news();value['news']=[article(feed_ids=['finnhub_forex'])]*30;self.assertTrue(self.write(value)['usable'])
  value['news_by_feed']={'finnhub_forex':[article()]};self.assertFalse(self.write(value)['usable'])
 def test_empty_success_is_distinct_from_all_rejected(self):
  value=news([]);self.assertFalse(self.write(value)['usable']);value['sources'][0]['status']='no_current_headlines';self.assertTrue(self.write(value)['usable'])
 def test_malformed_envelopes_fail_without_exceptions(self):
  for changes in [{'sources':None},{'news_by_feed':None},{'news_by_feed':{'finnhub_general':None}},{'news_schema':1}]:
   value=news();value.update(changes);self.assertFalse(self.write(value)['usable'])
 def test_dated_context_ignores_legacy_june_brief(self):
  path,value=self.context();(path/'overnight_brief_latest.json').write_text(json.dumps({'risk_score':100,'news_impact':100}))
  a,b,result=gate.context_input(self.root,Calendar(),NOW);self.assertTrue(result['usable']);self.assertEqual(a['risk_score'],80)
 def test_republishing_does_not_revive_old_observations_or_wrong_session(self):
  for key,bad in [('observed_at',NOW-1801),('daily_bar_asof','2026-06-26')]:
   path,value=self.context();value['overnight_brief']['index_moves'][0][key]=bad;(path/'market_intelligence_latest.json').write_text(json.dumps(value));self.assertFalse(gate.context_input(self.root,Calendar(),NOW)[2]['usable'])
 def test_sell_bar_must_be_inside_verified_reference_session(self):
  for bad in ['2026-12-31T20:55:00','2026-12-31T23:00:00+00:00','2026-06-26T15:00:00+00:00']:
   path,value=self.context();value['sell_intelligence']['sell_candidates'][0]['bar_at']=bad;(path/'market_intelligence_latest.json').write_text(json.dumps(value));self.assertFalse(gate.context_input(self.root,Calendar(),NOW)[2]['usable'])
 def test_intraday_sell_uses_current_session_daily_context_uses_prior_close(self):
  path,value=self.context();now=NOW+240000;cal=Calendar();bar=cal.records['2027-01-04']['open']+60
  value['updated_at']=datetime.fromtimestamp(now,timezone.utc).isoformat()
  for r in value['overnight_brief']['index_moves']:r['observed_at']=now
  value['sell_intelligence']['sell_candidates'][0].update(observed_at=now,bar_at=datetime.fromtimestamp(bar,timezone.utc).isoformat())
  (path/'market_intelligence_latest.json').write_text(json.dumps(value));self.assertTrue(gate.context_input(self.root,cal,now)[2]['usable'])
 def test_atomic_ready_publication_and_explicit_fallback(self):
  self.context();self.write(news())
  with patch.object(gate,'calendar',return_value=Calendar()):
   r=gate.run(self.root,self.path,now=NOW);self.assertTrue(r['inputs_ready']);self.assertFalse(r['legacy_standalone_brief_used']);self.assertFalse(r['orders_enabled'])
   self.write(news([article(datetime=NOW-200000)]));r=gate.run(self.root,self.path,now=NOW);self.assertFalse(r['inputs_ready']);self.assertEqual(r['regime_score'],45);self.assertIsNone(r['news_impact']);self.assertEqual(r['top_news'],[])
  self.assertEqual(json.loads((self.root/'static/research/market_regime_filter_latest.json').read_text()),r)
 def test_legacy_terms_preserve_summary_and_related_without_exporting_them(self):
  result=derive('Company update','Fed oil earnings','NVDA AI');self.assertEqual(result['impact_score'],100);self.assertEqual(result['tags'],['macro','ai/semis','risk','earnings']);self.assertNotIn('summary',result)
  with self.assertRaises(ValueError):from_flags({'risk':True})
 def test_existing_classifier_boundaries(self):
  for risk,expected in [(80,65),(50,50),(20,30)]:self.assertEqual(gate.classify({'risk_score':risk},{},{})[0],expected)
 def test_publisher_preserves_source_times_and_summary_derived_terms(self):
  class Response:
   def __enter__(self):return self
   def __exit__(self,*args):pass
   def read(self,*args):return json.dumps([{'headline':'Company update','summary':'Fed oil','related':'','url':'https://example.org/a','datetime':NOW-60,'source':'Agency'}]).encode()
  class Opener:
   def open(self,*args,**kwargs):return Response()
  r=refresh_multiple(self.path,'test',Opener(),NOW);row=r['news_by_feed']['finnhub_general'][0]
  self.assertEqual(row['datetime'],NOW-60);self.assertEqual(row['legacy_signal']['impact_score'],85);self.assertNotIn('summary',row);self.assertTrue(gate.news_input(self.path,NOW)['usable'])
 def test_invalid_nonempty_provider_response_is_not_empty_success(self):
  class Response:
   def __enter__(self):return self
   def __exit__(self,*args):pass
   def read(self,*args):return json.dumps([{'headline':'stale','url':'https://example.org/a','datetime':1}]).encode()
  class Opener:
   def open(self,*args,**kwargs):return Response()
  refresh_multiple(self.path,'test',Opener(),NOW);self.assertFalse(gate.news_input(self.path,NOW)['usable'])

 def test_classifier_is_the_existing_formula_not_a_new_strategy(self):
  import ast
  source=ast.parse(Path(gate.__file__).read_text())
  function=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='classify')
  self.assertEqual(hashlib.sha256(ast.dump(function,include_attributes=False).encode()).hexdigest(),'f3b9892a0c2a769e883296ab4e21f7c60a46cd838d645949fcc57a636f1ddfc6')
