import json
import math
import sqlite3
import time
import uuid
import re
from contextlib import closing
from datetime import datetime, timezone

ACTIONS = ('gpu_test', 'gpu_run_queue', 'gpu_stop', 'session_balanced', 'session_intensive', 'session_pause', 'session_resume', 'session_stop')


def connect(path):
    database = sqlite3.connect(path, timeout=5)
    database.execute('CREATE TABLE IF NOT EXISTS samples (id INTEGER PRIMARY KEY, received REAL, payload TEXT)')
    database.execute('CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, action TEXT, issued REAL, ack TEXT)')
    return database


def numeric(value, maximum):
    return value is None or (type(value) in (int, float) and math.isfinite(value) and 0 <= value <= maximum)


def validate_diagnostics(value):
    fields = {'sampled_at', 'trend', 'elapsed_minutes', 'private_mib', 'resident_mib', 'handles', 'history', 'security', 'c_free_gib', 'd_free_gib'}
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError('Invalid diagnostic fields')
    if value['trend'] not in ('warming_up', 'growth_warning', 'no_sustained_growth_observed'):
        raise ValueError('Invalid diagnostic trend')
    for field in ('sampled_at', 'elapsed_minutes', 'private_mib', 'resident_mib', 'handles'):
        if value[field] is None or not numeric(value[field], 100000000000):
            raise ValueError('Invalid diagnostic reading')
    if any(not numeric(value[field], 10000000) for field in ('c_free_gib', 'd_free_gib')):
        raise ValueError('Invalid storage reading')
    history = value['history']
    if not isinstance(history, list) or not 1 <= len(history) <= 60:
        raise ValueError('Invalid diagnostic history')
    previous = -1
    for point in history:
        if not isinstance(point, list) or len(point) != 4 or any(number is None or not numeric(number, 100000000000) for number in point):
            raise ValueError('Invalid history point')
        if point[0] < previous or point[0] > value['sampled_at']:
            raise ValueError('Unordered diagnostic history')
        previous = point[0]
    security = value['security']
    if security is not None:
        if not isinstance(security, dict) or set(security) != {'checked_at', 'antivirus', 'realtime', 'tamper', 'firewall', 'last_scan_event', 'last_scan_at'}:
            raise ValueError('Invalid security fields')
        if any(type(security[field]) is not bool for field in ('antivirus', 'realtime', 'tamper', 'firewall')):
            raise ValueError('Invalid security flags')
        if security['checked_at'] is None or not numeric(security['checked_at'], 100000000000) or not numeric(security['last_scan_at'], 100000000000):
            raise ValueError('Invalid security timestamps')
        if security['last_scan_event'] not in (None, 1000, 1001, 1002) or isinstance(security['last_scan_event'], bool):
            raise ValueError('Invalid scan event')


