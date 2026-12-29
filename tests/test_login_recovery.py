"""Expired mobile login submissions stay rejected but offer a safe fresh form."""
import re,tempfile,unittest
from pathlib import Path
from flask import Flask,session
from new_ponder_site.security_guard import install

ORIGIN='https://dashboard.ponderinvestai.com'

class LoginRecovery(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        app=Flask(__name__,template_folder=str(Path(__file__).resolve().parents[1]/'new_ponder_site/templates'))
        app.secret_key='test-only-signing-key'
        app.add_url_rule('/login','login',lambda:'',methods=['GET','POST'])
        install(app,'owner','fixture-password',self.temp.name)
        self.client=app.test_client();self.base=ORIGIN
    def request(self,method,**kw):
        return getattr(self.client,method)('/login',base_url=self.base,**kw)
    def token(self,response):
        return re.search(r'name="login_csrf" value="([^"]+)"',response.text).group(1)
    def test_missing_session_rejects_credentials_and_recovers_with_fresh_challenge(self):
        response=self.request('post',data={'username':'owner','password':'fixture-password'},headers={'Origin':ORIGIN})
        self.assertEqual(response.status_code,400);self.assertIn('Please sign in again',response.text)
        self.assertNotIn('fixture-password',response.text)
        with self.client.session_transaction(base_url=self.base) as value:self.assertFalse(value.get('authenticated'))
        response=self.request('post',data={'login_csrf':self.token(response),'username':'owner','password':'fixture-password'},headers={'Origin':ORIGIN})
        self.assertEqual(response.status_code,302)
    def test_stale_token_is_rotated_and_old_submission_remains_rejected(self):
        initial=self.request('get');old=self.token(initial)
        response=self.request('post',data={'login_csrf':'stale','username':'owner','password':'fixture-password'})
        self.assertEqual(response.status_code,400);fresh=self.token(response);self.assertNotEqual(old,fresh)
        response=self.request('post',data={'login_csrf':old,'username':'owner','password':'fixture-password'})
        self.assertEqual(response.status_code,400)
    def test_fresh_token_does_not_allow_foreign_origin_or_wrong_password(self):
        token=self.token(self.request('get'))
        response=self.request('post',data={'login_csrf':token,'username':'owner','password':'fixture-password'},headers={'Origin':'https://example.invalid'})
        self.assertEqual(response.status_code,403)
        response=self.request('post',data={'login_csrf':token,'username':'owner','password':'wrong'},headers={'Origin':ORIGIN})
        self.assertEqual(response.status_code,200);self.assertIn('Invalid username or password',response.text)
        with self.client.session_transaction(base_url=self.base) as value:self.assertFalse(value.get('authenticated'))
