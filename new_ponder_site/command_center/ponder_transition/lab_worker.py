"""Independent research queue worker. No credentials, network or broker imports."""

import argparse
from contextlib import closing
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import uuid

from .learning_record import run_learning_study, learning_sources
from .storage import dataset_path, read_json, save_json


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def connect(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "jobs.sqlite3"
    if path.is_symlink():
        raise ValueError("Queue cannot be a symlink")
    connection = sqlite3.connect(path, timeout=2)
    connection.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, owner TEXT NOT NULL, requested_at TEXT NOT NULL, state TEXT NOT NULL, finished_at TEXT)")
    connection.commit()
    return connection


def enqueue(root, owner, request_id):
    if not isinstance(owner, str) or not 1 <= len(owner) <= 100:
        raise ValueError("Authenticated owner required")
    if not isinstance(request_id, str) or str(uuid.UUID(request_id)) != request_id:
        raise ValueError("Canonical request UUID required")
    with closing(connect(root)) as connection, connection:
        existing = connection.execute("SELECT owner,state FROM jobs WHERE id=?", (request_id,)).fetchone()
        if existing:
            if existing[0] != owner:
                raise ValueError("Request belongs to another owner")
            return {"id": request_id, "state": existing[1], "duplicate": True}
        active = connection.execute("SELECT count(*) FROM jobs WHERE state IN ('requested','running')").fetchone()[0]
        if active >= 1:
            raise ValueError("One research run is already pending")
        connection.execute("INSERT INTO jobs VALUES (?,?,?,?,NULL)", (request_id, owner, timestamp(), "requested"))
    return {"id": request_id, "state": "requested", "duplicate": False}


def jobs(root, owner):
    with closing(connect(root)) as connection:
        rows = connection.execute("SELECT id,requested_at,state,finished_at FROM jobs WHERE owner=? ORDER BY requested_at DESC LIMIT 10", (owner,)).fetchall()
    result = []
    for row in rows:
        item = dict(zip(("id", "requested_at", "state", "finished_at"), row))
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(item["requested_at"])).total_seconds()
        item["worker_review_required"] = item["state"] == "running" and age > 600
        result.append(item)
    return result


def gathered_catalog(project):
    result = []
    for path in sorted((Path(project) / "research_data").glob("*_setups.csv"))[:40]:
        if path.is_symlink() or path.stat().st_size > 20_000_000:
            continue
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                counts, total = {}, 0
                for row in reader:
                    total += 1
                    if total > 100000:
                        raise ValueError("Dataset row bound exceeded")
                    condition = row.get("market_regime") or "unknown"
                    condition = condition if re.fullmatch(r"[A-Za-z0-9 _-]{1,60}", condition) else "unrecognized"
                    counts[condition] = counts.get(condition, 0) + 1
                columns = reader.fieldnames or []
            result.append({"file": path.name, "rows": total, "condition_counts": counts,
                           "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                           "scope": "gathered_research_not_account_history",
                           "ohlc_ready": all(key in columns for key in ("open", "high", "low", "close")),
                           "performance_verified": False})
        except (OSError, ValueError, UnicodeError, csv.Error):
            result.append({"file": path.name, "status": "unavailable", "performance_verified": False})
    return result


def work(root, project):
    root = Path(root)
    config = read_json(root / "lab.json", 10000)
    if config != {"schema": 1, "enabled": True, "automatic_promotion": False}:
        return {"status": "LAB_DISABLED", "execution_enabled": False}
    with closing(connect(root)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT id FROM jobs WHERE state='requested' ORDER BY requested_at LIMIT 1").fetchone()
        if not row:
            running = connection.execute("SELECT 1 FROM jobs WHERE state='running' LIMIT 1").fetchone()
            connection.rollback()
            return {"status": "RUNNING_OR_INTERRUPTED_REVIEW_REQUIRED" if running else "IDLE", "execution_enabled": False}
        identifier = row[0]
        connection.execute("UPDATE jobs SET state='running' WHERE id=? AND state='requested'", (identifier,))
        connection.commit()
    report = {"schema": 1, "observed_at": timestamp(), "status": "RUNNING", "job_id": identifier,
              "execution_enabled": False, "automatic_promotion": False,
              "gathered_data": gathered_catalog(project), "studies": []}
    report['learning_sources'] = learning_sources(project)
    state = "completed"
    try:
        manifest = read_json(root / "datasets.json", 10000)
        if set(manifest) != {"schema", "datasets"} or manifest["schema"] != 1 or not isinstance(manifest["datasets"], list) or len(manifest["datasets"]) > 10:
            raise ValueError("Unexpected dataset manifest")
        for relative in manifest["datasets"]:
            try:
                dataset = read_json(dataset_path(root / "data", relative), 30_000_000)
                study = run_learning_study(dataset, root / "experiments.sqlite3")
                report["studies"].append(study)
            except Exception:
                state = "partial"
                report["studies"].append({"status": "DATA_OR_EXPERIMENT_REVIEW_REQUIRED"})
        report["status"] = "REVIEW_REQUIRED" if manifest["datasets"] else "AWAITING_COMPLETED_OHLC_DATA"
        if state == "partial":
            report["status"] = "PARTIAL_REVIEW_REQUIRED"
    except Exception:
        state = "failed"
        report["status"] = "LAB_INPUT_UNAVAILABLE"
    report["observed_at"] = timestamp()
    save_json(root / "lab_latest.json", report)
    with closing(connect(root)) as connection, connection:
        connection.execute("UPDATE jobs SET state=?,finished_at=? WHERE id=? AND state='running'", (state, timestamp(), identifier))
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--project", required=True)
    arguments = parser.parse_args()
    try:
        report = work(arguments.root, arguments.project)
        print(json.dumps({"status": report["status"], "execution_enabled": False}))
    except Exception:
        print(json.dumps({"status": "LAB_WORKER_UNAVAILABLE", "execution_enabled": False}))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
