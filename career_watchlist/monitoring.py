"""Dispatch explicitly opted-in sources through the existing scheduling and collection paths."""

import json
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from urllib.error import URLError

from pydantic import BaseModel, ConfigDict, Field

from database.recruitment_store import encode, utc_timestamp
from pipeline import run_pipeline
from pipeline.collection_http import utc_now
from pipeline.scheduling import as_utc, lock_held, read_runs, source_lock, source_state
from pipeline.source_registry import load_sources

from . import fetch, notifications, reference, semantic, service, store


class Schedule(BaseModel):
    """Opt-in is separate from manual source approval."""

    model_config = ConfigDict(extra="forbid")
    active: bool = False
    interval_hours: int = 24
    retry_hours: int = Field(6, ge=1, le=72)
    max_failures: int = Field(3, ge=1, le=5)
    allow_partial: bool = False
    initial_check: bool = False
    confirm_terms: bool = False


def worker_lock(path):
    """One foreground worker or one-shot across callers using the same workspace."""
    return Path(path).with_suffix(".locks") / "scheduler.lock"


def candidates(db):
    """Normalize approved employer, reviewed government registry and official reference sources."""
    sources = []
    for row in db.execute("""SELECT s.*,c.approved_at,o.name,o.country FROM sources s JOIN organisations o
                           ON o.id=s.organisation_id LEFT JOIN source_configs c ON c.source_id=s.id AND c.revision=s.revision"""):
        sources.append({"kind": "employer", "key": str(row["id"]), "name": row["name"], "url": row["url"],
                        "revision": str(row["revision"]), "approved": bool(row["approved_at"] and row["rights_confirmed"]),
                        "supported": bool(row["approved_at"]), "paused": row["state"] != "enabled",
                        "interval": row["interval_hours"], "timezone": {"GB": "Europe/London", "IN": "Asia/Kolkata"}.get(row["country"], "UTC")})
    for key, config in load_sources().items():
        sources.append({"kind": "government", "key": key, "name": config["publisher_name"], "url": config["listing_url"],
                        "revision": sha256(encode(config).encode()).hexdigest(),
                        "approved": config["verification_status"] == "official_urls_verified",
                        "supported": config["adapter_key"] in run_pipeline.LIVE_ADAPTERS,
                        "paused": not config["enabled"], "interval": config["collection_interval_hours"] or 24,
                        "timezone": config["timezone"], "government_config": config})
    sources.append({"kind": "reference", "key": "ukri", "name": "Official UKRI references", "url": reference.SOURCES["hosts"],
                    "revision": "official-ukri-v1", "approved": True, "supported": True, "paused": False,
                    "interval": 168, "timezone": "Europe/London"})
    return sources


def configure(path, kind, key, config):
    """Record explicit opt-in against the current revision; old data is untouched."""
    with store.connect(path) as db:
        source = next((item for item in candidates(db) if (item["kind"], item["key"]) == (kind, str(key))), None)
        if source is None:
            raise KeyError("Monitoring source was not found.")
        if config.interval_hours not in ({168} if kind == "reference" else {24, 48, 72, 168}):
            raise ValueError("Use 24, 48 or 72 hours or a weekly interval. UKRI refresh is weekly.")
        if config.active:
            if not (source["approved"] and source["supported"] and not source["paused"]):
                raise ValueError("Approve and enable a working source before opting in.")
            if not config.confirm_terms:
                raise ValueError("Confirm that periodic access is allowed for this source.")
            if kind == "employer":
                coverage = db.execute("""SELECT status FROM source_runs WHERE source_id=? AND revision=?
                     AND mode IN ('preview','collection') AND status IN ('succeeded','partial')
                     ORDER BY id DESC LIMIT 1""", (int(key), int(source["revision"]))).fetchone()
                if not coverage:
                    raise ValueError("Run a usable approved preview before opting in.")
                if coverage["status"] == "partial" and not config.allow_partial:
                    raise ValueError("Acknowledge incomplete coverage to monitor this source.")
        db.execute("""INSERT INTO monitor_sources VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(kind,source_key) DO UPDATE SET active=excluded.active, revision=excluded.revision,
                   interval_hours=excluded.interval_hours,retry_hours=excluded.retry_hours,max_failures=excluded.max_failures,
                   allow_partial=excluded.allow_partial,initial_check=excluded.initial_check""",
                   (kind, str(key), config.active, source["revision"], config.interval_hours, config.retry_hours,
                    config.max_failures, config.allow_partial, config.initial_check))
        notifications.initialise(db)
    return {"kind": kind, "key": str(key), "active": config.active}


