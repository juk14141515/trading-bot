import copy
import importlib.util
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'stage'), str(ROOT / 'patches')]
from ponder_transition.learning_record import enrich_study, metrics, recent_week, record_study, run_learning_study
from patch_integration import patch_javascript, patch_worker


def study():
    return {
        'symbol': 'TEST', 'version': 'test', 'dataset_sha256': 'test-dataset',
        'selected_for_review': {'id': 'trend-5-20', 'family': 'trend', 'fast': 5, 'slow': 20},
        'execution_enabled': False, 'automatic_promotion': False,
        'assumptions': {'simulated_initial_cash': 10000, 'fee_bps_per_side': 1, 'slippage_bps_per_side': 10},
        'split': {'holdout_start': '2024-01-01T14:30:00+00:00', 'holdout_end': '2025-12-31T21:00:00+00:00'},
        'holdout': {'closed_trades': 2, 'trade_details_truncated': False,
                    'simulated_return_pct': 0.1, 'sampled_max_drawdown_pct': 1,
                    'trades': [
                        {'entry_at': '2025-01-01T14:30:00+00:00', 'exit_at': '2025-01-02T14:30:00+00:00', 'simulated_net_pnl': 20, 'entry_condition': 'uptrend_calm'},
                        {'entry_at': '2025-02-01T14:30:00+00:00', 'exit_at': '2025-02-02T14:30:00+00:00', 'simulated_net_pnl': -10, 'entry_condition': 'range_calm'},
                    ]},
    }


def dataset(price=300):
    bars = []
    first = datetime(2024, 1, 1, 14, 30, tzinfo=timezone.utc)
    for index in range(500):
        opening = first + timedelta(days=index)
        if opening.weekday() >= 5:
            continue
        close = price + index
        bars.append({'open_time': opening.isoformat(), 'close_time': (opening + timedelta(hours=6.5)).isoformat(),
                     'available_at': (opening + timedelta(hours=6.5)).isoformat(),
                     'open': close - 0.2, 'high': close + 1, 'low': close - 1, 'close': close})
    return {'schema': 1, 'symbol': 'TEST', 'provider': 'synthetic', 'feed': 'test', 'adjustment': 'raw',
            'availability_basis': 'historical_bar_close_assumption', 'bars': bars}


