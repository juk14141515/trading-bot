import copy
from datetime import datetime, timezone
import unittest

from ponder_team_brief import brief, message_brief

NOW = 1797376000


def source():
    checked = datetime.fromtimestamp(NOW-30, timezone.utc).isoformat()
    return {'last_tick': NOW, 'roles': [
        {'id': 'bot_observer', 'name': 'Bot observer', 'status': 'needs_review', 'checked_at': checked,
         'metrics': {'engine_state': 'RUNNING', 'health_level': 'GREEN', 'health_age_seconds': 30, 'protected': True}},
        {'id': 'financial_planning', 'name': 'Financial planning', 'status': 'blocked'},
        {'id': 'portfolio_risk', 'name': 'Portfolio risk', 'status': 'blocked'},
        {'id': 'security_analyst', 'name': 'Security analyst', 'status': 'needs_review'},
        {'id': 'catalyst_analyst', 'name': 'News analyst', 'status': 'blocked'},
        {'id': 'execution_quality', 'name': 'Execution quality', 'status': 'needs_review', 'metrics': {'matched_closed_trades': 0}}
    ]}


class TeamBrief(unittest.TestCase):
    def test_research_blockers_do_not_assert_engine_failure(self):
        value = brief(source(), NOW)
        self.assertTrue(value['engine_known'])
        self.assertFalse(value['engine_critical'])
        self.assertIn('RUNNING / GREEN', value['engine_summary'])
        self.assertEqual(value['counts']['blocked'], 3)
        self.assertEqual(sum(a['category']=='account' for a in value['actions']), 1)

    def test_restored_observer_does_not_trigger_stale_credential_repair_guidance(self):
        report=source();role=next(r for r in report['roles'] if r['id']=='financial_planning')
        role.update(status='needs_review',metrics={'source':'existing_account_observer','account_cash':'379.12'})
        card=next(r for r in brief(report,NOW)['roles'] if r['id']=='financial_planning')
        self.assertIn('Verified account data',card['why'])
        self.assertNotIn('Restore',card['next_step'])
        self.assertNotIn('credentials',card['next_step'])

    def test_engine_red_overrides_routine_research_actions(self):
        report = source()
        report['roles'][0]['metrics']['health_level'] = 'RED'
        value = brief(report, NOW)
        self.assertTrue(value['engine_critical'])
        self.assertEqual(value['actions'][0]['id'], 'engine_health')

    def test_stale_observations_cannot_look_green(self):
        value = brief(source(), NOW+721)
        self.assertFalse(value['engine_known'])
        self.assertNotIn('GREEN', value['engine_summary'])
        self.assertFalse(value['fresh'])

    def test_stale_health_inside_fresh_team_report_is_unknown(self):
        report = source();report['roles'][0]['metrics']['health_age_seconds']=500
        self.assertFalse(brief(report,NOW)['engine_known'])

    def test_message_includes_security_and_root_causes(self):
        message = '\n'.join(message_brief(source(), NOW))
        self.assertIn('Security checks need verification', message)
        self.assertIn('account-observer', message)
        self.assertIn('Fresh news unavailable', message)
        self.assertNotIn('needs_review', message)
        self.assertNotIn('zero fills', message)

    def test_no_closed_trades_is_not_no_live_trades(self):
        role = next(r for r in brief(source(), NOW)['roles'] if r['id']=='execution_quality')
        self.assertIn('does not establish that no orders or fills occurred', role['why'])


if __name__ == '__main__':unittest.main()
