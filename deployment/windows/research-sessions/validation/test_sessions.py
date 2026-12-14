import copy
import hashlib
import importlib.util
import json
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'candidate' if (ROOT/'candidate').is_dir() else ROOT.parent
sys.path.insert(0, str(SOURCE / 'desktop'))
sys.path.insert(0, str(ROOT.parent / 'switch_validation/deps'))
from research_session import PRESETS, Session, dataset, plan
from gpu_research import validate

spec = importlib.util.spec_from_file_location('session_monitor_protocol', SOURCE / 'server/monitor_protocol.py')
protocol = importlib.util.module_from_spec(spec)
spec.loader.exec_module(protocol)


class Process:
    def __init__(self, arguments, **options):
        self.arguments, self.options, self.code, self.killed = arguments, options, None, False

    def poll(self):
        return self.code

    def terminate(self):
        self.code = -15

    def kill(self):
        self.code, self.killed = -9, True

    def wait(self, timeout):
        return self.code


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / 'session_dataset.json'
        self.record = {'schema': 1, 'reviewed': True, 'source': 'Isolated fixture; not market evidence',
                       'evidence': 'historical_proxy', 'dates': [(date(2020, 1, 1)+timedelta(days=index)).isoformat() for index in range(120)],
                       'daily_returns': [.01, -.008, .003, -.002]*30}
        self.source.write_text(json.dumps(self.record))
        self.clock, self.children = time.time(), []

        def start(arguments, **options):
            child = Process(arguments, **options)
            self.children.append(child)
            return child

        self.start = start
        self.session = Session(self.root / 'sessions', self.source, now=lambda: self.clock, process=start)
        self.addCleanup(lambda: self.session.halt('stopped', 'Test cleanup'))
        self.gpus = [{'temperature_c': 50}]

    def begin(self):
        self.session.control('session_balanced', True, self.gpus)
        self.session.tick(True, self.gpus, True)

    def finish(self, invalid=False):
        job = json.loads(self.session.input.read_text())
        result = {'status':'review_required', 'backend':'cuda:0', 'cpu_parity_paths':16,
                  'input_sha256':hashlib.sha256(json.dumps(job, sort_keys=True, allow_nan=False).encode()).hexdigest(),
                  'evidence':job['evidence'], 'paths_completed':job['paths'], 'ending_return_p05':-.2,
                  'ending_return_p50':.1, 'maximum_drawdown_p95':.4, 'losing_path_fraction':.3}
        if invalid:
            result['paths_completed'] = 0
        self.session.output.write_text(json.dumps(result))
        self.children[-1].code = 0
        self.session.tick(True, self.gpus, True)

    def test_both_plans_are_bounded_reproducible_and_span_long_horizons(self):
        for preset, settings in PRESETS.items():
            digest, jobs = plan(dataset(self.source), preset)
            self.assertEqual(len(jobs), settings['jobs'])
            self.assertEqual(jobs, plan(dataset(self.source), preset)[1])
            self.assertEqual({job['horizon'] for job in jobs}, {21, 63, 126, 252, 504})
            self.assertEqual(len({job['seed'] for job in jobs}), len(jobs))
            for job in jobs:
                validate(job)
            self.assertEqual(len(digest), 64)

    def test_dataset_requires_review_dates_provenance_and_non_synthetic_input(self):
        for field, value in [('reviewed', False), ('evidence', 'synthetic'), ('dates', self.record['dates'][::-1]), ('daily_returns', [float('nan')]*120)]:
            changed = dict(self.record, **{field: value})
            self.source.write_text(json.dumps(changed))
            with self.assertRaises((ValueError, TypeError)):
                dataset(self.source)

    def test_missing_dataset_and_missing_or_hot_sensors_block_start(self):
        self.source.unlink()
        self.assertFalse(self.session.status()['dataset_ready'])
        with self.assertRaises(ValueError):
            self.session.control('session_balanced', True, self.gpus)
        self.source.write_text(json.dumps(self.record))
        for gpus in ([], [{'temperature_c': None}], [{'temperature_c': 80}], [{'temperature_c': float('nan')}]):
            with self.assertRaises(ValueError):
                self.session.control('session_balanced', True, gpus)
        self.assertFalse(self.children)

    def test_one_job_at_a_time_with_fixed_threads_and_no_broker_commands(self):
        self.begin()
        self.session.tick(True, self.gpus, True)
        self.assertEqual(len(self.children), 1)
        child = self.children[0]
        self.assertEqual(child.options['env']['OMP_NUM_THREADS'], '2')
        self.assertIn('session_job.py', child.arguments[1])
        self.assertNotIn('bot.py', json.dumps(child.arguments))
        with self.assertRaises(ValueError):
            self.session.control('session_intensive', True, self.gpus)

    def test_manual_pause_resume_retains_expiry_and_does_not_accept_partial_work(self):
        self.begin()
        expires = self.session.record['expires_at']
        self.session.control('session_pause', True, self.gpus)
        self.assertEqual(self.children[0].code, -15)
        self.assertEqual(self.session.record['completed'], 0)
        self.session.control('session_resume', True, self.gpus)
        self.assertEqual(self.session.record['expires_at'], expires)
        self.session.tick(True, self.gpus, True)
        self.assertEqual(len(self.children), 2)

    def test_hot_sensor_and_lost_gateway_pause_child_until_explicit_resume(self):
        self.begin()
        self.session.tick(True, [{'temperature_c':81}], True)
        self.assertEqual(self.session.record['state'], 'paused')
        self.session.tick(True, self.gpus, True)
        self.assertEqual(len(self.children), 1)
        self.session.control('session_resume', True, self.gpus)
        self.session.tick(True, self.gpus, True)
        self.session.tick(True, self.gpus, False)
        self.assertEqual(self.session.record['state'], 'paused')

    def test_job_timeout_and_session_expiry_stop_work(self):
        self.begin()
        self.clock += 91
        self.session.tick(True, self.gpus, True)
        self.assertEqual(self.session.record['state'], 'failed')
        self.session.control('session_balanced', True, self.gpus)
        self.clock += 1801
        self.session.tick(True, self.gpus, True)
        self.assertEqual(self.session.record['state'], 'stopped')

    def test_restart_recovers_paused_and_does_not_autorun(self):
        self.begin()
        restored = Session(self.session.directory, self.source, now=lambda:self.clock, process=self.start)
        self.assertEqual(restored.record['state'], 'paused')
        restored.tick(True, self.gpus, True)
        self.assertEqual(len(self.children), 1)

    def test_expired_or_changed_dataset_cannot_resume(self):
        self.begin()
        self.session.control('session_pause', True, self.gpus)
        self.source.write_text(json.dumps(dict(self.record, source='Different dataset')))
        with self.assertRaises(ValueError):
            self.session.control('session_resume', True, self.gpus)
        self.clock += 7201
        with self.assertRaises(ValueError):
            self.session.control('session_resume', True, self.gpus)

    def test_completed_result_generates_dated_cautious_note_and_checkpoint(self):
        self.begin()
        self.finish()
        self.assertEqual(self.session.record['completed'], 1)
        notes = list((self.session.directory / self.session.record['id']).glob('*.note.json'))
        self.assertEqual(len(notes), 1)
        note = json.loads(notes[0].read_text())
        self.assertEqual(note['status'], 'review_required')
        self.assertIn('not strategy selection', note['limitations'])
        self.assertIn('recorded_at', note)

    def test_incomplete_result_is_failed_not_counted(self):
        self.begin()
        self.finish(invalid=True)
        self.assertEqual(self.session.record['state'], 'failed')
        self.assertEqual(self.session.record['completed'], 0)

    def test_stop_retains_existing_results_and_cannot_resume(self):
        self.begin()
        self.finish()
        self.session.control('session_stop', False, [], False)
        self.assertEqual(self.session.record['state'], 'stopped')
        self.assertEqual(self.session.record['completed'], 1)
        with self.assertRaises(ValueError):
            self.session.control('session_resume', True, self.gpus)


