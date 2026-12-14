import argparse
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

FILES = ('pc_monitor.py', 'research_session.py', 'session_job.py', 'windows_guard.py', 'session_dataset.example.json')


def main():
    import msvcrt
    parser = argparse.ArgumentParser()
    parser.add_argument('--monitor-folder', type=Path, required=True)
    args = parser.parse_args()
    source = Path(__file__).resolve().parent
    target = args.monitor_folder.resolve(strict=True)
    if source == target or not (target/'pc_monitor.py').is_file() or not (target/'gpu_research.py').is_file():
        raise ValueError('Choose the existing Desktop Monitor folder, not the worker or this upgrade folder')
    hashes = json.loads((source/'upgrade_baseline.json').read_text())
    for name, expected in hashes.items():
        path = target/name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('Monitor version differs; inspect before upgrading: '+name)
    for name in FILES:
        if (target/name).is_symlink():
            raise ValueError('Refusing symlink target')
        if name.endswith('.py'):
            compile((source/name).read_text(),name,'exec')
    runtime = target/'monitor_runtime'
    runtime.mkdir(exist_ok=True)
    with (runtime/'monitor.lock').open('a+b') as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as error:
            raise RuntimeError('Existing monitor is running. Stop that monitor before upgrading; do not stop the trading bot.') from error
        backup=target/('before_sessions_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
        backup.mkdir()
        manifest=[]
        for name in FILES:
            exists=(target/name).exists()
            if exists:
                shutil.copy2(target/name,backup/name)
            manifest.append({'file':name,'existed':exists})
        (backup/'manifest.json').write_text(json.dumps(manifest,indent=2))
        try:
            for name in FILES:
                temporary=target/(name+'.upgrade-tmp')
                shutil.copy2(source/name,temporary)
                temporary.replace(target/name)
        except BaseException:
            for record in manifest:
                path=target/record['file']
                if record['existed']:
                    shutil.copy2(backup/record['file'],path)
                else:
                    path.unlink(missing_ok=True)
            raise
    print('Desktop session files prepared. Backup: '+str(backup))
    print('Nothing started. Server compatibility and a reviewed dataset are required before a research session can run.')


if __name__ == '__main__':
    main()
