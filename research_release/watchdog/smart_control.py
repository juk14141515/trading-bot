"""Preparation-only entry-hold decisions and optional local marker creation.

No bot integration, CLI, automatic execution, clock reads, or environment reads.
The caller supplies a separately verified paper-mode attestation, freshness,
watchdog health, ownership and consecutive prior failure count. These are trust
boundaries, not inferred bot schemas. Never feed an unverified/stale cached
paper-mode flag into paper_mode_verified.

Freshness values: FRESH, STALE, UNKNOWN, FUTURE. Anything except FRESH fails
closed. watchdog_health must be exactly True to be healthy. A fresh, valid
watchdog can report healthy during market closure; closure alone is not a fault.
Ownership: NONE, WATCHDOG, MANUAL, RISK, OTHER, UNKNOWN. Unrecognized ownership
is UNKNOWN. Existing holds always yield KEEP_HOLD, including stale, expired or
malformed own markers. Ownership must be based on marker presence/verification,
never on whether expires_at has elapsed.

consecutive_failures counts distinct preceding observations. Pass the returned
count into the next evaluation exactly once per distinct observation; this pure
function cannot deduplicate replayed samples or verify caller state persistence.
Only failures with independently verified paper mode advance the count. A fresh
healthy observation or unverified paper mode resets it. Two such consecutive
failures are required before requesting a new hold. There is no release action,
even after recovery. Operator review is required to remove any marker/halt.

The optional executor creates only WATCHDOG_ENTRY_HOLD.json in a pre-existing,
dedicated, trusted absolute root. It never overwrites or deletes a marker. A
same-root temporary file plus atomic hard-link publication on POSIX, or Windows
rename without replacement, gives create-only semantics. Unsupported filesystems
fail rather than weaken this rule.
The expiry is a review deadline, NOT permission to resume. A consumer must keep
holding on presence, unreadable/invalid content or expiry until separately
verified operator/recovery handling. Nothing here implements that handling.

Not integrated with trading code. These decisions/markers do not stop entries
until a separately reviewed consumer implements their semantics. No live-mode
actuation, sell/cancel/order operations, credential reads, STOP_TRADING writes,
network, restart, installation or deployment capabilities exist here. Filesystem
errors propagate: operators must treat them as unverified control, never resume.
Code, configuration and parent directories must be protected against hostile
writers. Concurrent publication is safe; parent replacement by privileged actors
and directory durability across power loss are outside this preparation's scope.
"""

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import stat
import tempfile

HOLD_NEW_ENTRIES = "HOLD_NEW_ENTRIES"
KEEP_HOLD = "KEEP_HOLD"
NO_ACTION = "NO_ACTION"
MARKER_NAME = "WATCHDOG_ENTRY_HOLD.json"
OWNER = "ponder-server-watchdog"
MAX_FAILURES = 1000000
MAX_MARKER_BYTES = 4096
OWNERSHIPS = frozenset({"NONE", "WATCHDOG", "MANUAL", "RISK", "OTHER", "UNKNOWN"})


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    consecutive_failures: int
    paper_mode_verified: bool
    current_entry_stop_ownership: str


def decide(*, observation_freshness, paper_mode_verified, watchdog_health,
           current_entry_stop_ownership, consecutive_failures):
    """Pure decision. Only an exact True attestation allows a new paper hold."""
    if type(consecutive_failures) is not int or not 0 <= consecutive_failures <= MAX_FAILURES:
        raise ValueError("prior failure count must be an integer in [0, 1000000]")
    ownership = current_entry_stop_ownership
    if not isinstance(ownership, str) or ownership not in OWNERSHIPS:
        ownership = "UNKNOWN"
    paper = paper_mode_verified is True
    healthy = observation_freshness == "FRESH" and watchdog_health is True
    count = min(consecutive_failures + 1, MAX_FAILURES) if paper and not healthy else 0
    if ownership != "NONE":
        return Decision(KEEP_HOLD, "existing_or_unknown_hold_requires_review", count, paper, ownership)
    if not paper:
        return Decision(NO_ACTION, "paper_mode_not_verified_no_control", 0, False, ownership)
    if healthy:
        return Decision(NO_ACTION, "fresh_healthy_watchdog", 0, True, ownership)
    if count < 2:
        return Decision(NO_ACTION, "await_second_verified_failure", count, True, ownership)
    return Decision(HOLD_NEW_ENTRIES, "consecutive_verified_failures", count, True, ownership)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _publish_create_only(source, target):
    if os.name == "nt":
        os.rename(source, target)  # Windows rename rejects any existing target.
    else:
        os.link(source, target)  # POSIX rename would overwrite; link never does.


