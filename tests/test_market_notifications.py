import copy,hashlib,json,sqlite3,tempfile,unittest
from datetime import datetime
from pathlib import Path
from dotenv import dotenv_values
from io import StringIO

from paper_alert_environment import filtered
from research_notifications.market import ZONE,tick,run
from research_team_observer import fill_observations
from research_team.inputs import load

NOW=datetime(2026,12,28,17,tzinfo=ZONE).timestamp()


def source(now=NOW,records=None):
    return {'watch':{'updated_at':now,'coverage':{'seen':100,'eligible_listed_us_symbols':13000}},
            'news':{'updated_at':now,'status':'no_current_headlines','sources':[{'status':'no_current_headlines'}]},
            'valuation':{'updated_at':now},'scanner':{'updated_at':now},
            'calendar':{'generated_at':now,'sessions':[]},
            'fills':{'observed_at':now,'status':'available','source':'live_engine_fill_ledger','records':records or []}}


def fill(qty='1',stamp=NOW+60):
    return {'id':'a'*64,'symbol':'ABC','side':'buy','qty':qty,'price':10,'filled_at':stamp,
            'kind':'entry','plan':{'score':78,'entry_score':75,'stop':9.4,'take':11.2}}


class MarketNotices(unittest.TestCase):
    def test_first_snapshot_baselines_history_without_trade_notices(self):
        state=tick(source(records=[fill(stamp=NOW-100)]),{},NOW)
        self.assertEqual([e['kind'] for e in state['outbox']],['activation'])
        tick(source(NOW+60,[fill(stamp=NOW-100)]),state,NOW+60)
        self.assertEqual(len(state['outbox']),1)

    def test_new_confirmed_fill_and_cumulative_delta_do_not_repeat(self):
        state=tick(source(),{},NOW);state['outbox']=[]
        tick(source(NOW+60,[fill()]),state,NOW+60)
        self.assertEqual(len(state['outbox']),1)
        self.assertIn('Confirmed LIVE BUY',state['outbox'][0]['message'])
        tick(source(NOW+120,[fill()]),state,NOW+120);self.assertEqual(len(state['outbox']),1)
        tick(source(NOW+180,[fill('2',NOW+180)]),state,NOW+180)
        self.assertEqual(len(state['outbox']),2)
        self.assertIn('Additional recorded shares 1',state['outbox'][-1]['message'])

    def test_correction_is_not_a_new_trade_and_invalid_records_never_notify(self):
        state=tick(source(),{},NOW);state['outbox']=[]
        tick(source(NOW+60,[fill('2')]),state,NOW+60)
        state['outbox']=[]
        bad=[fill('1'),dict(fill(),id='invalid'),dict(fill(),symbol='../secret'),dict(fill(),qty='NaN'),dict(fill(),filled_at=NOW+99999)]
        tick(source(NOW+120,bad),state,NOW+120)
        self.assertEqual(state['outbox'],[])

    def test_missing_fill_source_does_not_baseline_a_fake_empty_account(self):
        data=source();data['fills']={};state=tick(data,{},NOW)
        self.assertFalse(state.get('fill_baselined',False))
        tick(source(NOW+60,[fill(stamp=NOW+30)]),state,NOW+60)
        self.assertFalse(any(e['kind']=='fill' for e in state['outbox']))

    def test_persistent_failure_recovers_once_and_progress_is_not_a_notice(self):
        state=tick(source(),{},NOW);state['outbox']=[]
        data=source(NOW+60);data['watch']['updated_at']=NOW-10000
        tick(data,state,NOW+60);self.assertEqual(state['outbox'],[])
        tick(data,state,NOW+241);self.assertEqual([e['kind'] for e in state['outbox']],['failure'])
        tick(data,state,NOW+300);self.assertEqual(len(state['outbox']),1)
        tick(source(NOW+360),state,NOW+360)
        self.assertTrue(state['outbox'][0]['obsolete'])
        self.assertEqual(state['outbox'][-1]['kind'],'recovery')
        count=len(state['outbox']);healthy=source(NOW+420);healthy['watch']['coverage']['seen']=500
        tick(healthy,state,NOW+420);self.assertEqual(len(state['outbox']),count)

    def test_empty_official_news_is_not_a_feed_failure(self):
        state=tick(source(),{},NOW);state['outbox']=[]
        tick(source(NOW+300),state,NOW+300)
        self.assertFalse(any(e.get('condition')=='news' for e in state['outbox']))

    def test_quiet_hours_and_partial_delivery_retry_are_durable(self):
        calls=[]
        def sender(channel):
            def send(*args):
                calls.append(channel)
                return {'status':'server_accepted' if channel=='ntfy' or calls.count(channel)>1 else 'unconfirmed','http_status':200}
            return send
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);inputs=root/'inputs';inputs.mkdir()
            def publish(now):
                for key,value in source(now).items():
                    name={'watch':'watch.json','news':'news.json','valuation':'valuation.json','scanner':'scanner.json','calendar':'calendar.json','fills':'fills.json'}[key]
                    (inputs/name).write_text(json.dumps(value))
            night=datetime(2026,12,28,22,tzinfo=ZONE).timestamp();publish(night)
            opts=dict(inputs=inputs,state_dir=root/'state',publish_dir=root/'public',environ={},senders={c:sender(c) for c in ('ntfy','discord')})
            run(**opts,now=night);self.assertEqual(calls,[])
            morning=night+10*3600;publish(morning);run(**opts,now=morning)
            self.assertEqual(calls,['ntfy','discord'])
            run(**opts,now=morning+60);self.assertEqual(calls,['ntfy','discord'])
            latest=run(**opts,now=morning+600)
            self.assertEqual(calls,['ntfy','discord','discord'])
            self.assertEqual(latest['device_receipt'],'unconfirmed')


