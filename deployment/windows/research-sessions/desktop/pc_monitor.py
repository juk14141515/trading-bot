"""Windows sensors and bounded GPU studies over the restricted outbound SSH gateway."""

import argparse
import csv
import importlib.util
import io
import json
import math
import msvcrt
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from research_session import Session, atomic_json
from windows_guard import contain_monitor

HERE = Path(__file__).resolve().parent
FLAGS = subprocess.CREATE_NO_WINDOW


def command(arguments, timeout=12):
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=timeout, creationflags=FLAGS)
    if result.returncode:
        raise RuntimeError('Sensor or SSH command failed')
    return result.stdout


def reading(value):
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (ValueError, TypeError):
        return None


def sensors():
    hardware = {'cpu_percent': None, 'ram_used_mb': None, 'ram_total_mb': None, 'cpu_temp_c': None}
    gpus, processes, errors = [], [], []
    try:
        script = "$cpu=Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter \"Name='_Total'\"; $ram=Get-CimInstance Win32_OperatingSystem; $procs=@(Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 16 | ForEach-Object { @{pid=$_.Id;name=$_.ProcessName;cpu_seconds=$_.CPU;ram_mb=[math]::Round($_.WorkingSet64/1MB,1);gpu_memory_mb=$null} }); @{cpu_percent=$cpu.PercentProcessorTime;ram_total_mb=[math]::Round($ram.TotalVisibleMemorySize/1024,1);ram_used_mb=[math]::Round(($ram.TotalVisibleMemorySize-$ram.FreePhysicalMemory)/1024,1);processes=$procs} | ConvertTo-Json -Depth 4 -Compress"
        data = json.loads(command(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script]))
        hardware.update({key: reading(data.get(key)) for key in hardware if key != 'cpu_temp_c'})
        processes = data.get('processes', [])
        for process in processes:
            process['name'] = Path(str(process['name'])).name[:100]
            process['cpu_seconds'] = reading(process['cpu_seconds'])
    except Exception:
        errors.append('CPU/RAM/process readings unavailable')
    executable = shutil.which('nvidia-smi')
    if not executable:
        fallback = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/nvidia-smi.exe'
        executable = str(fallback) if fallback.is_file() else None
    if executable:
        try:
            fields = ['name', 'temperature_c', 'utilization_pct', 'memory_used_mb', 'memory_total_mb', 'power_w', 'power_limit_w', 'fan_pct']
            output = command([executable, '--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,power.limit,fan.speed', '--format=csv,noheader,nounits'])
            for row in csv.reader(io.StringIO(output)):
                if len(row) == len(fields):
                    gpus.append(dict(zip(fields, [row[0].strip()[:160]] + [reading(value.strip()) for value in row[1:]])))
            output = command([executable, '--query-compute-apps=pid,process_name,used_gpu_memory', '--format=csv,noheader,nounits'])
            for row in csv.reader(io.StringIO(output)):
                if len(row) != 3 or not row[0].strip().isdigit():
                    continue
                identifier = int(row[0].strip())
                existing = next((process for process in processes if process['pid'] == identifier), None)
                if existing:
                    existing['gpu_memory_mb'] = reading(row[2].strip())
                elif len(processes) < 24:
                    processes.append({'pid': identifier, 'name': Path(row[1].strip()).name[:100],
                                      'cpu_seconds': None, 'ram_mb': None, 'gpu_memory_mb': reading(row[2].strip())})
        except Exception:
            errors.append('Some NVIDIA sensors or compute-process readings unavailable')
    else:
        errors.append('NVIDIA sensor utility unavailable')
    return hardware, gpus[:8], processes[:24], errors


