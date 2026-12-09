import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'patches'))
import unittest

from patch_research_cron import patch_cron


SOURCE = '''# Preserve comments and unrelated jobs
*/10 13-19 * * 1-5 /usr/bin/flock -n /tmp/research.lock /venv/python /app/research_scheduler.py --mode intraday >> /tmp/research.log 2>&1
35 20 * * 1-5 /venv/python /app/research_scheduler.py --mode after-close
0 10 * * * /venv/python /app/research_scheduler.py --mode overnight
0 0 * * * /app/unrelated.sh
'''


class ScheduleTests(unittest.TestCase):
    def test_only_two_schedules_change(self):
        result = patch_cron(SOURCE)
        self.assertEqual(result, SOURCE.replace('*/10 13-19', '*/10 13-21').replace('35 20 * * 1-5', '35 21 * * 1-5'))
        self.assertEqual(patch_cron(result), result)

    def test_winter_and_summer_sessions_covered(self):
        hours = range(13, 22)
        for opening, closing in [(13 * 60 + 30, 20 * 60), (14 * 60 + 30, 21 * 60)]:
            ticks = [hour * 60 + minute for hour in hours for minute in range(0, 60, 10)]
            for minute in range(opening, closing + 1):
                self.assertLessEqual(minute - max(tick for tick in ticks if tick <= minute), 9)
            self.assertGreater(21 * 60 + 35, closing)

    def test_reject_timezone_override(self):
        for prefix in ('CRON_TZ=America/New_York\n', 'TZ=Etc/UTC\n'):
            with self.assertRaises(ValueError):
                patch_cron(prefix + SOURCE)

    def test_reject_missing_duplicate_changed_registration(self):
        for source in (SOURCE.replace('--mode intraday', '--mode inspect'), SOURCE + SOURCE, SOURCE.replace('13-19', '14-19')):
            with self.assertRaises(ValueError):
                patch_cron(source)

    def test_preserve_command_bytes_and_line_endings(self):
        source = SOURCE.replace('\n', '\r\n')
        result = patch_cron(source)
        self.assertEqual(result.count('\r\n'), source.count('\r\n'))
        self.assertIn('/usr/bin/flock -n /tmp/research.lock /venv/python /app/research_scheduler.py --mode intraday >> /tmp/research.log 2>&1\r\n', result)


if __name__ == '__main__':
    unittest.main()
