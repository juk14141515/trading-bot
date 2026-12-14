import json
import math
import sqlite3
import time
import uuid
from contextlib import closing

LIMIT = 131072
ACTIONS = ('start', 'pause', 'resume', 'stop')
GPU_ACTIONS = ('gpu_enable', 'gpu_disable')


def gpu_capability(telemetry):
    hardware = telemetry.get('hardware') if isinstance(telemetry, dict) else None
    capability = hardware.get('gpu_research') if isinstance(hardware, dict) else None
    return capability if isinstance(capability, dict) else {}


def connect(path):
    connection = sqlite3.connect(path, timeout=5)
    connection.execute('CREATE TABLE IF NOT EXISTS node (id INTEGER PRIMARY KEY, seen REAL, payload TEXT)')
    connection.execute('CREATE TABLE IF NOT EXISTS command (id TEXT PRIMARY KEY, action TEXT, issued REAL, ack TEXT)')
    return connection


def view(path):
    with closing(connect(path)) as database:
        row = database.execute('SELECT seen,payload FROM node WHERE id=1').fetchone()
        command = database.execute('SELECT id,action,issued,ack FROM command ORDER BY issued DESC LIMIT 1').fetchone()
    online = bool(row and 0 <= time.time() - row[0] < 45)
    return {'online': online, 'seen': row[0] if row else None,
            'telemetry': json.loads(row[1]) if row else {},
            'command': dict(zip(('id', 'action', 'issued', 'ack'), command)) if command else None}


def enqueue(path, action):
    if action not in ACTIONS + GPU_ACTIONS:
        raise ValueError('Unsupported research control')
    with closing(connect(path)) as database, database:
        database.execute('BEGIN IMMEDIATE')
        row = database.execute('SELECT seen,payload FROM node WHERE id=1').fetchone()
        if not row or not 0 <= time.time() - row[0] < 45:
            raise ValueError('Research PC is offline; no command queued')
        if action in GPU_ACTIONS:
            capability = gpu_capability(json.loads(row[1]))
            if capability.get('protocol') != 1 or capability.get('controls_supported') is not True:
                raise ValueError('Desktop GPU control upgrade has not been confirmed')
            if action == 'gpu_enable' and capability.get('cuda_available') is not True:
                raise ValueError('Desktop reports CUDA unavailable')
        pending = database.execute('SELECT issued FROM command WHERE ack IS NULL ORDER BY issued DESC LIMIT 1').fetchone()
        if pending and time.time() - pending[0] < 120:
            raise ValueError('Wait for the pending command acknowledgement')
        identifier = uuid.uuid4().hex
        database.execute('INSERT INTO command VALUES (?,?,?,NULL)', (identifier, action, time.time()))
        database.execute('DELETE FROM command WHERE issued < ?', (time.time() - 604800,))
    return identifier


def sync(path, message):
    if not isinstance(message, dict) or set(message) != {'telemetry', 'ack'}:
        raise ValueError('Invalid envelope')
    telemetry = message['telemetry']
    if not isinstance(telemetry, dict) or set(telemetry) != {'state', 'mode', 'hardware', 'queue', 'engine', 'jobs'}:
        raise ValueError('Invalid telemetry')
    payload = json.dumps(telemetry, allow_nan=False)
    if len(payload.encode()) > LIMIT // 2:
        raise ValueError('Telemetry too large')
    ack = message['ack']
    if ack is not None and (not isinstance(ack, dict) or set(ack) != {'id', 'status'} or
                            not isinstance(ack['id'], str) or len(ack['id']) != 32 or
                            ack['status'] not in ('accepted', 'rejected', 'interrupted')):
        raise ValueError('Invalid acknowledgement')
    with closing(connect(path)) as database, database:
        database.execute('INSERT OR REPLACE INTO node VALUES (1,?,?)', (time.time(), payload))
        if ack:
            database.execute('UPDATE command SET ack=? WHERE id=? AND ack IS NULL', (ack['status'], ack['id']))
        row = database.execute('SELECT id,action,issued FROM command WHERE ack IS NULL ORDER BY issued DESC LIMIT 1').fetchone()
    command = dict(zip(('id', 'action', 'issued'), row)) if row and 0 <= time.time() - row[2] < 120 else None
    return {'ok': True, 'command': command}


def valid_command(command):
    return (isinstance(command, dict) and set(command) == {'id', 'action', 'issued'} and
            isinstance(command['id'], str) and len(command['id']) == 32 and
            all(character in '0123456789abcdef' for character in command['id']) and
            command['action'] in ACTIONS + GPU_ACTIONS and type(command['issued']) in (int, float) and
            math.isfinite(command['issued']) and 0 <= time.time() - command['issued'] < 120)
