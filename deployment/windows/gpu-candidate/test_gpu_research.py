import copy
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'candidate'))
import gpu_research as gpu
import remote_protocol as protocol


def fixture():
    return {'schema': 1, 'kind': 'gpu_block_bootstrap_v1', 'source': 'Synthetic mechanics fixture',
            'evidence': 'synthetic', 'daily_returns': [.01, -.015, .004, -.003, .006] * 20,
            'paths': 32, 'horizon': 20, 'block_days': 5, 'seed': 20261019}


class GpuResearchTests(unittest.TestCase):
    def test_reproducible_independent_of_batch_size(self):
        job = fixture()
        first = [row for batch in gpu.index_batches(job, 7) for row in batch]
        second = [row for batch in gpu.index_batches(job, 11) for row in batch]
        self.assertEqual(first, second)
        self.assertEqual(len(first), job['paths'])

    def test_blocks_preserve_contiguous_order(self):
        job = fixture()
        for batch in gpu.index_batches(job):
            for row in batch:
                for start in range(0, job['horizon'], job['block_days']):
                    block = row[start:start + job['block_days']]
                    self.assertEqual(block, list(range(block[0], block[0] + len(block))))

    def test_drawdown_includes_initial_capital_and_ruin(self):
        job = fixture()
        job['daily_returns'] = [-1] * 100
        self.assertEqual(gpu.reference(job, [[0, 1, 2]]), [(-1, 1)])
        job['daily_returns'] = [-.1] * 100
        result = gpu.reference(job, [[0, 1]])[0]
        self.assertAlmostEqual(result[0], -.19)
        self.assertAlmostEqual(result[1], .19)

    def test_rejects_unbounded_and_nonfinite_jobs(self):
        for field, value in [('paths', 1048577), ('horizon', 505), ('block_days', 61),
                             ('evidence', 'guaranteed_profit'), ('seed', True), ('daily_returns', [float('nan')] * 60)]:
            job = fixture()
            job[field] = value
            with self.assertRaises(ValueError):
                gpu.validate(job)

    def test_actual_cuda_parity_when_available(self):
        try:
            import torch
        except ImportError:
            self.skipTest('PyTorch unavailable on this laptop; desktop CUDA verification required')
        if not torch.cuda.is_available():
            self.skipTest('CUDA hardware unavailable; desktop verification required')
        output = gpu.run(fixture())
        self.assertEqual(output['backend'], 'cuda:0')
        self.assertEqual(output['cpu_parity_paths'], 16)
        self.assertEqual(output['paths_completed'], 32)
        self.assertGreater(output['peak_allocated_bytes'], 0)


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.path = str(Path(self.directory.name) / 'control.sqlite')

    def tearDown(self):
        self.directory.cleanup()

    def message(self, capability=None):
        return {'telemetry': {'state': 'stopped', 'mode': 'manual', 'hardware':
                             {'gpu_research': capability} if capability is not None else {},
                             'queue': {}, 'engine': 'fixture', 'jobs': []}, 'ack': None}

    def test_legacy_worker_cannot_receive_gpu_command(self):
        protocol.sync(self.path, self.message())
        with self.assertRaises(ValueError):
            protocol.enqueue(self.path, 'gpu_enable')
        self.assertIsNotNone(protocol.enqueue(self.path, 'start'))

    def test_enable_requires_cuda_and_disable_does_not(self):
        protocol.sync(self.path, self.message({'protocol': 1, 'controls_supported': True, 'cuda_available': False}))
        with self.assertRaises(ValueError):
            protocol.enqueue(self.path, 'gpu_enable')
        self.assertIsNotNone(protocol.enqueue(self.path, 'gpu_disable'))

    def test_ack_and_stale_controls(self):
        message = self.message({'protocol': 1, 'controls_supported': True, 'cuda_available': True})
        protocol.sync(self.path, message)
        identifier = protocol.enqueue(self.path, 'gpu_enable')
        command = protocol.sync(self.path, message)['command']
        self.assertEqual(command['id'], identifier)
        self.assertTrue(protocol.valid_command(command))
        with self.assertRaises(ValueError):
            protocol.enqueue(self.path, 'gpu_disable')
        message['ack'] = {'id': identifier, 'status': 'accepted'}
        self.assertIsNone(protocol.sync(self.path, message)['command'])
        connection = protocol.connect(self.path)
        with connection:
            connection.execute('UPDATE node SET seen=?', (time.time() - 46,))
        connection.close()
        with self.assertRaises(ValueError):
            protocol.enqueue(self.path, 'gpu_disable')

    def test_expired_or_shell_commands_are_invalid(self):
        for action, issued in [('gpu_enable', time.time() - 121), ('powershell', time.time()), ('gpu_enable', time.time() + 10)]:
            self.assertFalse(protocol.valid_command({'id': 'a' * 32, 'action': action, 'issued': issued}))


class DashboardTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'switch_validation/deps'))
        from flask import Flask
        from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
        from remote_views import register
        self.directory = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.database = str(Path(self.directory.name) / 'site.sqlite')
        self.app = Flask(__name__)
        self.app.secret_key = 'synthetic-test-secret'
        self.app.jinja_loader = ChoiceLoader([DictLoader({'base.html': '{% block content %}{% endblock %}'}),
            FileSystemLoader(str(Path(__file__).resolve().parent / 'candidate'))])
        register(self.app, self.database)
        self.client = self.app.test_client()

    def tearDown(self):
        self.directory.cleanup()

    def login(self):
        with self.client.session_transaction() as session:
            session['authenticated'] = True
            session['research_csrf'] = 'fixture-csrf'

    def test_existing_authentication_and_csrf_still_apply(self):
        self.assertEqual(self.client.get('/research/pc').status_code, 302)
        self.assertEqual(self.client.get('/api/research/pc').status_code, 401)
        self.login()
        response = self.client.post('/research/pc', data={'csrf': 'wrong', 'action': 'gpu_enable'},
                                    headers={'Origin': 'https://dashboard.ponderinvestai.com'})
        self.assertEqual(response.status_code, 403)

    def test_unupgraded_worker_has_no_gpu_buttons(self):
        self.login()
        response = self.client.get('/research/pc')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'value="gpu_enable"', response.data)

    def test_supported_gpu_enable_is_queued_and_escaped(self):
        message = {'telemetry': {'state': 'stopped', 'mode': 'manual', 'hardware':
                   {'gpu': ['<script>alert(1)</script>'], 'gpu_research':
                    {'protocol': 1, 'controls_supported': True, 'cuda_available': True}},
                   'queue': {}, 'engine': 'fixture', 'jobs': []}, 'ack': None}
        protocol.sync(self.database, message)
        self.login()
        page = self.client.get('/research/pc')
        self.assertIn(b'value="gpu_enable"', page.data)
        self.assertNotIn(b'<script>alert', page.data)
        response = self.client.post('/research/pc', data={'csrf': 'fixture-csrf', 'action': 'gpu_enable'},
                                    headers={'Origin': 'https://dashboard.ponderinvestai.com'})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(protocol.view(self.database)['command']['action'], 'gpu_enable')


if __name__ == '__main__':
    unittest.main()
