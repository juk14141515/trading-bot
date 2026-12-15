
import os
import json
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

def _load_env_value(key):
    value = os.getenv(key)
    if value:
        return value

    env_path = Path(__file__).with_name(".env")
    if not env_path.exists():
        return None

    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        k, v = line.split("=", 1)
        if k.strip() == key:
            return v.strip().strip('"').strip("'")

    return None


def _record_delivery(status, http_status=None):
    record = {'channel': 'ntfy', 'attempted_at': datetime.now(timezone.utc).isoformat(),
              'status': status, 'http_status': http_status,
              'device_receipt': 'unconfirmed'}
    temporary = None
    try:
        path = Path(__file__).with_name('push_delivery_status.json')
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, prefix='.push-status-', delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(record, handle)
        temporary.replace(path)
    except OSError:
        print('PUSH | delivery status storage unavailable')
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    print('PUSH | ' + status + ' | http=' + str(http_status or 'unavailable'))


def send_push(title, message, priority="default", tags="chart_with_upwards_trend"):
    topic = _load_env_value("NTFY_TOPIC")

    if not topic:
        _record_delivery('not_configured')
        return False

    url = f"https://ntfy.sh/{topic}"

    try:
        result = subprocess.run(
            [
                "curl",
                "-sS", "--fail", "--max-time", "8",
                "--write-out", "\n%{http_code}",
                "-H", f"Title: {title}",
                "-H", f"Priority: {priority}",
                "-H", f"Tags: {tags}",
                "--data-raw", message,
                url,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

        body, separator, code = result.stdout.rpartition('\n')
        http_status = int(code) if separator and code.isdigit() else None
        if result.returncode or http_status is None or not 200 <= http_status < 300:
            _record_delivery('rejected' if http_status and http_status >= 300 else 'unconfirmed', http_status)
            return False
        try:
            acknowledgement = json.loads(body)
        except (ValueError, TypeError):
            acknowledgement = {}
        if not isinstance(acknowledgement, dict) or acknowledgement.get('event') != 'message' or not isinstance(acknowledgement.get('id'), str) or not acknowledgement['id']:
            _record_delivery('unconfirmed', http_status)
            return False
        _record_delivery('server_accepted', http_status)
        return True

    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
        _record_delivery('unconfirmed')
        return False


def important_alert(title, message, priority="default", tags="chart_with_upwards_trend"):
    return send_push(title, message, priority, tags)
