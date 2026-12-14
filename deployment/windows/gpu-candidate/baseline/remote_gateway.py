import json
import os
import signal
import sys

from remote_protocol import LIMIT, sync


if __name__ == '__main__':
    signal.alarm(20)
    os.umask(0o007)
    if os.environ.get('SSH_ORIGINAL_COMMAND') != 'ponder-research-control-v1':
        raise SystemExit('Research protocol only; shell and forwarding are disabled.')
    try:
        raw = sys.stdin.buffer.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError('Request too large')
        result = sync('/srv/ponder-research-control/control.sqlite', json.loads(raw))
        sys.stdout.write(json.dumps(result, allow_nan=False))
    except Exception:
        sys.stdout.write('{"ok":false}')
        raise SystemExit(1)
