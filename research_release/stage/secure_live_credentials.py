"""Interactive, hidden credential entry for the observation-only service."""

import argparse
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from ponder_transition.accounts import ReadOnlyAlpaca, account_reference


def replace_private(path, content, mode, replace=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise ValueError("Symlink targets are not allowed")
    if path.exists():
        if not replace:
            raise ValueError("File exists; inspect its purpose before requesting replacement")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup = path.with_name(path.name + ".backup-" + stamp)
        shutil.copy2(path, backup)
        os.chmod(backup, mode)
    descriptor, temporary = tempfile.mkstemp(prefix=".observer-setup-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="/home/ubuntu/trading-bot")
    parser.add_argument("--replace-existing-observer-keys", action="store_true")
    arguments = parser.parse_args()
    if not sys.stdin.isatty() or not hasattr(os, "geteuid") or os.geteuid() != 0:
        raise ValueError("Run interactively on the server with sudo; never pass keys as arguments")
    profile_path = Path(arguments.project) / "transition_state/account.json"
    credential_path = Path("/etc/ponder-transition/live-data.env")
    if credential_path.exists() and not arguments.replace_existing_observer_keys:
        raise ValueError("Observer credentials already exist; no files changed")
    if not profile_path.is_file() or profile_path.is_symlink():
        raise ValueError("Install the reviewed transition package first")
    print("Hidden input. Verification uses the live account GET endpoint only; no orders or deposits.")
    key = getpass.getpass("Live API key ID: ")
    secret = getpass.getpass("Live API secret: ")
    if not all(re.fullmatch(r"[A-Za-z0-9_+/=-]{8,200}", value) for value in (key, secret)):
        raise ValueError("Unexpected credential format")
    environment = {"PONDER_LIVE_DATA_KEY_ID": key, "PONDER_LIVE_DATA_SECRET_KEY": secret}
    account = ReadOnlyAlpaca("live_observe", environment).get("account")
    reference = account_reference(account.get("id"))
    profile = {"schema": 1, "mode": "live_observe", "enabled": True,
               "expected_account_ref": reference, "funding_intent_usd": "500"}
    content = "PONDER_LIVE_DATA_KEY_ID=" + key + "\nPONDER_LIVE_DATA_SECRET_KEY=" + secret + "\n"
    replace_private(credential_path, content, 0o600, arguments.replace_existing_observer_keys)
    replace_private(profile_path, json.dumps(profile, indent=2), 0o644, True)
    print("Live account verified and observer identity pinned. Credentials hidden. No service started, no execution enabled.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("Setup stopped. No order or activation request was sent. Check paths, existing files and account access; do not paste keys into chat.")
        raise SystemExit(1)