def ssh_arguments(config, runtime):
    remote = config.get('remote', {})
    host = remote.get('host', '')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', host) or remote.get('user') != 'ponder-worker':
        raise ValueError('Existing restricted ponder-worker SSH configuration required')
    identity = Path(remote.get('identity_file', '')).expanduser().resolve()
    known = Path(remote.get('known_hosts_file', '')).expanduser().resolve()
    if not identity.is_file() or not known.is_file():
        raise ValueError('Dedicated worker identity and verified known-hosts file required')
    empty = runtime / 'empty_ssh_config'
    empty.touch(exist_ok=True)
    return ['ssh', '-F', str(empty), '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'IdentitiesOnly=yes', '-o', 'ClearAllForwardings=yes', '-o', 'ForwardAgent=no',
            '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
            '-o', 'UserKnownHostsFile=' + str(known), '-i', str(identity), 'ponder-worker@' + host,
            'ponder-research-monitor-v1']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    runtime = HERE / 'monitor_runtime'
    runtime.mkdir(exist_ok=True)
    lock = (runtime / 'monitor.lock').open('a+b')
    lock.seek(0)
    if not lock.read(1):
        lock.write(b'0')
        lock.flush()
    lock.seek(0)
    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    config = json.loads(args.config.read_text(encoding='utf-8-sig'))
    ssh = ssh_arguments(config, runtime)
    cuda = False
    if importlib.util.find_spec('torch'):
        import torch
        cuda = bool(torch.cuda.is_available())
    if args.check:
        hardware, gpus, processes, errors = sensors()
        engine = Session(HERE / 'research_sessions', HERE / 'session_dataset.json')
        sample = {'schema': 2, 'session': engine.status(), 'sampled_at': datetime.now(timezone.utc).isoformat(), 'hardware': hardware,
                  'gpus': gpus, 'processes': processes, 'errors': errors,
                  'gpu_job': {'cuda_available': cuda, 'enabled': False, 'state': 'idle' if cuda else 'cuda_unavailable',
                              'completed': 0, 'last_result': None}}
        response = subprocess.run(ssh, input=json.dumps({'sample': sample, 'ack': None}, allow_nan=False),
                                  capture_output=True, text=True, timeout=25, creationflags=FLAGS)
        if response.returncode or json.loads(response.stdout).get('ok') is not True:
            raise SystemExit('Restricted monitor connection failed. Check worker SSH configuration and server monitor installation.')
        print(json.dumps({'ssh_monitor_connected': True, 'cuda_available': cuda, 'gpu_sensor_count': len(gpus)}))
        lock.close()
        return
    jobs = HERE / 'gpu_jobs'
    jobs.mkdir(exist_ok=True)
    containment_handle = contain_monitor()
    engine = Session(HERE / 'research_sessions', HERE / 'session_dataset.json')
    last_gateway = 0
    child, active, output_path, log_file = None, None, None, None
    enabled, state, completed, last_result, ack = False, 'idle' if cuda else 'cuda_unavailable', 0, None, None
    command_checkpoint = runtime / 'last-command.json'
    previous_command = json.loads(command_checkpoint.read_text()) if command_checkpoint.exists() else None
    last_id = previous_command['id'] if previous_command else None
    ack = previous_command
    try:
        while True:
            started = time.monotonic()
            if child and (child.poll() is not None or started - child_started > 90):
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
                success = child.returncode == 0 and output_path.exists()
                log_file.close()
                if success:
                    result = json.loads(output_path.read_text(encoding='utf-8'))
                    keys = ('backend', 'paths_completed', 'elapsed_seconds', 'peak_allocated_bytes', 'cpu_parity_paths', 'evidence')
                    last_result = {key: result[key] for key in keys}
                    completed += 1
                active.rename(active.with_suffix('.completed' if success else '.failed'))
                state = 'completed' if success else 'failed'
                child = None
            if enabled and not child and cuda:
                pending = sorted(jobs.glob('*.json'))
                if pending:
                    from gpu_research import MAX_INPUT_BYTES, validate
                    active = pending[0]
                    if active.stat().st_size > MAX_INPUT_BYTES:
                        active.rename(active.with_suffix('.rejected'))
                    else:
                        try:
                            validate(json.loads(active.read_text(encoding='utf-8-sig')))
                        except (ValueError, TypeError):
                            active.rename(active.with_suffix('.rejected'))
                            state = 'failed'
                        else:
                            identifier = str(time.time_ns())
                            output_path = runtime / ('gpu-result-' + identifier + '.json')
                            log_file = (runtime / ('gpu-job-' + identifier + '.log')).open('wb')
                            child = subprocess.Popen([sys.executable, str(HERE / 'gpu_research.py'), '--input', str(active), '--output', str(output_path)], stdout=log_file, stderr=log_file, creationflags=FLAGS)
                            child_started, state = time.monotonic(), 'running'
            hardware, gpus, processes, errors = sensors()
            engine.tick(cuda, gpus, time.monotonic()-last_gateway < 35)
            sample = {'schema': 2, 'session': engine.status(), 'sampled_at': datetime.now(timezone.utc).isoformat(), 'hardware': hardware,
                      'gpus': gpus, 'processes': processes, 'errors': errors,
                  'gpu_job': {'cuda_available': cuda, 'enabled': enabled, 'state': 'running' if engine.child is not None else state,
                                  'completed': completed, 'last_result': last_result}}
            try:
                response = subprocess.run(ssh, input=json.dumps({'sample': sample, 'ack': ack}, allow_nan=False),
                                          capture_output=True, text=True, timeout=25, creationflags=FLAGS)
                if response.returncode or len(response.stdout) > 131072:
                    raise ConnectionError('Restricted SSH exchange failed')
                result = json.loads(response.stdout)
                if result.get('ok') is not True:
                    raise ConnectionError('Server rejected monitor sample')
                last_gateway = time.monotonic()
                ack = None
                request = result.get('command')
                if request and request.get('id') != last_id:
                    valid = (set(request) == {'id', 'action', 'issued'} and isinstance(request['id'], str)
                             and re.fullmatch('[a-f0-9]{32}', request['id']) and type(request['issued']) in (int, float)
                             and 0 <= time.time() - request['issued'] < 120
                             and request['action'] in ('gpu_test', 'gpu_run_queue', 'gpu_stop', 'session_balanced', 'session_intensive', 'session_pause', 'session_resume', 'session_stop'))
                    accepted = False
                    if valid:
                        action = request['action']
                        atomic_json(command_checkpoint, {'id': request['id'], 'status': 'interrupted'})
                        if action.startswith('session_'):
                            try:
                                if child or enabled:
                                    raise ValueError('Stop legacy GPU queue before session controls')
                                engine.control(action, cuda, gpus)
                                accepted = True
                            except (ValueError, OSError, TypeError, KeyError):
                                accepted = False
                        elif action == 'gpu_stop':
                            enabled, state = False, 'stopped'
                            if engine.record['state'] == 'running':
                                engine.halt('paused', 'Legacy GPU stop requested; explicit session resume required')
                            if child:
                                child.terminate()
                                child.wait(timeout=5)
                                log_file.close()
                                active.rename(active.with_suffix('.interrupted'))
                                child = None
                            accepted = True
                        elif cuda and engine.record['state'] not in ('running', 'paused'):
                            if action == 'gpu_test':
                                shutil.copyfile(HERE / 'synthetic-gpu-job.json', jobs / ('synthetic-' + request['id'] + '.json'))
                            enabled, accepted = True, True
                        last_id = request['id']
                        ack = {'id': last_id, 'status': 'accepted' if accepted else 'rejected'}
                        atomic_json(command_checkpoint, ack)
                (runtime / 'connection.json').write_text(json.dumps({'last_success': sample['sampled_at'], 'state': state}), encoding='utf-8')
            except Exception:
                enabled = False
                last_gateway = 0
                if engine.record['state'] == 'running':
                    engine.halt('paused', 'Gateway exchange failed; explicit resume required')
                (runtime / 'connection.json').write_text(json.dumps({'connection': 'unavailable', 'state': state}), encoding='utf-8')
            time.sleep(max(1, 10 - (time.monotonic() - started)))
    finally:
        if engine.record['state'] == 'running':
            engine.halt('paused', 'Monitor stopped; explicit resume required')
        if child and child.poll() is None:
            child.terminate()
            child.wait(timeout=5)
        if log_file and not log_file.closed:
            log_file.close()
        lock.close()


if __name__ == '__main__':
    main()