class LearningTests(unittest.TestCase):
    def test_win_loss_and_reconciliation(self):
        result = metrics(study())
        self.assertEqual((result['wins'], result['losses'], result['win_rate_pct'], result['net_pnl']), (1, 1, 50, 10))
        source = study()
        source['holdout']['simulated_return_pct'] = 5
        with self.assertRaises(ValueError):
            metrics(source)

    def test_truncated_nonfinite_and_future_rejected(self):
        for mutation in ('truncated', 'nonfinite', 'future'):
            source = study()
            if mutation == 'truncated':
                source['holdout']['trade_details_truncated'] = True
            elif mutation == 'nonfinite':
                source['holdout']['trades'][0]['simulated_net_pnl'] = float('nan')
            else:
                source['split']['holdout_end'] = '2099-01-01T00:00:00+00:00'
            with tempfile.TemporaryDirectory(dir=ROOT) as folder:
                with self.assertRaises(ValueError):
                    record_study(source, Path(folder) / 'test.sqlite3')

    def test_replay_is_not_new_learning(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            database = Path(folder) / 'test.sqlite3'
            first = record_study(study(), database)
            second = record_study(study(), database)
            self.assertEqual(first['new_observations'], 2)
            self.assertEqual(second['new_observations'], 0)
            self.assertEqual(second['total_unique_observations'], 2)
            self.assertEqual(second['status'], 'CACHED_REPLAY')
            self.assertTrue(all(item['sample_status'] == 'INSUFFICIENT_EVIDENCE' for item in second['conditions']))

    def test_changed_evidence_and_overlaps_rejected(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            database = Path(folder) / 'test.sqlite3'
            source = study()
            record_study(source, database)
            altered = copy.deepcopy(source)
            altered['holdout']['trades'][0]['simulated_net_pnl'] += 1
            altered['holdout']['simulated_return_pct'] += 0.01
            with self.assertRaises(ValueError):
                record_study(altered, database)
            altered['dataset_sha256'] = 'new-dataset-overlapping-same-trade'
            with self.assertRaises(ValueError):
                record_study(altered, database)

    def test_ledger_append_only_and_old_tables_preserved(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            database = Path(folder) / 'test.sqlite3'
            connection = sqlite3.connect(database)
            connection.execute('CREATE TABLE experiments (id TEXT)')
            connection.execute("INSERT INTO experiments VALUES ('old-study')")
            connection.commit()
            record_study(study(), database)
            for query in ('DELETE FROM learning_observations', 'UPDATE learning_imports SET evidence_hash="changed"'):
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(query)
                connection.rollback()
            self.assertEqual(connection.execute('SELECT id FROM experiments').fetchone()[0], 'old-study')
            connection.close()

    def test_recent_week_whole_share_affordability(self):
        result = recent_week(dataset(), study(), whole_shares=True)
        self.assertEqual(result['closed_trades'], 0)
        self.assertGreater(result['affordability_skips'], 0)
        self.assertEqual(result['net_pnl'], 0)

    def test_fractional_costs_and_no_same_bar_entry_signal(self):
        source = dataset()
        result = recent_week(source, study(), whole_shares=False)
        self.assertGreater(result['closed_trades'], 0)
        for trade in result['trades']:
            self.assertAlmostEqual(trade['net_pnl'], trade['gross_pnl'] - trade['fees'] - trade['slippage_cost'])
            self.assertGreater(trade['fees'], 0)
            self.assertGreater(trade['slippage_cost'], 0)
        unavailable = copy.deepcopy(source)
        for bar in unavailable['bars']:
            bar['available_at'] = '2025-12-31T21:00:00+00:00'
        empty = recent_week(unavailable, study(), whole_shares=False)
        self.assertEqual(empty['closed_trades'], 0)

    def test_forward_appends_only_new_bars_and_cache_does_not_relearn(self):
        source = dataset()
        initial = dict(source, bars=source['bars'][:-10])
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            database = Path(folder) / 'test.sqlite3'
            before = run_learning_study(initial, database)
            after = run_learning_study(source, database)
            self.assertEqual(after['status'], 'FORWARD_RESEARCH_SEGMENT')
            self.assertEqual(after['split']['holdout_bars'], 10)
            self.assertEqual(before['selected_for_review'], after['selected_for_review'])
            self.assertGreater(after['split']['holdout_start'], before['split']['holdout_end'])
            cached = run_learning_study(source, database)
            if cached.get('holdout'):
                self.assertEqual(cached['learning_record']['new_observations'], 0)
            connection = sqlite3.connect(database)
            self.assertEqual(connection.execute('SELECT count(*) FROM experiments').fetchone()[0], 2)
            connection.close()

    def test_historical_revisions_do_not_silently_rewrite_evidence(self):
        source = dataset()
        initial = dict(source, bars=source['bars'][:-10])
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            database = Path(folder) / 'test.sqlite3'
            run_learning_study(initial, database)
            source['bars'][0]['high'] += 1
            with self.assertRaisesRegex(ValueError, 'Changed historical data'):
                run_learning_study(source, database)

    def test_existing_worker_queue_updates_same_record_twice_without_duplicates(self):
        specification = importlib.util.spec_from_file_location('ponder_transition.learning_record', ROOT / 'stage/ponder_transition/learning_record.py')
        module = importlib.util.module_from_spec(specification)
        sys.modules[specification.name] = module
        specification.loader.exec_module(module)
        worker = types.ModuleType('ponder_transition.validation_worker')
        worker.__package__ = 'ponder_transition'
        worker_source = (ROOT / 'tests/fixtures/lab_worker_before_learning.py').read_text()
        exec(compile(patch_worker(worker_source), 'isolated_worker', 'exec'), worker.__dict__)
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            root = Path(folder)
            (root / 'data').mkdir()
            (root / 'lab.json').write_text(json.dumps({'schema': 1, 'enabled': True, 'automatic_promotion': False}))
            (root / 'datasets.json').write_text(json.dumps({'schema': 1, 'datasets': ['test.json']}))
            (root / 'data/test.json').write_text(json.dumps(dataset()))
            for attempt in range(2):
                worker.enqueue(root, 'test-owner', str(uuid.uuid4()))
                report = worker.work(root, root)
                self.assertEqual(report['status'], 'REVIEW_REQUIRED')
                self.assertIn('learning_sources', report)
                self.assertIn('recent_week', report['studies'][0])
                if attempt and report['studies'][0].get('holdout'):
                    self.assertEqual(report['studies'][0]['learning_record']['new_observations'], 0)
                self.assertEqual(json.loads((root / 'lab_latest.json').read_text())['status'], 'REVIEW_REQUIRED')
        with self.assertRaises(ValueError):
            patch_worker(patch_worker(worker_source))
        javascript = (ROOT / 'tests/fixtures/transition_before_learning.js').read_text()
        rendered = patch_javascript(javascript)
        self.assertIn('Cached replays are not new learning', rendered)
        self.assertNotIn('innerHTML', rendered)


if __name__ == '__main__':
    unittest.main()
