import hashlib
import json
import math
import os
import subprocess
import sys
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

VERSION = 'research-session-v1'
PRESETS = {'balanced': {'minutes': 30, 'jobs': 24, 'paths': 131072, 'threads': 2, 'memory_fraction': .25},
           'intensive': {'minutes': 120, 'jobs': 96, 'paths': 524288, 'threads': 4, 'memory_fraction': .50}}
STATES = ('idle', 'running', 'paused', 'stopped', 'completed', 'failed')
GPU_STOP_C = 80


def atomic_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False), encoding='utf-8')
    temporary.replace(path)


def dataset(path):
    if not path.is_file() or path.stat().st_size > 4_000_000:
        raise ValueError('Reviewed session dataset is missing or too large')
    record = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(record, dict) or set(record) != {'schema', 'reviewed', 'source', 'evidence', 'dates', 'daily_returns'}:
        raise ValueError('Unexpected dataset fields')
    if type(record['schema']) is not int or record['schema'] != 1 or record['reviewed'] is not True or record['evidence'] not in ('historical_proxy', 'reconciled_paper'):
        raise ValueError('Reviewed historical evidence required; synthetic inputs use GPU verification instead')
    dates, returns = record['dates'], record['daily_returns']
    if not isinstance(dates, list) or not isinstance(returns, list) or len(dates) != len(returns) or not 60 <= len(dates) <= 100000:
        raise ValueError('Supply aligned dated daily returns')
    parsed = [date.fromisoformat(value) for value in dates]
    if len(set(parsed)) != len(parsed) or parsed != sorted(parsed) or parsed[-1] > datetime.now(timezone.utc).date():
        raise ValueError('Dates must be unique, ordered, and not in the future')
    if any(type(value) not in (int, float) or not math.isfinite(value) or not -1 <= value <= 1 for value in returns):
        raise ValueError('Invalid fractional daily returns')
    if not isinstance(record['source'], str) or not 1 <= len(record['source']) <= 1000:
        raise ValueError('Dataset provenance required')
    return record


def plan(record, preset):
    if preset not in PRESETS:
        raise ValueError('Unsupported session preset')
    settings = PRESETS[preset]
    digest = hashlib.sha256(json.dumps(record, sort_keys=True, allow_nan=False).encode()).hexdigest()
    variants = [(horizon, block, haircut) for horizon in (21, 63, 126, 252, 504)
                for block in (1, 5, 20) for haircut in (0, .0001, .0005)]
    jobs = []
    for index in range(settings['jobs']):
        horizon, block, haircut = variants[(index * 7) % len(variants)]
        jobs.append({'schema': 1, 'kind': 'gpu_block_bootstrap_v1', 'source': record['source'],
                     'evidence': record['evidence'], 'daily_returns': [max(-1, value-haircut) for value in record['daily_returns']],
                     'paths': settings['paths'], 'horizon': horizon, 'block_days': block,
                     'seed': (int(digest[:8], 16) + index) % 2147483647})
    return digest, jobs


