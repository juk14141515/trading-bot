import copy
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest

from research_notifications.worker import ZONE, run, tick
from ponder_attention import signature


NOW = datetime(2026, 12, 15, 15, tzinfo=ZONE).timestamp()


def report(now=NOW):
    return {'last_tick': now, 'roles': [{'id': 'bot_observer', 'name': 'Bot observer',
            'status': 'needs_review', 'headline': 'Review the observations', 'checked_at': now}], 'experiments': []}


class TeamMessages(unittest.TestCase):
    def test_unseen_operational_reminder_stops_after_acknowledgement(self):
        morning=NOW-6*3600
        state=tick(report(morning),{},morning);state.pop('pending')
        later=morning+7200
        tick(report(later),state,later)
        self.assertEqual(state.pop('pending')['kind'],'reminder')
        state['_attention_receipt']={'signature':signature(report(later+7200),later+7200),'acknowledged':True}
        tick(report(later+7200),state,later+7200)
        self.assertNotIn('pending',state)

    def test_timestamp_and_metric_updates_do_not_repeat_alerts(self):
        state = tick(report(), {}, NOW)
        state.pop('pending')
        value = report(NOW + 60)
        value['roles'][0]['metrics'] = {'heartbeat_age': 31}
        tick(value, state, NOW + 60)
        self.assertNotIn('pending', state)
        self.assertEqual(state['changes'], [])

    def test_quiet_hours_hold_changes_until_morning(self):
        night = datetime(2026, 12, 15, 22, tzinfo=ZONE).timestamp()
        state = tick(report(), {}, NOW)
        state.pop('pending')
        value = report(night)
        value['roles'][0]['status'] = 'failed'
        tick(value, state, night)
        self.assertNotIn('pending', state)
        self.assertIn('bot_observer', state['changes'])
        morning = night + 10 * 3600
        value['last_tick'] = morning
        tick(value, state, morning)
        self.assertEqual(state['pending']['kind'], 'changes')

    def test_weekday_recap_once(self):
        state = tick(report(), {}, NOW)
        state.pop('pending')
        afternoon = NOW + 75 * 60
        tick(report(afternoon), state, afternoon)
        self.assertEqual(state.pop('pending')['kind'], 'recap')
        tick(report(afternoon + 60), state, afternoon + 60)
        self.assertNotIn('pending', state)

    def test_market_details_join_existing_recap_only_once(self):
        state=tick(report(),{},NOW);state.pop('pending')
        afternoon=NOW+75*60
        value=report(afternoon);value['market_recap']=['Market coverage: 100/13000','Company metrics: 10']
        tick(value,state,afternoon)
        message=state.pop('pending')['message']
        self.assertEqual(message.count('Market coverage:'),1)
        self.assertIn('Company metrics:',message)
        tick(value,state,afternoon+60)
        self.assertNotIn('pending',state)

    def test_partial_channel_failure_only_retries_failed_channel(self):
        calls = []
        def sender(channel):
            def send(*args):
                calls.append(channel)
                return {'status': 'server_accepted' if channel == 'ntfy' or calls.count(channel) == 2 else 'unconfirmed'}
            return send
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'report.json'
            path.write_text(json.dumps(report()))
            options = dict(report_path=path, state_dir=root/'state', publish_dir=root/'public',
                           senders={k: sender(k) for k in ('ntfy', 'discord')}, environ={})
            run(**options, now=NOW)
            run(**options, now=NOW + 60)
            self.assertEqual(calls, ['ntfy', 'discord'])
            result = run(**options, now=NOW + 600)
            self.assertEqual(calls, ['ntfy', 'discord', 'discord'])
            self.assertFalse(result['pending'])
            self.assertEqual(result['device_receipt'], 'unconfirmed')

    def test_retries_bounded_and_later_changes_preserved(self):
        calls = []
        def fail(*args):
            calls.append(1)
            return {'status': 'unconfirmed'}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); path = root/'report.json'
            path.write_text(json.dumps(report()))
            options = dict(report_path=path, state_dir=root/'state', publish_dir=root/'public',
                           senders={'ntfy': fail, 'discord': fail}, environ={})
            run(**options, now=NOW)
            changed = report(NOW + 600); changed['roles'][0]['status'] = 'failed'
            path.write_text(json.dumps(changed))
            run(**options, now=NOW + 600)
            result = run(**options, now=NOW + 1200)
            self.assertEqual(len(calls), 6)
            self.assertFalse(result['pending'])
            state = json.loads((root/'state/state.json').read_text())
            self.assertIn('bot_observer', state['changes'])

    def test_missing_report_is_visible_and_recovers(self):
        state = tick({}, {}, NOW)
        self.assertIn('stale', state.pop('pending')['message'])
        tick(report(NOW + 3600), state, NOW + 3600)
        self.assertIn('fresh', state['pending']['message'])

    def test_dot_displays_sanitized_receipts_and_rejects_stale_monitor(self):
        from unittest.mock import patch
        from new_ponder_site import ponder_dot_monitor as dot
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'notice.json'
            path.write_text(json.dumps({'at': NOW, 'summary': '<script>Research update</script>',
                'channels': {'ntfy': {'status': 'server_accepted'}, 'discord': {'status': 'unconfirmed'}},
                'market_notifications':{'at':NOW,'summary':'<script>Market update</script>',
                    'channels':{'ntfy':{'status':'server_accepted'}}}}))
            with patch.object(dot, 'TEAM_NOTIFICATIONS', path):
                rows = dot.team_rows(NOW)
                self.assertIn('ntfy: server accepted', rows[1][1])
                self.assertIn('discord: unconfirmed', rows[1][1])
                self.assertEqual(rows[2][0],'Live fills and market alerts')
                self.assertIn('ntfy server accepted',rows[3][1])
                self.assertIn('stale', dot.team_rows(NOW+301)[0][1])
                from flask import Flask, render_template_string
                with Flask(__name__).app_context():
                    page = render_template_string(dot.PAGE, rows=rows)
                self.assertNotIn('<script>', page)
                self.assertIn('&lt;script&gt;', page)


if __name__ == '__main__':
    unittest.main()
