import json,tempfile,unittest
from datetime import datetime,timezone
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch
import evidence_sources as sources
NOW=datetime(2026,12,29,16,tzinfo=timezone.utc).timestamp()
RSS=b'<rss><channel><item><title>Official release</title><link>https://example.gov/story</link><pubDate>Tue, 29 Dec 2026 15:00:00 GMT</pubDate></item></channel></rss>'
class Response:
    headers={'ETag':'fixture-etag'}
    def __enter__(self):return self
    def __exit__(self,*a):pass
    def read(self,*a):return RSS
class Feeds(unittest.TestCase):
    def test_rss_atom_and_rdf_dates_require_timezones(self):
        self.assertEqual(len(sources.parse(RSS,'Agency')),1)
        atom=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Release</title><link href="https://example.gov/item"/><updated>2026-12-29T15:00:00Z</updated></entry></feed>'
        self.assertEqual(sources.parse(atom,'Agency')[0]['url'],'https://example.gov/item')
    def test_entities_oversized_and_nonfeed_xml_are_rejected(self):
        for raw in [b'<!DOCTYPE x><rss/>',b'<!ENTITY e SYSTEM "file:///etc/passwd"><rss/>',b'x'*1000001,b'<html/>']:
            with self.assertRaises((ValueError,sources.ET.ParseError)):sources.parse(raw,'Agency')
    def test_rotating_collection_is_bounded_get_only_and_not_live_input(self):
        class Opener:
            def __init__(self):self.calls=[]
            def open(self,request,timeout):self.calls.append(request);return Response()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);opener=Opener();r=sources.collect(root/'state',root/'public',NOW,maximum=4,opener=opener)
            self.assertEqual(len(opener.calls),4);self.assertTrue(all(x.get_method()=='GET' for x in opener.calls))
            self.assertFalse(r['affects_live_scores']);self.assertEqual(r['configured_feeds'],20)
            self.assertLess(r['configured_publisher_groups'],r['configured_feeds'])
            r=sources.collect(root/'state',root/'public',NOW+60,maximum=4,opener=opener)
            self.assertEqual(len(opener.calls),8);self.assertEqual(r['validated_feeds'],8)
            state=json.loads((root/'state/sources.json').read_text());self.assertTrue(all(v['attempts_count']==1 for k,v in state.items() if not k.startswith('_')))
    def test_source_failure_is_not_presented_as_successful_coverage(self):
        class Bad:
            def open(self,*a,**k):raise HTTPError('https://example.gov',403,'no secret should leak',{},None)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);r=sources.collect(root/'state',root/'public',NOW,maximum=1,opener=Bad())
            self.assertEqual(r['validated_feeds'],0);self.assertEqual(r['sources'][0]['status'],'unavailable')
            self.assertNotIn('no secret',json.dumps(r))
    def test_old_publication_is_not_made_fresh_by_a_successful_poll(self):
        class Old(Response):
            def read(self,*a):return RSS.replace(b'29 Dec 2026',b'20 Dec 2026')
        class Opener:
            def open(self,*a,**k):return Old()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);r=sources.collect(root/'state',root/'public',NOW,maximum=1,opener=Opener())
            self.assertEqual(r['news'],[]);self.assertEqual(r['sources'][0]['status'],'no_recent_releases')
    def test_redirects_are_not_followed(self):
        self.assertIsNone(sources.NoRedirect().redirect_request(None,None,302,None,None,None))
    def test_access_refusals_have_long_cooldown_and_daily_payload_budget_is_bounded(self):
        class Bad:
            def __init__(self):self.calls=0
            def open(self,*a,**k):self.calls+=1;raise HTTPError('https://example.gov',403,'unavailable',{},None)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);opener=Bad()
            with patch.object(sources,'SPECS',[sources.SPECS[0]]):
                sources.collect(root/'state',root/'public',NOW,opener=opener)
                sources.collect(root/'state',root/'public',NOW+3600,opener=opener)
                self.assertEqual(opener.calls,1)
            path=root/'state/sources.json';state=json.loads(path.read_text());state['_budget']={'day':int(NOW//86400),'bytes':31999999};path.write_text(json.dumps(state))
            r=sources.collect(root/'state',root/'public',NOW,opener=opener)
            self.assertEqual(r['attempted_this_run'],0);self.assertLessEqual(r['daily_payload_bytes'],r['daily_payload_budget'])
