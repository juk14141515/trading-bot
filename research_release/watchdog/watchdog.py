"""Read-only observations, pure evaluation, and local watchdog reports. No bot imports."""
import argparse
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import threading
import time

UNITS = ("tradebot.service", "tradebot-dashboard.service")
PROPERTIES = ("LoadState", "ActiveState", "SubState", "Result")
MAX_INPUT = 65536
MAX_SYSTEMCTL = 4096


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate_config(config):
    """Reject implicit schemas, unknown settings, and unbounded configuration."""
    if not isinstance(config, dict) or set(config) != {"heartbeats", "feed", "clock", "output_dir", "log_max_bytes", "log_backups"}:
        raise ValueError("invalid configuration fields")
    if not isinstance(config["heartbeats"], list) or not 1 <= len(config["heartbeats"]) <= 16:
        raise ValueError("configure 1..16 heartbeats")
    for source in config["heartbeats"] + [config["feed"], config["clock"]]:
        expected = {"path", "timestamp_keys", "timestamp_format", "max_age_seconds"}
        if source is config["clock"]:
            expected.add("market_open_keys")
        if not isinstance(source, dict) or set(source) != expected:
            raise ValueError("invalid source fields")
        if not isinstance(source["path"], str) or not Path(source["path"]).is_absolute():
            raise ValueError("source paths must be explicit and absolute")
        for field in expected & {"timestamp_keys", "market_open_keys"}:
            keys = source[field]
            if not isinstance(keys, list) or not 1 <= len(keys) <= 16 or any(not isinstance(k, str) or not k or len(k) > 128 for k in keys):
                raise ValueError("key paths must be nonempty lists of object keys")
        if source["timestamp_format"] not in ("unix_seconds", "iso8601"):
            raise ValueError("timestamp format must be explicit")
        age = source["max_age_seconds"]
        if not number(age) or not 0 < age <= 604800:
            raise ValueError("max age must be in (0, 604800]")
    if not isinstance(config["output_dir"], str) or not Path(config["output_dir"]).is_absolute():
        raise ValueError("output_dir must be absolute")
    for field, low, high in (("log_max_bytes", 1024, 1048576), ("log_backups", 1, 5)):
        if type(config[field]) is not int or not low <= config[field] <= high:
            raise ValueError("invalid log bound")
    output = Path(config["output_dir"]).resolve()
    for source in config["heartbeats"] + [config["feed"], config["clock"]]:
        if Path(source["path"]).resolve().is_relative_to(output):
            raise ValueError("input files must be outside the report directory")
    return config


