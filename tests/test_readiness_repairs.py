"""Offline regressions: no broker calls, notifications, commands or production writes."""
import contextlib
import io
import os
import pathlib
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'deployment/watchdog'))
import research_scheduler as scheduler
import notify_watchdog as alerts


class SchedulerInspection(unittest.TestCase):
    def test_inspect_and_dry_run_preserve_actual_status(self):
        with tempfile.TemporaryDirectory() as folder:
            status = pathlib.Path(folder) / 'status.json'
            status.write_text('previous actual run')
            with patch.object(scheduler, 'OUT_FILE', status), patch.object(scheduler, 'RESEARCH_OUT', pathlib.Path(folder)), \
                    patch.object(scheduler, 'freshness_snapshot', return_value={}), \
                    patch.object(scheduler.subprocess, 'run', side_effect=AssertionError('No job may run')):
                for arguments in [[], ['--mode', 'intraday', '--dry-run']]:
                    with contextlib.redirect_stdout(io.StringIO()):
                        scheduler.main(arguments)
                    self.assertEqual(status.read_text(), 'previous actual run')

    def test_explicit_write_and_actual_runs_still_persist(self):
        with patch.object(scheduler, 'write_output') as write, contextlib.redirect_stdout(io.StringIO()):
            scheduler.main(['--mode', 'inspect', '--write-status'])
            write.assert_called_once()
        with patch.object(scheduler, 'run_mode', return_value={'status': 'ok'}), \
                patch.object(scheduler, 'write_output') as write, contextlib.redirect_stdout(io.StringIO()):
            scheduler.main(['--mode', 'intraday'])
            write.assert_called_once_with({'status': 'ok'})


class PaperAlertScope(unittest.TestCase):
    def test_hold_is_actionable_without_claiming_live_is_disabled(self):
        sent = []
        def sender(topic, title, message):
            sent.append((title, message))
            return {'status': 'server_accepted'}
        report = {'observed_at': 10000, 'healthy': False, 'market': 'closed',
                  'checks': {'entry_hold': 'operator_review_required', 'feed': 'stale_market_closed'}}
        state = alerts.notify(report, {}, 10000, 'mock-topic', sender=sender)
        self.assertTrue(state['notified_unhealthy'])
        self.assertEqual(len(sent), 1)
        self.assertIn('paper', sent[0][0])
        self.assertIn('entry hold requires operator review', sent[0][1])
        self.assertIn('Live workspace', sent[0][1])
        self.assertNotIn('No live trading is enabled', sent[0][1])
        self.assertNotIn('strategy feed', sent[0][1])
        alerts.notify(report, state, 10010, 'mock-topic', sender=sender)
        self.assertEqual(len(sent), 1, 'Rate limiting must be unchanged')

    def test_unknown_check_content_is_not_exported(self):
        message = alerts.alert_message({'reason': 'checks_failed', 'checks': {'secret-value': 'untrusted-value'}}, 'needs attention')
        self.assertNotIn('secret-value', message)
        self.assertNotIn('untrusted-value', message)
        self.assertIn('additional monitor check', message)


class CronInstaller(unittest.TestCase):
    def test_reinstallation_preserves_backfill_and_unrelated_cron(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = pathlib.Path(folder)
            state = directory / 'crontab.txt'
            state.write_text('7 * * * * unrelated-command\n# PONDER_RESEARCH_SCHEDULER_START\nold-job\n# PONDER_RESEARCH_SCHEDULER_END\n# PONDER_MANAGED_RESEARCH_SCHEDULE_START\nother-old-job\n# PONDER_MANAGED_RESEARCH_SCHEDULE_END\n')
            stub = directory / 'crontab'
            stub.write_text('#!/bin/sh\nif [ "$1" = "-l" ]; then cat "$TEST_CRONTAB"; else cp "$1" "$TEST_CRONTAB"; fi\n')
            stub.chmod(0o700)
            (directory / 'date').write_text('#!/bin/sh\nprintf "+0000\\n"\n')
            (directory / 'date').chmod(0o700)
            environment = dict(os.environ, PATH=str(directory)+os.pathsep+os.environ['PATH'], TEST_CRONTAB=str(state))
            for _ in range(2):
                subprocess.run(['bash', str(ROOT / 'scripts/install_research_scheduler_cron.sh')], env=environment,
                               check=True, capture_output=True, text=True)
                value = state.read_text()
                self.assertEqual(value.count('# PONDER_MANAGED_RESEARCH_SCHEDULE_START'), 1)
                self.assertEqual(value.count('research_setup_backfill.py'), 1)
                self.assertIn('7 * * * * unrelated-command', value)
                self.assertIn('35 21 * * 1-5', value)
                self.assertNotIn('old-job', value)


if __name__ == '__main__':
    unittest.main()