class Session:
    def __init__(self, directory, dataset_path, now=time.time, process=subprocess.Popen):
        self.directory, self.dataset_path = Path(directory), Path(dataset_path)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.now, self.process = now, process
        self.path = self.directory / 'session.json'
        self.child, self.log, self.job_started = None, None, None
        self.record = {'id': None, 'preset': None, 'state': 'idle', 'reason': 'Not started',
                       'completed': 0, 'total': 0, 'started_at': None, 'expires_at': None, 'jobs': []}
        if self.path.exists():
            self.record = json.loads(self.path.read_text())
            if self.record['state'] == 'running':
                self.record.update(state='paused', reason='Monitor restarted; explicit resume required')
                self.save()

    def save(self):
        atomic_json(self.path, self.record)

    def status(self):
        try:
            dataset(self.dataset_path)
            ready = True
        except (OSError, ValueError, TypeError, KeyError):
            ready = False
        return {'version': VERSION, 'dataset_ready': ready, 'id': self.record['id'],
                'preset': self.record['preset'], 'state': self.record['state'], 'reason': self.record['reason'],
                'completed': self.record['completed'], 'total': self.record['total'],
                'started_at': self.record['started_at'], 'expires_at': self.record['expires_at'],
                'gpu_stop_c': GPU_STOP_C, 'review_required': self.record['completed']}

    def halt(self, state, reason):
        if self.child is not None:
            if self.child.poll() is None:
                self.child.terminate()
                try:
                    self.child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.child.kill()
                    self.child.wait(timeout=5)
            self.child = None
        if self.log is not None:
            self.log.close()
            self.log = None
        self.record.update(state=state, reason=reason)
        self.save()

    def control(self, action, cuda, gpus, connected=True):
        if action == 'session_stop':
            self.halt('stopped', 'Stopped by operator; completed results retained')
            return
        if action == 'session_pause':
            if self.record['state'] != 'running':
                raise ValueError('No running session to pause')
            self.halt('paused', 'Paused by operator; current unfinished job may restart on resume')
            return
        if action not in ('session_balanced', 'session_intensive', 'session_resume'):
            raise ValueError('Unsupported session action')
        if not cuda or not connected or not self.safe_gpu(gpus):
            raise ValueError('Fresh cool NVIDIA sensor, CUDA and gateway connection required')
        if action == 'session_resume':
            if self.record['state'] != 'paused' or self.now() >= self.record['expires_at']:
                raise ValueError('Only an unexpired paused session can resume')
            source = dataset(self.dataset_path)
            digest, unused = plan(source, self.record['preset'])
            if digest != self.record['dataset_sha256']:
                raise ValueError('Reviewed dataset changed; start a new session')
            self.record.update(state='running', reason='Resumed by operator')
        else:
            if self.record['state'] in ('running', 'paused'):
                raise ValueError('Stop the current session before starting another')
            if sum(path.is_dir() for path in self.directory.iterdir()) >= 20:
                raise ValueError('Session archive limit reached; review and archive old sessions first')
            preset = action.removeprefix('session_')
            source = dataset(self.dataset_path)
            digest, jobs = plan(source, preset)
            identifier = uuid.uuid4().hex
            output = self.directory / identifier
            output.mkdir()
            for index, job in enumerate(jobs):
                atomic_json(output / ('input-' + str(index) + '.json'), job)
            self.record = {'id': identifier, 'preset': preset, 'state': 'running', 'reason': 'Requested by operator',
                           'completed': 0, 'total': len(jobs), 'started_at': self.now(),
                           'expires_at': self.now()+PRESETS[preset]['minutes']*60, 'dataset_sha256': digest,
                           'historical_from': source['dates'][0], 'historical_to': source['dates'][-1],
                           'jobs': list(range(len(jobs)))}
            atomic_json(output / 'manifest.json', {key: value for key, value in self.record.items() if key != 'jobs'})
        self.save()

    @staticmethod
    def safe_gpu(gpus):
        if not gpus or not isinstance(gpus[0], dict):
            return False
        value = gpus[0].get('temperature_c')
        return type(value) in (int, float) and math.isfinite(value) and 0 <= value < GPU_STOP_C

    def tick(self, cuda, gpus, connected):
        if self.record['state'] != 'running':
            return
        if self.now() >= self.record['expires_at']:
            self.halt('stopped', 'Session time budget reached')
            return
        if not connected or not cuda or not self.safe_gpu(gpus):
            self.halt('paused', 'Gateway, CUDA or safe temperature reading unavailable; explicit resume required')
            return
        if self.child is not None:
            code = self.child.poll()
            if code is None:
                if self.now()-self.job_started > 90:
                    self.halt('failed', 'Single-job wall-clock budget exceeded')
                return
            self.log.close()
            self.log, self.child = None, None
            if code != 0:
                self.halt('failed', 'GPU study failed; inspect local result log')
                return
            try:
                result = json.loads(self.output.read_text())
                if result.get('status') != 'review_required' or result.get('backend') != 'cuda:0' or result.get('cpu_parity_paths') != 16:
                    raise ValueError('GPU evidence unavailable')
                job = json.loads(self.input.read_text())
                expected = hashlib.sha256(json.dumps(job, sort_keys=True, allow_nan=False).encode()).hexdigest()
                if result.get('input_sha256') != expected or result.get('evidence') != job['evidence']:
                    raise ValueError('Input identity mismatch')
                if result.get('paths_completed') != job['paths']:
                    raise ValueError('Incomplete study')
                for key in ('ending_return_p05', 'ending_return_p50', 'maximum_drawdown_p95', 'losing_path_fraction'):
                    if type(result.get(key)) not in (int, float) or not math.isfinite(result[key]):
                        raise ValueError('Invalid study output')
                note = {'recorded_at': datetime.now(timezone.utc).isoformat(), 'status': 'review_required',
                        'dataset_sha256': self.record['dataset_sha256'], 'result_file': self.output.name,
                        'historical_range': [self.record['historical_from'], self.record['historical_to']],
                        'hypothesis': 'Assess sensitivity to return-block persistence, horizon and daily-return haircuts.',
                        'horizon_sessions': job['horizon'], 'block_days': job['block_days'],
                        'median_resampled_return': result['ending_return_p50'],
                        'downside_resampled_return': result['ending_return_p05'],
                        'drawdown_p95': result['maximum_drawdown_p95'],
                        'counterevidence': 'Losses and drawdowns remain possible; resampling does not discover unknown regimes.',
                        'next_experiment': 'Compare on untouched dated data with explicit execution costs and portfolio limits.',
                        'limitations': 'Daily haircuts are sensitivity assumptions, not verified fees. This is not strategy selection, a forecast, autonomous AI reasoning or a trading-rule update.'}
                atomic_json(self.output.with_suffix('.note.json'), note)
            except (OSError, ValueError, TypeError, KeyError):
                self.halt('failed', 'Result validation failed; outputs require review')
                return
            self.record['completed'] += 1
            self.record['jobs'].pop(0)
            self.save()
        if not self.record['jobs']:
            self.halt('completed', 'All bounded studies completed; review required')
            return
        index = self.record['jobs'][0]
        directory = self.directory / self.record['id']
        self.input = directory / ('input-' + str(index) + '.json')
        self.output = directory / ('result-' + str(index) + '-' + uuid.uuid4().hex + '.json')
        self.log = self.output.with_suffix('.log').open('wb')
        config = PRESETS[self.record['preset']]
        environment = dict(os.environ, OMP_NUM_THREADS=str(config['threads']), MKL_NUM_THREADS=str(config['threads']))
        try:
            self.child = self.process([sys.executable, str(Path(__file__).with_name('session_job.py')),
                                       '--input', str(self.input), '--output', str(self.output), '--preset', self.record['preset']],
                                      stdout=self.log, stderr=self.log, env=environment,
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
            self.job_started = self.now()
        except OSError:
            self.halt('failed', 'Research process could not start')

