"""Store local browser capabilities, in-app events and manual tracking privately."""

import hashlib
import json
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from uuid import uuid4

from personalisation.profiles import connect_profiles

SCHEMA = """
CREATE TABLE IF NOT EXISTS local_sessions(
    token_hash TEXT PRIMARY KEY, profile_id TEXT NOT NULL REFERENCES user_profiles ON DELETE CASCADE
) STRICT;
CREATE TABLE IF NOT EXISTS local_tracker(
    profile_id TEXT NOT NULL REFERENCES user_profiles ON DELETE CASCADE,
    job_id TEXT NOT NULL, status TEXT NOT NULL, notes TEXT NOT NULL, date TEXT,
    PRIMARY KEY(profile_id,job_id)
) STRICT;
CREATE TABLE IF NOT EXISTS local_alerts(
    id TEXT PRIMARY KEY, profile_id TEXT NOT NULL REFERENCES user_profiles ON DELETE CASCADE,
    event_key TEXT NOT NULL, payload TEXT NOT NULL, created TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(profile_id,event_key)
) STRICT;
CREATE TABLE IF NOT EXISTS local_alert_baselines(
    profile_id TEXT PRIMARY KEY REFERENCES user_profiles ON DELETE CASCADE, payload TEXT NOT NULL
) STRICT;
"""
TRACK_STATES = ("saved", "planning", "applied", "exam_preparation", "completed", "not_pursuing")


@contextmanager
def workspace(path):
    """Use the existing private database and enable cascading profile deletion."""
    if hasattr(path, "transaction"):
        with path.transaction() as db:
            yield db
        return
    with closing(connect_profiles(path)) as db:
        db.executescript(SCHEMA)
        with db:
            yield db


def token_hash(token):
    """Store only the digest of the browser capability."""
    return hashlib.sha256(token.encode()).hexdigest()


def bound_profile(path, token):
    """Resolve the server-side binding for the current browser cookie."""
    if not token or len(token) != 64 or not path.is_file():
        return None
    with workspace(path) as db:
        row = db.execute("SELECT profile_id FROM local_sessions WHERE token_hash=?", (token_hash(token),)).fetchone()
    return row[0] if row else None


def bind_profile(path, token, profile_id):
    """Persist the binding across browser reloads and local server restarts."""
    with workspace(path) as db:
        db.execute("INSERT INTO local_sessions VALUES (?,?)", (token_hash(token), profile_id))


def save_tracking(path, profile_id, job_id, data):
    """Upsert an explicitly requested personal status."""
    with workspace(path) as db:
        # The quick-save button is idempotent and must not reset a manually tracked status.
        conflict = "DO NOTHING" if data.get("only_if_new") else (
            "DO UPDATE SET status=excluded.status,notes=excluded.notes,date=excluded.date"
        )
        db.execute("INSERT INTO local_tracker VALUES (?,?,?,?,?) ON CONFLICT(profile_id,job_id) " + conflict,
                   (profile_id, job_id, data["status"], data["notes"], data["date"]))


def tracking(path, profile_id):
    """Read manual records for this profile only."""
    with workspace(path) as db:
        return [dict(job_id=j, status=s, notes=n, date=d) for j,s,n,d in db.execute(
            "SELECT job_id,status,notes,date FROM local_tracker WHERE profile_id=? ORDER BY job_id", (profile_id,))]


