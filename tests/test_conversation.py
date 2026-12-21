import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from flask import Flask
from new_ponder_site.conversation_views import register,ORIGIN
from ponder_conversation.store import Store
from ponder_conversation.model import generate
from ponder_conversation.phone import document


class Conversation(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.store=Store(self.root/'conversation.sqlite3')
        app=Flask(__name__);app.secret_key='test-only';app.testing=True
        self.controls=[]
        def control(action,value):
            self.controls.append((action,value));return {'phone_conversation_enabled':False,'phone_test':{},'requested':True}
        register(app,self.root,self.root/'phone',control=control);self.client=app.test_client()
        with self.client.session_transaction() as session:
            session['authenticated']=True;session['ponder_talk_csrf']='test-csrf'
        self.headers={'Origin':ORIGIN,'X-Ponder-CSRF':'test-csrf'}

    def tearDown(self):self.temp.cleanup()

    def test_no_model_is_honestly_unavailable(self):
        response=self.client.post('/api/ponder/talk',json={'question':'hello'},headers=self.headers)
        self.assertEqual(response.status_code,503)
        self.assertIn('No conversational model',response.json['error'])

    def test_owner_auth_and_csrf_required(self):
        self.assertEqual(self.client.post('/api/ponder/talk/revoke',json={}).status_code,403)
        self.assertEqual(self.client.post('/api/ponder/talk/revoke',json={},headers={**self.headers,'Origin':'https://evil.example'}).status_code,403)
        with self.client.session_transaction() as session:session.clear()
        self.assertEqual(self.client.get('/api/ponder/talk').status_code,401)
        self.assertEqual(self.client.post('/api/ponder/talk/worker/claim',json={}).status_code,401)

    def test_secret_pasted_into_conversation_is_not_queued(self):
        with self.assertRaises(ValueError):self.store.enqueue(self.store.owner_chat(),'My key is gsk_this_is_a_private_test_key',{})
        self.assertEqual(self.store.history(self.store.owner_chat()),[])

    def test_local_conversation_round_trip_and_follow_up(self):
        token=self.store.pair();auth={'Authorization':'Bearer '+token}
        self.client.post('/api/ponder/talk/worker/claim',json={},headers=auth)
        with patch('new_ponder_site.conversation_views.context',return_value={'fresh':True,'engine_summary':'RUNNING / GREEN'}):
            response=self.client.post('/api/ponder/talk',json={'question':'What needs attention?'},headers=self.headers)
        self.assertEqual(response.status_code,202)
        job=self.client.post('/api/ponder/talk/worker/claim',json={},headers=auth).json['job']
        self.assertEqual(job['payload']['question'],'What needs attention?')
        result=self.client.post('/api/ponder/talk/worker/result',json={**job,'answer':'Start by checking account visibility.'},headers=auth)
        self.assertEqual(result.status_code,200)
        value=self.client.get('/api/ponder/talk/result/'+response.json['job']).json
        self.assertEqual(value['state'],'done');self.assertIn('account visibility',value['history'][-1]['text'])
        self.store.enqueue(self.store.owner_chat(),'Why?',{'fresh':True})
        follow=self.store.claim(self.store.digest(token))
        self.assertEqual(follow['payload']['history'][-1]['role'],'assistant')

    def test_wrong_lease_and_revoked_device_cannot_write_answer(self):
        token=self.store.pair();device=self.store.device(token)
        self.store.enqueue(self.store.owner_chat(),'hello',{})
        job=self.store.claim(device)
        self.assertFalse(self.store.complete(job['id'],'wrong',device,'fake','local_pc_model'))
        self.store.revoke()
        self.assertFalse(self.store.complete(job['id'],job['lease'],device,'fake','local_pc_model'))

    def test_cloud_prefers_live_pc_and_works_without_pc(self):
        now=time.time();token=self.store.pair();self.store.device(token)
        self.store.enqueue(self.store.owner_chat(),'hello',{},now=now)
        self.assertIsNone(self.store.claim('cloud',now=now+1,cloud=True))
        self.assertIsNotNone(self.store.claim('cloud',now=now+6,cloud=True))

    def test_local_failure_releases_to_cloud_without_reclaim_loop(self):
        now=time.time();token=self.store.pair();device=self.store.device(token)
        self.store.enqueue(self.store.owner_chat(),'hello',{},now=now)
        job=self.store.claim(device,now=now)
        self.assertTrue(self.store.release_failed_local(job['id'],job['lease'],device))
        self.assertIsNone(self.store.claim(device,now=now+6))
        self.assertIsNotNone(self.store.claim('cloud',now=now+6,cloud=True))

    def test_phone_token_sid_and_expiry_are_enforced(self):
        token=self.store.prepare_phone('manual_test');self.store.bind_phone(token,'CA'+'a'*32)
        path='/voice/phone/'+token
        self.assertEqual(self.client.post(path,data={'CallSid':'wrong','SpeechResult':'hello'}).status_code,403)
        answer=self.client.post(path,data={'CallSid':'CA'+'a'*32,'SpeechResult':'what should I check first'})
        self.assertEqual(answer.status_code,200)
        xml=ElementTree.fromstring(answer.text)
        self.assertIsNotNone(xml.find('Gather'));self.assertIn('cannot place trades',answer.text)
        with self.store.connect() as db:db.execute('UPDATE phone SET expires=0')
        self.assertEqual(self.client.post(path,data={'CallSid':'CA'+'a'*32,'SpeechResult':'hello'}).status_code,403)

    def test_phone_xml_escapes_model_output(self):
        xml=document('<script>Unsafe</script>','https://example.org/callback')
        self.assertNotIn('<script>',xml);ElementTree.fromstring(xml)
        self.assertIn('&lt;script&gt;',xml)

    def test_phone_tests_require_explicit_usage_confirmation(self):
        self.assertEqual(self.client.post('/api/ponder/talk/phone/test',json={},headers=self.headers).status_code,400)
        self.assertEqual(self.controls,[])
        self.assertEqual(self.client.post('/api/ponder/talk/phone/test',json={'confirm':True,'accept_usage':True},headers=self.headers).status_code,202)
        self.assertEqual(self.controls[-1][0],'phone-test')

    def test_cloud_config_key_is_verified_private_and_not_reflected(self):
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,*args):return json.dumps({'data':[{'id':'openai/gpt-oss-20b'}]}).encode()
        class Opener:
            def open(self,*args,**kwargs):return Response()
        secret='gsk_private_test_value_123456'
        with patch('new_ponder_site.conversation_views.build_opener',return_value=Opener()):
            response=self.client.post('/api/ponder/talk/cloud',json={'key':secret,'consent':True},headers=self.headers)
        self.assertEqual(response.status_code,200);self.assertNotIn(secret,response.text)
        self.assertEqual((self.root/'cloud.json').stat().st_mode & 0o777,0o640)
        self.assertNotIn(secret,self.client.get('/api/ponder/talk').text)
        self.client.post('/api/ponder/talk/cloud',json={'disable':True},headers=self.headers)
        self.assertFalse((self.root/'cloud.json').exists())

    def test_owner_conversation_survives_browser_session_change(self):
        first=self.store.owner_chat();self.assertEqual(first,self.store.owner_chat())
        self.assertEqual(self.store.phone(self.store.prepare_phone('manual_test'),'unused'),None)


class Models(unittest.TestCase):
    def test_local_remote_model_is_refused_before_context_sent(self):
        calls=[]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,*args):return b'{"remote_model":"cloud"}'
        class Opener:
            def open(self,request,**kwargs):calls.append(request);return Response()
        with self.assertRaises(ValueError):generate({'question':'private','context':{}},'local-model',opener=Opener())
        self.assertEqual(len(calls),1);self.assertNotIn('private',calls[0].data.decode())

    def test_cloud_request_has_no_tools_and_uses_fixed_host(self):
        calls=[]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,*args):return b'{"choices":[{"message":{"content":"Let us check one thing first."}}]}'
        class Opener:
            def open(self,request,**kwargs):calls.append(request);return Response()
        answer=generate({'question':'hello','context':{'fresh':True}},'openai/gpt-oss-20b','groq','private',Opener())
        self.assertIn('one thing',answer)
        payload=json.loads(calls[0].data);self.assertNotIn('tools',payload)
        self.assertEqual(calls[0].full_url,'https://api.groq.com/openai/v1/chat/completions')