def _existing_marker_state(path, now):
    """Inspect only our fixed marker; every pre-existing object remains a hold."""
    try:
        # Also reject links on platforms without O_NOFOLLOW before opening.
        # The root must remain protected against hostile concurrent mutation.
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return "KEEP_HOLD_UNVERIFIED"
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags)
    except FileNotFoundError:
        # A dangling symlink still owns this name and must not be replaced.
        return "KEEP_HOLD_UNVERIFIED" if os.path.lexists(path) else None
    except OSError:
        return "KEEP_HOLD_UNVERIFIED"
    try:
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_MARKER_BYTES:
                return "KEEP_HOLD_UNVERIFIED"
            data = handle.read(MAX_MARKER_BYTES + 1)
            if len(data) > MAX_MARKER_BYTES:
                return "KEEP_HOLD_UNVERIFIED"
            marker = json.loads(data)
        if not isinstance(marker, dict) or marker.get("owner") != OWNER or marker.get("schema_version") != 1 or marker.get("action") != HOLD_NEW_ENTRIES:
            return "KEEP_HOLD_UNVERIFIED"
        created, expiry = marker.get("created_at"), marker.get("expires_at")
        if not _finite(created) or not _finite(expiry) or not 0 <= created <= now or not created < expiry:
            return "KEEP_HOLD_UNVERIFIED"
        return "KEEP_HOLD_EXPIRED_REVIEW_REQUIRED" if expiry <= now else "KEEP_HOLD_EXISTING"
    except (OSError, ValueError, TypeError, RecursionError):
        return "KEEP_HOLD_UNVERIFIED"


def execute_marker(decision, *, configured_root, now, ttl_seconds=300):
    """Opt-in, create-only local executor. No writes for KEEP_HOLD/NO_ACTION.

    Returns a fixed outcome string. Existing markers are never renewed or cleared.
    now is explicit UTC Unix seconds; ttl_seconds is bounded to 30..3600 seconds.
    This validates a Decision contract, not external paper-mode truth. Callers
    remain responsible for fresh independent mode verification before invocation.
    """
    if not isinstance(decision, Decision):
        raise ValueError("Decision required")
    if decision.action not in (HOLD_NEW_ENTRIES, KEEP_HOLD, NO_ACTION):
        raise ValueError("unsupported action")
    if decision.action != HOLD_NEW_ENTRIES:
        return "NO_WRITE"
    if (decision.paper_mode_verified is not True or decision.current_entry_stop_ownership != "NONE"
            or type(decision.consecutive_failures) is not int or not 2 <= decision.consecutive_failures <= MAX_FAILURES
            or decision.reason != "consecutive_verified_failures"):
        raise ValueError("unverified hold decision")
    if not _finite(now) or now < 0 or not _finite(ttl_seconds) or not 30 <= ttl_seconds <= 3600:
        raise ValueError("finite nonnegative time and TTL 30..3600 required")
    if not _finite(now + ttl_seconds) or now + ttl_seconds <= now:
        raise ValueError("unrepresentable expiry")
    root = Path(configured_root)
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise ValueError("existing absolute root without symlink components required")
    path = root / MARKER_NAME
    existing = _existing_marker_state(path, now)
    if existing is not None:
        return existing
    marker = {"schema_version": 1, "owner": OWNER, "action": HOLD_NEW_ENTRIES,
              "scope": "new_entries_only", "paper_mode_verified": True,
              "created_at": now, "expires_at": now + ttl_seconds,
              "expiry_policy": "keep_hold_until_verified_operator_or_recovery_review",
              "consecutive_failures": decision.consecutive_failures}
    data = (json.dumps(marker, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    if len(data) > MAX_MARKER_BYTES:
        raise ValueError("marker exceeds bound")
    fd, temporary = tempfile.mkstemp(prefix=".watchdog-entry-hold-", dir=root)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            _publish_create_only(temporary, path)
        except FileExistsError:
            return "KEEP_HOLD_CONCURRENT_MARKER"
        return "HOLD_CREATED"
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