def refresh_alerts(path, profile_id, jobs, recommendations, at, thresholds=(7, 3, 1), *, amendments=()):
    """Reconcile reviewed changes and active reminders in a single transaction."""
    if not thresholds or any(type(day) is not int or not 1 <= day <= 30 for day in thresholds):
        raise ValueError("Reminder thresholds must be whole days from 1 through 30")
    clock = datetime.fromisoformat(at)
    matches = {item["job_id"]: item["status"] for item in recommendations}
    snapshot = {job["job_id"]: {"status": job["application_status"], "deadline": job["deadline_utc"],
                "match": matches.get(job["job_id"]), "amendments": {
                    doc: url for notice, post, doc, url in amendments
                    if notice == job["notification_key"] and post in {None, job["post_key"]}
                }} for job in jobs}
    with workspace(path) as db:
        if hasattr(path, "transaction"):
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('alerts:' || ?,0))", (profile_id,))
        else:
            db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT payload FROM local_alert_baselines WHERE profile_id=?", (profile_id,)).fetchone()
        previous = json.loads(row[0]) if row else {}
        # Deadline reminders are rebuilt by identity; expired and superseded reminders stay inactive.
        db.execute("UPDATE local_alerts SET active=0 WHERE profile_id=? AND event_key LIKE 'reminder:%'", (profile_id,))

        def add(event, job, discriminator, message, *, source_url=None):
            key = event + ":" + job["job_id"] + ":" + str(discriminator)
            payload = {"kind": event, "job_id": job["job_id"], "title": job["title"], "message": message,
                       "deadline": job["deadline"], "timezone": job["application_timezone"],
                       "source_url": source_url or job["official_notice_url"], "assessment": matches.get(job["job_id"])}
            db.execute("""INSERT INTO local_alerts(id,profile_id,event_key,payload,created)
                VALUES (?,?,?,?,?) ON CONFLICT(profile_id,event_key) DO UPDATE SET active=1,payload=excluded.payload""",
                       (uuid4().hex, profile_id, key, json.dumps(payload), at))

        for job in jobs:
            key = job["job_id"]
            old = previous.get(key)
            current = snapshot[key]
            if row and old is None:
                add("reviewed_post", job, "reviewed", "New reviewed post")
            if row and current["match"] and (not old or not old["match"]):
                add("profile_match", job, current["match"], "New open profile match")
            if old and old["deadline"] and current["deadline"] and old["deadline"] != current["deadline"]:
                event = "deadline_extended" if current["deadline"] > old["deadline"] else "deadline_changed"
                add(event, job, current["deadline"], "Reviewed application deadline changed")
            if row:
                earlier = (old or {}).get("amendments", {})
                for identifier, source_url in current["amendments"].items():
                    if identifier not in earlier:
                        add("amendment", job, identifier, "New reviewed effective amendment", source_url=source_url)
            if old and old["status"] != "cancelled" and current["status"] == "cancelled":
                add("cancelled", job, "cancelled", "Reviewed recruitment cancellation")
            if key in matches and current["status"] == "open" and current["deadline"]:
                remaining = datetime.fromisoformat(current["deadline"]) - clock
                due = [day for day in thresholds if timedelta(0) < remaining <= timedelta(days=day)]
                if due:
                    day = min(due)
                    add("reminder", job, f'{current["deadline"]}:{day}', f"Application closes within {day} day(s)")
        db.execute("""INSERT INTO local_alert_baselines VALUES (?,?) ON CONFLICT(profile_id)
                      DO UPDATE SET payload=excluded.payload""", (profile_id, json.dumps(snapshot)))
    return alerts(path, profile_id)


def alerts(path, profile_id):
    """Return active alerts with a separately computed unread badge."""
    with workspace(path) as db:
        rows = [{"id": key, "read": bool(read), "created": created, **json.loads(payload)}
                for key,read,created,payload in db.execute("""SELECT id,is_read,created,payload FROM local_alerts
                    WHERE profile_id=? AND active=1 ORDER BY created DESC,id""", (profile_id,))]
    return {"notifications": rows, "unread": sum(not row["read"] for row in rows)}


def mark_read(path, profile_id, alert_id):
    """Mark a notification only inside the selected profile."""
    with workspace(path) as db:
        return bool(db.execute("UPDATE local_alerts SET is_read=1 WHERE profile_id=? AND id=?",
                               (profile_id, alert_id)).rowcount)
