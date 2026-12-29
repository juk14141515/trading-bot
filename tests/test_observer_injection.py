import importlib.util,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('observer_accounts_fixture',ROOT/'new_ponder_site/command_center/ponder_transition/accounts.py')
a=importlib.util.module_from_spec(spec);spec.loader.exec_module(a)

class ObserverInjection(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.path=self.root/'alpaca-observer.json'
        self.values={'key_id':'fixture-observer-key','secret_key':'fixture-observer-secret'}
        self.path.write_text(json.dumps(self.values));self.env={'CREDENTIALS_DIRECTORY':str(self.root)}
    def test_injection_has_precedence_and_never_changes_environment(self):
        env=dict(self.env,PONDER_LIVE_DATA_KEY_ID='stale',PONDER_LIVE_DATA_SECRET_KEY='stale')
        original=dict(env);client=a.ReadOnlyAlpaca('live_observe',env)
        self.assertEqual(client.headers['APCA-API-KEY-ID'],self.values['key_id'])
        self.assertEqual(client.credential_source,'systemd_credential');self.assertEqual(env,original)
    def test_missing_injection_fails_closed_instead_of_using_stale_environment(self):
        self.path.unlink()
        with self.assertRaises(a.CollectionUnavailable):a.ReadOnlyAlpaca('live_observe',dict(self.env,PONDER_LIVE_DATA_KEY_ID='stale',PONDER_LIVE_DATA_SECRET_KEY='stale'))
    def test_symlink_credential_is_rejected(self):
        real=self.root/'real.json';self.path.rename(real);self.path.symlink_to(real)
        with self.assertRaises(a.CollectionUnavailable):a.ReadOnlyAlpaca('live_observe',self.env)
    def test_malformed_oversized_and_unexpected_fields_are_rejected_without_secret_errors(self):
        for value in ['{',json.dumps(dict(self.values,extra='private')),json.dumps(dict(self.values,secret_key='x\ny')),json.dumps(dict(self.values,secret_key='x'*300)), 'x'*2049]:
            self.path.write_text(value)
            with self.assertRaises(a.CollectionUnavailable) as error:a.ReadOnlyAlpaca('live_observe',self.env)
            self.assertEqual(str(error.exception),'INJECTED_CREDENTIAL_UNAVAILABLE')
    def test_paper_profile_does_not_consume_live_credential(self):
        client=a.ReadOnlyAlpaca('paper',dict(self.env,PONDER_PAPER_DATA_KEY_ID='paper-key',PONDER_PAPER_DATA_SECRET_KEY='paper-secret'))
        self.assertEqual(client.headers['APCA-API-KEY-ID'],'paper-key');self.assertEqual(client.credential_source,'dedicated_environment')
    def test_explicit_manual_environment_is_not_replaced_by_global_injection(self):
        with patch.dict(a.os.environ,self.env):
            c=a.ReadOnlyAlpaca('live_observe',{'PONDER_LIVE_DATA_KEY_ID':'manual-key','PONDER_LIVE_DATA_SECRET_KEY':'manual-secret'})
        self.assertEqual(c.headers['APCA-API-KEY-ID'],'manual-key')
    def test_transport_has_no_mutation_resource_or_redirect_following(self):
        client=a.ReadOnlyAlpaca('live_observe',self.env)
        for resource in ['submit_order','cancel_all_orders','/v2/orders','https://example.invalid']:
            with self.assertRaises(a.CollectionUnavailable):client.get(resource)
        self.assertIsNone(a.NoRedirect().redirect_request(None,None,302,None,None,None))
    def test_published_snapshot_contains_no_key_or_secret(self):
        env=self.env
        class Fixture(a.ReadOnlyAlpaca):
            def __init__(self,mode):super().__init__(mode,env)
            def get(self,resource,period='1M'):
                if resource=='account':return {'id':'fixture-account','equity':'500','cash':'400','buying_power':'400','trading_blocked':False,'account_blocked':False}
                if resource=='history':return {'timestamp':[],'equity':[]}
                return []
        profile={'schema':1,'mode':'live_observe','enabled':True,'expected_account_ref':a.account_reference('fixture-account'),'funding_intent_usd':'500'}
        result=a.AccountMonitor(profile,Fixture).snapshot()
        self.assertTrue(result['connected']);self.assertTrue(result['identity_verified'])
        self.assertEqual(result['credential_source'],'systemd_credential')
        for secret in self.values.values():self.assertNotIn(secret,json.dumps(result))

class DedicatedObserverSwitch(unittest.TestCase):
    def test_private_dedicated_repair_can_remove_temporary_override(self):
        from ponder_conversation.owner_control import deactivate_observer_injection
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'injection.conf';path.write_text('[Service]')
            with patch('ponder_conversation.owner_control.subprocess.run') as run:
                self.assertTrue(deactivate_observer_injection(path))
                self.assertFalse(path.exists());run.assert_called_once()
                self.assertFalse(deactivate_observer_injection(path))
                self.assertEqual(run.call_count,1)
    def test_override_symlink_is_not_followed(self):
        from ponder_conversation.owner_control import deactivate_observer_injection
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'real';target.write_text('unchanged')
            link=Path(directory)/'injection.conf';link.symlink_to(target)
            with self.assertRaises(ValueError):deactivate_observer_injection(link)
            self.assertEqual(target.read_text(),'unchanged')
