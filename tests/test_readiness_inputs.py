import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError

from research_news_refresh import sanitize, refresh


class InputsRepair(unittest.TestCase):
    def test_news_filters_stale_future_unsafe_and_duplicate_articles(self):
        good={'headline':'Current article','datetime':1000,'url':'https://example.org/story','source':'Existing feed'}
        rows=[good,dict(good),dict(good,datetime=-200000,url='https://example.org/old'),
              dict(good,datetime=1001,url='https://example.org/future'),dict(good,url='javascript:alert(1)')]
        self.assertEqual(sanitize(rows,1000),[good])

    def test_feed_failure_does_not_relabel_old_articles_as_current(self):
        class Fail:
            def open(self,*args,**kwargs):raise HTTPError('https://feed.invalid',401,'private token must not leak',{},None)
        with tempfile.TemporaryDirectory() as directory:
            value=refresh(Path(directory)/'news.json','do-not-publish',Fail(),1000)
            self.assertEqual(value['news'],[])
            self.assertEqual(value['failure_code'],'FEED_AUTH_REJECTED')
            self.assertNotIn('do-not-publish',json.dumps(value))

    def test_account_auth_error_is_sanitized_and_keeps_unknown_positions(self):
        spec=importlib.util.spec_from_file_location('staged_accounts',Path(__file__).resolve().parents[1]/'new_ponder_site/command_center/ponder_transition/accounts.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        class Fail:
            def __init__(self,*args):pass
            def get(self,*args):raise HTTPError('https://broker.invalid',401,'SECRET',{},None)
        profile={'schema':1,'mode':'live_observe','enabled':True,'expected_account_ref':'a'*64,'funding_intent_usd':'500'}
        value=module.AccountMonitor(profile,Fail).snapshot()
        self.assertEqual(value['failure_code'],'ACCOUNT_AUTH_REJECTED')
        self.assertIsNone(value['positions']);self.assertFalse(value['identity_verified'])
        self.assertNotIn('SECRET',json.dumps(value))