class PaperMute(unittest.TestCase):
    def test_only_notification_destinations_are_removed(self):
        text='API_KEY="test-paper-key"\nBASE_URL=https://paper-api.alpaca.markets\nNTFY_TOPIC=private\nexport DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/test"\nOTHER=unchanged\n'
        result=filtered(text)
        before=dotenv_values(stream=StringIO(text));after=dotenv_values(stream=StringIO(result))
        self.assertEqual(after,{k:v for k,v in before.items() if k not in ('NTFY_TOPIC','DISCORD_WEBHOOK_URL')})
        self.assertNotIn('private',result)

    def test_multiline_notification_value_is_not_partially_exposed(self):
        with self.assertRaises(ValueError):filtered('NTFY_TOPIC="first\nsecond"\n')


class WorkerTelemetry(unittest.TestCase):
    def test_read_only_fill_export_strips_identifiers_and_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'live_fills.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE fills(order_id TEXT,symbol TEXT,side TEXT,kind TEXT,qty REAL,price REAL,filled_ts REAL,cid TEXT)')
                db.execute('CREATE TABLE plans(cid TEXT,score REAL,entry_score REAL,stop REAL,take REAL)')
                db.execute('INSERT INTO fills VALUES(?,?,?,?,?,?,?,?)',('private-order','ABC','buy','entry',.5,10,NOW-1,'private-cid'))
                db.execute('INSERT INTO plans VALUES(?,?,?,?,?)',('private-cid',78,75,9.4,11.2))
            before=hashlib.sha256(path.read_bytes()).hexdigest();result=fill_observations(root,NOW)
            self.assertEqual(result['status'],'available');self.assertEqual(result['recorded_fills'],1)
            self.assertNotIn('private-order',json.dumps(result));self.assertNotIn('private-cid',json.dumps(result))
            self.assertEqual(result['records'][0]['qty'],'0.5')
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),before)

    def test_new_broad_feed_is_bounded_and_timestamp_changes_do_not_revise_it(self):
        from datetime import timezone
        now=datetime.fromtimestamp(NOW,timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            value={'version':1,'updated_at':NOW,'asof':'2026-12-28','coverage':{'seen':100,'eligible_listed_us_symbols':13000},
                   'tops':{'short':[{'symbol':'ABC','price':10,'scores':{'short':80},'asof':'2026-12-28'}]*50}}
            (root/'broad_market.json').write_text(json.dumps(value));a=load(root,now)
            self.assertEqual(len(a['broad_market']['tops']['short']),10)
            value['updated_at']=NOW-1;(root/'broad_market.json').write_text(json.dumps(value));b=load(root,now)
            self.assertEqual(a['revision'],b['revision'])


if __name__=='__main__':unittest.main()
