import json
import os
import signal
import sys

from remote_protocol import LIMIT, sync


if __name__ == '__main__':
    signal.alarm(20)
    os.umask(0o007)
    original = os.environ.get('SSH_ORIGINAL_COMMAND')
    if original not in ('ponder-research-control-v1', 'ponder-research-monitor-v1', 'ponder-research-data-v1'):
        raise SystemExit('Research protocol only; shell and forwarding are disabled.')
    try:
        raw = sys.stdin.buffer.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError('Request too large')
        if original == 'ponder-research-data-v1':
            from data_protocol import dispatch
            result = dispatch(json.loads(raw))
        elif original == 'ponder-research-monitor-v1':
            from monitor_protocol import sync as monitor_sync
            result = monitor_sync('/srv/ponder-research-control/monitor.sqlite', json.loads(raw))
        else:
            result = sync('/srv/ponder-research-control/control.sqlite', json.loads(raw))
        sys.stdout.write(json.dumps(result, allow_nan=False))
    except Exception:
        sys.stdout.write('{"ok":false}')
        raise SystemExit(1)