def runs_for(db, source, *, exclude_id=None):
    """Combine scheduled attempts and known manual history without double-counting persistence."""
    kind, key = source["kind"], source["key"]
    attempts = [dict(row) for row in db.execute("""SELECT * FROM monitor_attempts WHERE kind=? AND source_key=?
                         AND status<>'skipped' ORDER BY id""", (kind, key)) if row["id"] != exclude_id]
    actual = []
    if kind == "employer":
        actual = [dict(row) for row in db.execute("""SELECT started_at AS started,finished_at AS finished,status,message
                                  FROM source_runs WHERE source_id=? AND mode='collection' ORDER BY id""", (int(key),))]
    elif kind == "government":
        actual = [{"started": row["started_at_utc"], "finished": row.get("finished_at_utc"), "status": row["status"],
                   "message": str(row.get("errors", ""))[:300]} for row in read_runs(run_pipeline.STATE_ROOT / "runs")
                  if row["source_key"] == key and row["mode"] == "live"]
    combined = {row["started"]: row for row in actual}
    for attempt in attempts:
        payload = json.loads(attempt["payload"])
        if kind == "employer" and payload.get("run_id"):
            continue  # The committed source run already represents this execution.
        if kind == "government" and payload.get("run_id"):
            continue  # The existing government manifest is authoritative.
        combined[attempt["started"]] = {**attempt, "message": payload.get("message")}
    return sorted(combined.values(), key=lambda row: row["started"]), attempts


def state(db, path, source, now, *, exclude_id=None, owned=False):
    """Calculate health and eligibility with the existing due-time engine."""
    kind, key = source["kind"], source["key"]
    db_row = db.execute("SELECT * FROM monitor_sources WHERE kind=? AND source_key=?", (kind, key)).fetchone()
    opt = dict(db_row) if db_row else None
    approved = source["approved"] and source["supported"] and not source["paused"]
    active = bool(opt and opt["active"] and opt["revision"] == source["revision"] and approved)
    runs, attempts = runs_for(db, source, exclude_id=exclude_id)
    # The global scheduler lock recovers abandoned attempts before dispatch.
    scheduled_running = any(row["status"] == "running" for row in attempts)
    lock = not owned and (lock_held(service.lock_path(path, key)) if kind == "employer" else False)
    lock |= not owned and scheduled_running and lock_held(worker_lock(path))
    failures = 0
    for row in reversed(runs):
        if row["status"] in {"succeeded", "partial"}:
            break
        if row["status"] in {"failed", "interrupted", "running"}:
            failures += 1
    permitted_partial = bool(opt and opt["allow_partial"]) or kind != "employer"
    rollout = bool(opt and opt["initial_check"] and not attempts and runs and
                   as_utc(now) - as_utc(runs[-1]["finished"] or runs[-1]["started"]) >= timedelta(hours=1)
                   and runs[-1]["status"] in {"succeeded", "partial"})
    history = [] if rollout else [
        {"source_key": key, "started_at_utc": row["started"], "finished_at_utc": row["finished"], "mode": "live",
         "status": "succeeded" if row["status"] == "partial" and permitted_partial else row["status"],
         "errors": [row["message"]] if row.get("message") and row["status"] not in {"succeeded", "partial"} else []}
        for row in runs
    ]
    timing = source_state({"source_key": key, "enabled": active,
                           "collection_interval_hours": opt["interval_hours"] if opt else None,
                           "timezone": source["timezone"], "retry_hours": opt["retry_hours"] if opt else 6},
                          history, now, locked=lock, supported=source["supported"])
    reason = timing["reason"]
    if not lock:
        if not opt or not opt["active"]:
            reason = "manual_only"
        elif opt["revision"] != source["revision"]:
            reason = "revision_review"
        elif not approved:
            reason = "paused_or_review"
        elif failures >= opt["max_failures"]:
            reason = "failure_limit"
        elif runs and runs[-1]["status"] == "partial" and not permitted_partial:
            reason = "partial_review"
    last = runs[-1] if runs else {}
    last_complete = next((row["finished"] for row in reversed(runs) if row["status"] == "succeeded"), None)
    report = {**timing, **{k: source[k] for k in ("kind", "key", "name", "url", "timezone", "supported", "approved")},
              "due": reason == "due", "reason": reason, "last_attempt_at_utc": last.get("started"),
              "last_success_at_utc": last_complete, "status": "running" if lock else last.get("status", "never_run"),
              "last_error": last.get("message") if last.get("status") != "succeeded" else None,
              "opted_in": bool(opt and opt["active"]), "settings": opt,
              "attempts": len(runs), "consecutive_failures": failures,
              "complete_count": sum(row["status"] == "succeeded" for row in runs),
              "partial_count": sum(row["status"] == "partial" for row in runs)}
    if reason not in {"due", "not_due", "running"}:
        report["next_eligible_at_utc"] = None
    return report