def read_json(path):
    """Bounded regular-file reads; never return file contents on error."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_INPUT:
            raise ValueError("not a bounded regular file")
        data = handle.read(MAX_INPUT + 1)
        if len(data) > MAX_INPUT:
            raise ValueError("file exceeds limit")
        return json.loads(data)


def get_key(document, keys):
    for key in keys:
        if not isinstance(document, dict) or key not in document:
            raise ValueError("missing key")
        document = document[key]
    return document


def observe_source(source):
    try:
        document = read_json(source["path"])
        timestamp = get_key(document, source["timestamp_keys"])
        if source["timestamp_format"] == "iso8601":
            if not isinstance(timestamp, str):
                raise ValueError("invalid timestamp")
            text = timestamp.replace("Z", "+00:00")
            text = re.sub(r'(\d{2}:\d{2}:\d{2})\.(\d+)(?=[+-]\d{2}:\d{2}$|$)',
                          lambda match: match[1] + '.' + match[2][:6].ljust(6, '0'), text)
            parsed = dt.datetime.fromisoformat(text)
            if parsed.tzinfo is None:
                raise ValueError("timezone required")
            timestamp = parsed.timestamp()
        if not number(timestamp):
            raise ValueError("invalid timestamp")
        result = {"timestamp": timestamp}
        if "market_open_keys" in source:
            result["market_open"] = get_key(document, source["market_open_keys"])
        return result
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return {"error": "unavailable_or_invalid"}


def collect_units(timeout=3.0):
    """Only fixed systemctl show commands; capped stdout, discarded stderr."""
    if not number(timeout) or not 0 < timeout <= 5:
        raise ValueError("timeout must be in (0, 5]")
    states = {}
    for unit in UNITS:
        process = None
        reader = None
        data = bytearray()
        try:
            process = subprocess.Popen(
                ["/usr/bin/systemctl", "show", "--no-pager", "--property=" + ",".join(PROPERTIES), unit],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "SYSTEMD_PAGER": "cat"},
            )
            def consume():
                data.extend(process.stdout.read(MAX_SYSTEMCTL + 1))
                if len(data) > MAX_SYSTEMCTL:
                    process.kill()
            reader = threading.Thread(target=consume, daemon=True)
            reader.start()
            process.wait(timeout=timeout)
            reader.join(timeout=timeout)
            if reader.is_alive() or process.returncode != 0 or len(data) > MAX_SYSTEMCTL:
                raise ValueError("unavailable unit")
            values = {}
            for line in data.decode("ascii").splitlines():
                key, value = line.split("=", 1)
                if key not in PROPERTIES or key in values or len(value) > 128:
                    raise ValueError("invalid unit output")
                values[key] = value
            if set(values) != set(PROPERTIES):
                raise ValueError("incomplete unit output")
            states[unit] = values
        except (OSError, ValueError, UnicodeError, subprocess.TimeoutExpired):
            states[unit] = {"error": "unavailable_or_invalid"}
        finally:
            if process is not None:
                if process.poll() is None:
                    process.kill()
                process.wait()
                if reader is not None:
                    reader.join(timeout=0.2)
                process.stdout.close()
    return states


def freshness(observation, now, max_age):
    timestamp = observation.get("timestamp") if isinstance(observation, dict) else None
    if not number(timestamp):
        return "missing_or_invalid"
    if timestamp > now:
        return "future"
    return "stale" if now - timestamp > max_age else "fresh"


def unit_health(state):
    if not isinstance(state, dict) or not all(key in state for key in PROPERTIES):
        return "unknown"
    if state["LoadState"] != "loaded":
        return "not_loaded"
    if state["ActiveState"] != "active":
        return {"inactive": "inactive", "failed": "failed", "activating": "activating",
                "deactivating": "deactivating", "reloading": "reloading"}.get(state["ActiveState"], "unknown")
    if state["Result"] != "success":
        return "failed_result"
    return "healthy" if state["SubState"] == "running" else "not_running"


def evaluate(config, observations, now):
    """Pure, offline evaluator. No time lookup, file reads, or subprocesses."""
    if not number(now):
        raise ValueError("finite current UTC epoch time required")
    checks = {}
    for unit in UNITS:
        state = observations.get("units", {}).get(unit, {})
        checks["unit:" + unit] = unit_health(state)
    heartbeats = observations.get("heartbeats", [])
    for i, source in enumerate(config["heartbeats"]):
        checks["heartbeat:" + str(i)] = freshness(heartbeats[i] if i < len(heartbeats) else {}, now, source["max_age_seconds"])
    clock = observations.get("clock", {})
    clock_state = freshness(clock, now, config["clock"]["max_age_seconds"])
    market_open = clock.get("market_open")
    if clock_state == "fresh" and type(market_open) is not bool:
        clock_state = "invalid_market_open"
    checks["clock"] = clock_state
    market = ("open" if market_open else "closed") if clock_state == "fresh" else "unknown"
    feed = freshness(observations.get("feed", {}), now, config["feed"]["max_age_seconds"])
    # Missing, malformed and future feed timestamps never pass, even when closed.
    if market == "closed" and feed == "stale":
        feed = "stale_market_closed"
    checks["feed"] = feed
    okay = {"healthy", "fresh", "stale_market_closed"}
    return {"schema_version": 1, "observed_at": now, "healthy": all(v in okay for v in checks.values()),
            "market": market, "checks": checks}


def atomic_json(path, value):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, sort_keys=True, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def signature(report):
    return {key: report[key] for key in ("schema_version", "healthy", "market", "checks")}


def append_incident(path, report, max_bytes, backups):
    """Bound each generation and keep at most backups + 1 generations."""
    path = Path(path)
    event = {"observed_at": report["observed_at"], **signature(report)}
    line = (json.dumps(event, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    if len(line) > max_bytes:
        raise ValueError("incident exceeds log bound")
    if path.exists() and path.stat().st_size + len(line) > max_bytes:
        for i in range(backups, 0, -1):
            target = path.with_name(path.name + "." + str(i))
            source = path if i == 1 else path.with_name(path.name + "." + str(i - 1))
            if source.exists():
                os.replace(source, target)
    with path.open("ab") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def write_reports(config, report):
    """Single writer lock, change-only incidents, atomic status replacement."""
    directory = Path(config["output_dir"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = directory / ".writer-lock"
    lock.mkdir()  # Never remove another writer's lock; crash recovery is manual.
    try:
        status = directory / "status.json"
        try:
            previous = signature(read_json(status))
        except (OSError, ValueError, KeyError, TypeError):
            previous = None
        if previous != signature(report):
            append_incident(directory / "incidents.jsonl", report, config["log_max_bytes"], config["log_backups"])
        atomic_json(status, report)
    finally:
        lock.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="explicit JSON configuration")
    args = parser.parse_args()
    try:
        config = validate_config(read_json(args.config))
        if Path(args.config).resolve().is_relative_to(Path(config["output_dir"]).resolve()):
            raise ValueError("configuration must be outside output directory")
        observations = {"units": collect_units(),
                        "heartbeats": [observe_source(s) for s in config["heartbeats"]],
                        "feed": observe_source(config["feed"]), "clock": observe_source(config["clock"])}
        report = evaluate(config, observations, time.time())
        write_reports(config, report)
        return 0 if report["healthy"] else 1
    except (OSError, ValueError, TypeError, RecursionError):
        print("Watchdog configuration, collection or report I/O failed; no valid new status guaranteed.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
