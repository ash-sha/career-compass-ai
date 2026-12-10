"""Compute source due times and coordinate on-disk per-source locks.

Inputs are the registry and previous pipeline summaries. Time is supplied by
the caller so tests use a fake clock. Locks use POSIX flock on the local host.
"""

import fcntl  # Kernel locks are released when a process exits, even after a crash.
import json
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

FAILURE_DELAY = timedelta(hours=1)


def as_utc(value):
    """Parse an aware timestamp or datetime into a common comparison timezone."""
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if stamp.utcoffset() is None:
        raise ValueError("Scheduling timestamps must include a timezone")
    return stamp.astimezone(timezone.utc)


def preferred_after(instant, source):
    """Move eligibility to the next preferred local wall-clock slot, if configured."""
    preference = source.get("preferred_local_time")
    if not preference:
        return instant
    zone = ZoneInfo(source["timezone"])
    local = instant.astimezone(zone)
    slot = datetime.combine(local.date(), time.fromisoformat(preference), tzinfo=zone)
    if slot.astimezone(timezone.utc) < instant:
        slot += timedelta(days=1)
    # A DST gap normalizes forward on conversion. The first occurrence is used for a fold.
    return slot.astimezone(timezone.utc)


def source_state(source, runs, now, *, locked=False, supported=True):
    """Compute retry timing and public state without mutating configuration or logs."""
    now = as_utc(now)
    relevant = [run for run in runs if run["source_key"] == source["source_key"]]
    recent = relevant[-1] if relevant else None
    succeeded = next((run for run in reversed(relevant) if run["status"] == "succeeded"), None)
    collection_ok = next((run for run in reversed(relevant) if run.get("collection_status") == "succeeded"
                          and not run.get("collection_replayed")), None)
    # Offline demonstrations do not postpone live scheduling.
    live = [run for run in relevant if run["mode"] == "live"]
    last_live = live[-1] if live else None
    successful_live = next((run for run in reversed(live) if run["status"] == "succeeded"), None)
    interval = source["collection_interval_hours"]
    next_eligible = None
    reason = "due"
    if not source["enabled"]:
        reason = "disabled"
    elif not supported:
        reason = "no_adapter"
    elif interval is None:
        reason = "manual_only"
    else:
        zone = ZoneInfo(source["timezone"])
        basis = as_utc(last_live["started_at_utc"]) if last_live else now
        start_of_day = datetime.combine(basis.astimezone(zone).date(), time.min, tzinfo=zone)
        if successful_live and source.get("preferred_local_time"):
            # Anchor a preferred schedule to the previous successful local day.
            # A job finishing a minute after the slot must not lose the next day.
            last_day = as_utc(successful_live["started_at_utc"]).astimezone(zone).date()
            eligible_day = last_day + timedelta(days=interval // 24)
            regular = preferred_after(as_utc(datetime.combine(eligible_day, time.min, tzinfo=zone)), source)
        elif successful_live:
            regular = as_utc(successful_live["finished_at_utc"]) + timedelta(hours=interval)
        elif source.get("preferred_local_time"):
            regular = preferred_after(as_utc(start_of_day), source)
        else:
            regular = now
        if last_live and last_live["status"] != "succeeded":
            # A retry only waits the fixed backoff. It does not wait another preferred daily window.
            retry = as_utc(last_live.get("finished_at_utc") or last_live["started_at_utc"]) + timedelta(hours=source.get("retry_hours", FAILURE_DELAY.total_seconds() / 3600))
            regular = max(regular, retry)
        next_eligible = regular.isoformat()
        if now < regular:
            reason = "not_due"
    if locked:
        reason = "running"
    status = recent["status"] if recent else "never_run"
    if locked:
        status = "running"
    elif status == "running":
        status = "interrupted"  # No live lock still owns the unfinished summary.
    error_run = next((run for run in reversed(relevant) if run.get("errors")), None)
    recent_failures = sum(
        run["status"] in {"failed", "partial", "interrupted"} or
        (run["status"] == "running" and (run is not recent or not locked))
        for run in relevant[-10:]
    )
    return {
        "source_key": source["source_key"], "enabled": source["enabled"], "interval_hours": interval,
        "timezone": source["timezone"], "preferred_local_time": source.get("preferred_local_time"),
        "due": reason == "due", "reason": reason, "next_eligible_at_utc": next_eligible,
        "status": status, "locked": locked, "last_attempt_at_utc": recent["started_at_utc"] if recent else None,
        "last_success_at_utc": succeeded["finished_at_utc"] if succeeded else None,
        "last_successful_collection_at_utc": collection_ok.get("collection_finished_at_utc") if collection_ok else None,
        "recent_failures": recent_failures, "last_error": error_run["errors"][-1] if error_run else None,
        "last_duration_seconds": recent.get("duration_seconds") if recent else None,
    }


def read_runs(directory):
    """Read complete or running pipeline summaries without ever creating files."""
    runs = [json.loads(path.read_text(encoding="utf-8")) for path in Path(directory).glob("*.json")]
    return sorted(runs, key=lambda run: (run["started_at_utc"], run["run_id"]))


@contextmanager
def source_lock(path):
    """Acquire a nonblocking exclusive lock for one source across processes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the lock file in place. Deleting it could give two processes different inodes.
    with path.open("a+b") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(file, fcntl.LOCK_UN)


def lock_held(path):
    """Probe an existing lock without writing files, including during dry runs."""
    try:
        with Path(path).open("rb") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(file, fcntl.LOCK_UN)
    except FileNotFoundError:
        return False
    return False