def plan(db, path, now):
    """Return bounded scheduler decisions without network requests."""
    return [state(db, path, item, now) for item in candidates(db)]


def refresh_reference(path, getter=fetch.fetch_page):
    """Fetch and validate the three configured GOV.UK snapshots as one atomic batch."""
    snapshots = {kind: getter(url).text for kind, url in reference.SOURCES.items()}
    with store.connect(path) as db:
        return [reference.import_snapshot(db, kind, html) for kind, html in snapshots.items()]


MODEL_RETRY = {}


def embedding_due(db, key):
    """Detect preference or document changes without sending text to the model."""
    preferences = json.loads(store.watchlist(db, key)["preferences"])
    query_text = semantic.query_text(preferences)
    if not query_text:
        return False
    vectors = semantic.current_vector(db, "watchlist", key, query_text)
    vacancies = store.vacancy_rows(db, key)
    return bool(vacancies and (not vectors or any(
        not semantic.current_vector(db, "vacancy", job["id"], semantic.vacancy_text(job), digest=vectors[0])
        for job in vacancies)))


def run_tick(path, *, clock=utc_now, fetcher=fetch.fetch_page, embedding=store.refresh_semantics,
             take_lock=True, stop=lambda: False):
    """Run at most three due sources, recover interruption, and generate local intelligence."""
    if take_lock:
        with source_lock(worker_lock(path)) as acquired:
            if not acquired:
                return {"status": "busy", "runs": []}
            return run_tick(path, clock=clock, fetcher=fetcher, embedding=embedding, take_lock=False, stop=stop)
    now = utc_timestamp(clock())
    with store.connect(path) as db:
        db.execute("""UPDATE monitor_attempts SET status='interrupted',finished=?,payload=?
                      WHERE status='running'""", (now, encode({"message": "Previous scheduler stopped before recording completion."})))
        notifications.initialise(db)
        source_map = {(item["kind"], item["key"]): item for item in candidates(db)}
        due = [item for item in plan(db, path, now) if item["due"]]
    attempts = []
    for item in sorted(due, key=lambda x: (x["last_attempt_at_utc"] or "", x["key"]))[:3]:
        if stop():
            break
        kind, key = item["kind"], item["key"]
        entry = source_map[(kind, key)]
        with store.connect(path) as db:
            identifier = db.execute("INSERT INTO monitor_attempts VALUES(NULL,?,?,?,NULL,'running','{}')",
                                    (kind, key, utc_timestamp(clock()))).lastrowid
        try:
            if kind == "employer":
                def recheck(db, locked_source, instant):
                    current = {**entry, "revision": str(locked_source["revision"]), "paused": locked_source["state"] != "enabled",
                               "approved": bool(locked_source["approved_at"] and locked_source["rights_confirmed"])}
                    return state(db, path, current, instant, exclude_id=identifier, owned=True)["due"]

                result = service.execute(path, int(key), "collection", fetcher=fetcher, clock=clock, scheduled_check=recheck)
            elif kind == "reference":
                result = {"status": "succeeded", "references": refresh_reference(path, fetcher)}
            else:
                government = {**entry["government_config"], "collection_interval_hours": item["settings"]["interval_hours"],
                              "retry_hours": item["settings"]["retry_hours"]}
                result = run_pipeline.execute_source(government, mode="live", scheduled=True, clock=clock)
            # Keep operational deltas, never embed raw online content in the scheduler log.
            result = {field: result[field] for field in ("status", "run_id", "counts", "message", "category", "pages",
                      "details", "detail_reuses", "pagination_remaining", "references", "reason") if field in result}
        except (OSError, ValueError) as error:
            status = "skipped" if "already running" in str(error) else "failed"
            result = {"status": status, "message": str(error)[:350]}
        stamp = utc_timestamp(clock())
        with store.connect(path) as db:
            db.execute("UPDATE monitor_attempts SET finished=?,status=?,payload=? WHERE id=?",
                       (stamp, result["status"], encode(result), identifier))
            if result["status"] == "failed" and kind == "employer":
                for watched in db.execute("""SELECT DISTINCT w.watchlist_id FROM watchlist_subscriptions w JOIN sources s
                                         ON s.organisation_id=w.organisation_id WHERE s.id=?""", (int(key),)):
                    notifications.notify(db, watched[0], "source_failure", identifier,
                                         f"{item['name']}: {result.get('message', 'collection failed')}", stamp, source_url=item["url"])
        attempts.append({"kind": kind, "key": key, **result})

    embedding_runs = []
    with store.connect(path) as db:
        keys = [row[0] for row in db.execute("SELECT id FROM watchlists WHERE owner=? ORDER BY id", (store.OWNER,))]
    completed = {item["key"] for item in attempts if item["kind"] == "employer"
                 and item["status"] in {"succeeded", "partial"}}
    for key in keys:
        if stop():
            break
        retry_key = (str(Path(path).resolve()), key)
        if retry_key in MODEL_RETRY and as_utc(clock()) < MODEL_RETRY[retry_key]:
            continue
        try:
            with store.connect(path) as db:
                active_sources = {row[0] for row in db.execute("""SELECT m.source_key FROM monitor_sources m
                          JOIN sources s ON CAST(s.id AS TEXT)=m.source_key AND CAST(s.revision AS TEXT)=m.revision
                          JOIN watchlist_subscriptions w ON w.organisation_id=s.organisation_id
                          WHERE w.watchlist_id=? AND m.kind='employer' AND m.active=1 AND s.state='enabled'""", (key,))}
                if (active_sources & completed or active_sources and embedding_due(db, key)) and store.vacancy_rows(db, key):
                    embedding_runs.append({"watchlist_id": key, **embedding(db, key)})
                    MODEL_RETRY.pop(retry_key, None)
        except (ValueError, OSError, URLError):
            MODEL_RETRY[retry_key] = as_utc(clock()) + timedelta(minutes=30)
            embedding_runs.append({"watchlist_id": key, "status": "keyword_fallback"})
    with store.connect(path) as db:
        now = utc_timestamp(clock())
        notifications.reconcile(db, now)
        current = plan(db, path, now)
        for key in keys:
            notifications.digest(db, key, now, current)
    return {"status": "complete", "runs": attempts, "embedding_runs": embedding_runs}