def sample(schema=2):
    result = {'schema': schema, 'sampled_at': datetime.now(timezone.utc).isoformat(),
              'hardware': {'cpu_percent':10,'ram_used_mb':4000,'ram_total_mb':32000,'cpu_temp_c':None},
              'gpus':[{'name':'RTX fixture','temperature_c':50,'utilization_pct':10,'memory_used_mb':100,'memory_total_mb':8000,'power_w':60,'power_limit_w':220,'fan_pct':None}],
              'processes':[], 'errors':[], 'gpu_job':{'cuda_available':True,'enabled':False,'state':'idle','completed':0,'last_result':None}}
    if schema == 2:
        result['session'] = {'version':'research-session-v1','dataset_ready':True,'id':None,'preset':None,'state':'idle','reason':'Not started','completed':0,'total':0,'started_at':None,'expires_at':None,'gpu_stop_c':80,'review_required':0}
    return result


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name)/'monitor.sqlite'

    def test_old_and_new_workers_are_compatible_but_old_worker_cannot_start_session(self):
        protocol.sync(self.database, {'sample':sample(1),'ack':None})
        with self.assertRaises(ValueError):
            protocol.enqueue(self.database, 'session_balanced')
        protocol.sync(self.database, {'sample':sample(),'ack':None})
        identifier = protocol.enqueue(self.database, 'session_balanced')
        self.assertEqual(protocol.sync(self.database, {'sample':sample(),'ack':None})['command']['id'], identifier)

    def test_stop_supersedes_pending_and_acknowledgements_persist(self):
        protocol.sync(self.database, {'sample':sample(),'ack':None})
        initial = protocol.enqueue(self.database, 'session_intensive')
        stop = protocol.enqueue(self.database, 'session_stop')
        self.assertNotEqual(initial, stop)
        protocol.sync(self.database, {'sample':sample(),'ack':{'id':stop,'status':'accepted'}})
        self.assertEqual(protocol.view(self.database)['command']['ack'], 'accepted')

    def test_unsafe_sensor_missing_dataset_and_offline_cannot_queue(self):
        with self.assertRaises(ValueError):
            protocol.enqueue(self.database, 'session_balanced')
        for field, value in [('dataset_ready',False), ('state','running')]:
            record=sample()
            record['session'][field]=value
            if value == 'running':
                record['session'].update(id='a'*32,preset='balanced',total=24,started_at=time.time(),expires_at=time.time()+1800)
            protocol.sync(self.database, {'sample':record,'ack':None})
            with self.assertRaises(ValueError):
                protocol.enqueue(self.database,'session_balanced')
        record=sample()
        record['gpus'][0]['temperature_c']=80
        protocol.sync(self.database, {'sample':record,'ack':None})
        with self.assertRaises(ValueError):
            protocol.enqueue(self.database,'session_balanced')

    def test_untrusted_session_fields_and_counts_rejected(self):
        for field, value in [('total',97), ('reason','x'*161), ('id','not-a-session-id'), ('completed',True)]:
            record=sample()
            record['session'][field]=value
            with self.assertRaises(ValueError):
                protocol.validate(record)
        record=sample()
        record['session']['command_line']='private'
        with self.assertRaises(ValueError):
            protocol.validate(record)


if __name__ == '__main__':
    unittest.main()
