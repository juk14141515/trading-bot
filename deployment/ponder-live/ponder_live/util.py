import json, os, re, tempfile
from datetime import datetime, timezone


def parse_ts(value):
    text = str(value).replace('Z', '+00:00')
    text = re.sub(r'(\d{2}:\d{2}:\d{2})\.(\d+)', lambda m: m[1] + '.' + m[2][:6].ljust(6, '0'), text)
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError('timestamp needs timezone')
    return parsed.astimezone(timezone.utc)


def age_seconds(value, now):
    return (now - parse_ts(value)).total_seconds()


def atomic_write_json(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, prefix='.tmp-')
    with os.fdopen(fd, 'w') as handle:
        json.dump(data, handle, indent=1, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    dfd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)