def validate_legacy(sample):
    if not isinstance(sample, dict) or set(sample) != {'schema', 'sampled_at', 'hardware', 'gpus', 'processes', 'gpu_job', 'errors'} or sample['schema'] != 1:
        raise ValueError('Invalid monitor sample')
    stamp = datetime.fromisoformat(sample['sampled_at'].replace('Z', '+00:00'))
    if stamp.tzinfo is None or not -30 <= (datetime.now(timezone.utc) - stamp).total_seconds() <= 90:
        raise ValueError('Monitor sample is stale or future-dated')
    hardware = sample['hardware']
    if not isinstance(hardware, dict) or set(hardware) != {'cpu_percent', 'ram_used_mb', 'ram_total_mb', 'cpu_temp_c'}:
        raise ValueError('Invalid hardware fields')
    if any(not numeric(value, 100 if key == 'cpu_percent' else 150 if key == 'cpu_temp_c' else 10000000) for key, value in hardware.items()):
        raise ValueError('Invalid hardware reading')
    gpu_fields = {'name', 'temperature_c', 'utilization_pct', 'memory_used_mb', 'memory_total_mb', 'power_w', 'power_limit_w', 'fan_pct'}
    if not isinstance(sample['gpus'], list) or len(sample['gpus']) > 8:
        raise ValueError('Too many GPUs')
    for gpu in sample['gpus']:
        if not isinstance(gpu, dict) or set(gpu) != gpu_fields or not isinstance(gpu['name'], str) or len(gpu['name']) > 160:
            raise ValueError('Invalid GPU fields')
        for key in gpu_fields - {'name'}:
            limit = 100 if key in ('utilization_pct', 'fan_pct') else 150 if key == 'temperature_c' else 10000 if key in ('power_w', 'power_limit_w') else 1000000
            if not numeric(gpu[key], limit):
                raise ValueError('Invalid GPU reading')
    if not isinstance(sample['processes'], list) or len(sample['processes']) > 24:
        raise ValueError('Too many processes')
    for process in sample['processes']:
        if not isinstance(process, dict) or set(process) != {'pid', 'name', 'cpu_seconds', 'ram_mb', 'gpu_memory_mb'}:
            raise ValueError('Invalid process fields')
        if not isinstance(process['name'], str) or len(process['name']) > 100 or any(character in process['name'] for character in ('/', '\\', '\n', '\r')):
            raise ValueError('Only process names are accepted')
        if type(process['pid']) is not int or process['pid'] <= 0 or any(not numeric(process[key], 10000000000) for key in ('cpu_seconds', 'ram_mb', 'gpu_memory_mb')):
            raise ValueError('Invalid process readings')
    job = sample['gpu_job']
    if not isinstance(job, dict) or set(job) != {'cuda_available', 'enabled', 'state', 'completed', 'last_result'}:
        raise ValueError('Invalid GPU job status')
    if type(job['cuda_available']) is not bool or type(job['enabled']) is not bool or type(job['completed']) is not int or job['completed'] < 0:
        raise ValueError('Invalid GPU capability')
    if job['state'] not in ('idle', 'running', 'stopped', 'failed', 'completed', 'cuda_unavailable'):
        raise ValueError('Invalid GPU state')
    result = job['last_result']
    if result is not None:
        if not isinstance(result, dict) or set(result) != {'backend', 'paths_completed', 'elapsed_seconds', 'peak_allocated_bytes', 'cpu_parity_paths', 'evidence'}:
            raise ValueError('Invalid result summary')
        if result['backend'] != 'cuda:0' or result['evidence'] not in ('synthetic', 'historical_proxy', 'reconciled_paper'):
            raise ValueError('Invalid result backend')
        if any(not numeric(result[key], 1000000000000) for key in ('paths_completed', 'elapsed_seconds', 'peak_allocated_bytes', 'cpu_parity_paths')):
            raise ValueError('Invalid result numbers')
    if not isinstance(sample['errors'], list) or len(sample['errors']) > 8 or any(not isinstance(error, str) or len(error) > 160 for error in sample['errors']):
        raise ValueError('Invalid sensor notices')
    if len(json.dumps(sample, allow_nan=False).encode()) > 32768:
        raise ValueError('Monitor payload too large')


def validate(sample):
    if not isinstance(sample, dict) or type(sample.get('schema')) is not int:
        raise ValueError('Invalid monitor schema')
    if sample['schema'] == 1:
        validate_legacy(sample)
        return
    if sample['schema'] != 2 or 'session' not in sample:
        raise ValueError('Unsupported monitor schema')
    legacy = dict(sample)
    session = legacy.pop('session')
    if 'diagnostics' in legacy:
        validate_diagnostics(legacy.pop('diagnostics'))
    legacy['schema'] = 1
    validate_legacy(legacy)
    fields = {'version', 'dataset_ready', 'id', 'preset', 'state', 'reason', 'completed', 'total', 'started_at', 'expires_at', 'gpu_stop_c', 'review_required'}
    if not isinstance(session, dict) or set(session) != fields or session['version'] != 'research-session-v1':
        raise ValueError('Invalid research session fields')
    if session['id'] is not None and (not isinstance(session['id'], str) or not re.fullmatch('[a-f0-9]{32}', session['id'])):
        raise ValueError('Invalid session identity')
    if type(session['dataset_ready']) is not bool or session['preset'] not in (None, 'balanced', 'intensive'):
        raise ValueError('Invalid session capability')
    if session['state'] not in ('idle', 'running', 'paused', 'stopped', 'completed', 'failed') or not isinstance(session['reason'], str) or len(session['reason']) > 160:
        raise ValueError('Invalid session state')
    for field in ('completed', 'total', 'review_required'):
        if type(session[field]) is not int or not 0 <= session[field] <= 96:
            raise ValueError('Invalid session counts')
    if session['completed'] > session['total'] or type(session['gpu_stop_c']) is not int or session['gpu_stop_c'] != 75:
        raise ValueError('Invalid session guard')
    for field in ('started_at', 'expires_at'):
        if not numeric(session[field], 100000000000):
            raise ValueError('Invalid session timestamp')
    if session['started_at'] is not None and (session['expires_at'] is None or not 0 < session['expires_at']-session['started_at'] <= 7200):
        raise ValueError('Invalid session duration')
    if session['state'] in ('running', 'paused') and (session['id'] is None or session['preset'] is None or session['started_at'] is None or session['total'] == 0):
        raise ValueError('Active session identity and budget required')
    if len(json.dumps(sample, allow_nan=False).encode()) > 32768:
        raise ValueError('Monitor payload too large')


