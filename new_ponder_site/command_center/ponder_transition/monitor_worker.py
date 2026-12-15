"""Account observer process: GET-only, no trade/order mutation methods."""

import argparse
import json
from pathlib import Path

from .accounts import AccountMonitor
from .storage import read_json, save_json


def observe(root, monitor_factory=AccountMonitor):
    root = Path(root)
    profile = read_json(root / "account.json", 10000)
    report = monitor_factory(profile).snapshot("1M")
    save_json(root / "account" / "latest.json", report)
    return {"status": report["status"], "execution_enabled": False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    arguments = parser.parse_args()
    try:
        print(json.dumps(observe(arguments.root)))
    except Exception:
        print(json.dumps({"status": "ACCOUNT_OBSERVER_UNAVAILABLE", "execution_enabled": False}))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