def view(path):
    try:
        with closing(connect(path)) as database:
            row = database.execute('SELECT received,payload FROM samples ORDER BY id DESC LIMIT 1').fetchone()
            command = database.execute('SELECT id,action,issued,ack FROM commands ORDER BY issued DESC LIMIT 1').fetchone()
        return {'online': bool(row and 0 <= time.time() - row[0] < 45), 'seen': row[0] if row else None,
                'sample': json.loads(row[1]) if row else None,
                'command': dict(zip(('id', 'action', 'issued', 'ack'), command)) if command else None}
    except sqlite3.Error:
        return {'online': False, 'seen': None, 'sample': None, 'command': None}


def enqueue(path, action):
    if action not in ACTIONS:
        raise ValueError('Unsupported GPU action')
    with closing(connect(path)) as database, database:
        database.execute('BEGIN IMMEDIATE')
        row = database.execute('SELECT received,payload FROM samples ORDER BY id DESC LIMIT 1').fetchone()
        if not row or not 0 <= time.time() - row[0] < 45:
            raise ValueError('Desktop monitor is offline; no GPU request queued')
        sample = json.loads(row[1])
        if action.startswith('session_'):
            session = sample.get('session', {})
            if sample.get('schema') != 2 or session.get('version') != 'research-session-v1':
                raise ValueError('Desktop session-agent upgrade required')
            if action in ('session_balanced', 'session_intensive', 'session_resume'):
                gpus = sample.get('gpus', [])
                temperature = gpus[0].get('temperature_c') if gpus else None
                if not session.get('dataset_ready') or temperature is None or not 0 <= temperature <= 65:
                    raise ValueError('Reviewed dataset and safe temperature reading required')
                if action != 'session_resume' and (session.get('state') in ('running', 'paused') or sample['gpu_job']['enabled']):
                    raise ValueError('Stop current session or legacy GPU queue first')
                if action == 'session_resume' and (session.get('state') != 'paused' or session.get('expires_at', 0) <= time.time()):
                    raise ValueError('Only an unexpired paused session can resume')
        if action not in ('gpu_stop', 'session_pause', 'session_stop') and sample['gpu_job']['cuda_available'] is not True:
            raise ValueError('Desktop CUDA is unavailable')
        pending = database.execute('SELECT id,issued FROM commands WHERE ack IS NULL ORDER BY issued DESC LIMIT 1').fetchone()
        if pending and time.time() - pending[1] < 120:
            if action not in ('gpu_stop', 'session_stop'):
                raise ValueError('Wait for the pending GPU acknowledgement')
            database.execute("UPDATE commands SET ack='superseded' WHERE ack IS NULL")
        identifier = uuid.uuid4().hex
        database.execute('INSERT INTO commands VALUES (?,?,?,NULL)', (identifier, action, time.time()))
    return identifier


def sync(path, message):
    if not isinstance(message, dict) or set(message) != {'sample', 'ack'}:
        raise ValueError('Invalid monitor envelope')
    validate(message['sample'])
    ack = message['ack']
    if ack is not None and (not isinstance(ack, dict) or set(ack) != {'id', 'status'} or not isinstance(ack['id'], str) or len(ack['id']) != 32 or ack['status'] not in ('accepted', 'rejected', 'interrupted')):
        raise ValueError('Invalid acknowledgement')
    now = time.time()
    with closing(connect(path)) as database, database:
        database.execute('INSERT INTO samples(received,payload) VALUES (?,?)', (now, json.dumps(message['sample'], allow_nan=False)))
        database.execute('DELETE FROM samples WHERE received < ?', (now - 86400,))
        database.execute('DELETE FROM samples WHERE id NOT IN (SELECT id FROM samples ORDER BY id DESC LIMIT 8640)')
        database.execute('DELETE FROM commands WHERE issued < ?', (now - 604800,))
        if ack:
            database.execute('UPDATE commands SET ack=? WHERE id=? AND ack IS NULL', (ack['status'], ack['id']))
        command = database.execute('SELECT id,action,issued FROM commands WHERE ack IS NULL ORDER BY issued DESC LIMIT 1').fetchone()
    return {'ok': True, 'command': dict(zip(('id', 'action', 'issued'), command)) if command and 0 <= now - command[2] < 120 else None}
