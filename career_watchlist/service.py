"""Coordinate explicit source revisions, review and bounded single-source runs."""

import json
from collections import OrderedDict
from threading import Lock
from time import monotonic
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from database.recruitment_store import encode, utc_timestamp
from pipeline.collection_http import utc_now
from pipeline.scheduling import as_utc, lock_held, source_lock, source_state
from . import adapter, expanded, fetch, store


def lock_path(path, key):
    """Lock by shared source ID, independent of any watchlist subscriptions."""
    return Path(path).with_suffix(".locks") / f"{key}.lock"


def source(db, key):
    """Read the registered URL alongside its current revision, if configured."""
    return store.required(db, """SELECT s.*,c.adapter_key,c.selectors,c.tested_at,c.approved_at FROM sources s
            LEFT JOIN source_configs c ON c.source_id=s.id AND c.revision=s.revision WHERE s.id=?""", (key,))


def locked(path, key):
    """Acquire the original pipeline's nonblocking source lock."""
    return source_lock(lock_path(path, key))


def validate_configuration(configuration, registered_url):
    """Validate an operator's revision before storing or previewing it."""
    configuration.compiled()
    configuration.compiled_details()
    if configuration.listing_url:
        target = fetch.https_url(configuration.listing_url)
        if urlsplit(target).netloc != urlsplit(registered_url).netloc:
            raise ValueError("Register a separate official source to collect from another origin.")
        configuration = configuration.model_copy(update={"listing_url": target})
    return configuration


def configure(path, key, configuration, at=None):
    """Save a new revision; its own test and approval are required."""
    with locked(path, key) as acquired, store.connect(path) as db:
        if not acquired:
            raise ValueError("A source action is already running.")
        item = source(db, key)
        if not item["inspection"] or json.loads(item["inspection"])["category"] == "restricted":
            raise ValueError("Complete a permitted inspection before saving selectors.")
        configuration = validate_configuration(configuration, item["url"])
        config = encode(configuration.model_dump())
        if config == item["selectors"] and item["state"] != "needs_review":
            raise ValueError("These selectors are already saved for this revision.")
        revision = db.execute("SELECT COALESCE(MAX(revision),0)+1 FROM source_configs WHERE source_id=?", (key,)).fetchone()[0]
        db.execute("INSERT INTO source_configs(source_id,revision,selectors,created_at) VALUES(?,?,?,?)",
                   (key, revision, config, at or utc_timestamp(utc_now())))
        db.execute("UPDATE sources SET revision=?, state='configured' WHERE id=?", (revision, key))
        db.execute("UPDATE vacancies SET misses=0 WHERE source_id=?", (key,))
    return {"revision": revision}


def change_state(path, key, action):
    """Require explicit approval and a separate enable action; preserve past approvals."""
    with locked(path, key) as acquired, store.connect(path) as db:
        if not acquired:
            raise ValueError("A source action is already running.")
        item = source(db, key)
        if action == "approve" and item["state"] == "tested":
            db.execute("UPDATE source_configs SET approved_at=? WHERE source_id=? AND revision=?",
                       (utc_timestamp(utc_now()), key, item["revision"]))
            state = "approved"
        elif action == "enable" and item["state"] in {"approved", "paused"} and item["approved_at"] and item["rights_confirmed"]:
            state = "enabled"
        elif action == "restore":
            last = db.execute("""SELECT MAX(revision) FROM source_configs
                              WHERE source_id=? AND approved_at IS NOT NULL AND revision<>?""",
                              (key, item["revision"] or 0)).fetchone()[0]
            if not last:
                raise ValueError("There is no earlier approved configuration to restore.")
            db.execute("UPDATE sources SET revision=?,state='approved' WHERE id=?", (last, key))
            db.execute("UPDATE vacancies SET misses=0 WHERE source_id=?", (key,))
            return {"state": "approved", "revision": last}
        elif action == "pause" and item["state"] in {"enabled", "approved"}:
            state = "paused"
        else:
            raise ValueError("This action is unavailable in the current source state.")
        db.execute("UPDATE sources SET state=? WHERE id=?", (state, key))
    return {"state": state}


def due_state(db, path, item, now):
    """Feed persisted runs to the existing pipeline scheduler for a read-only due report."""
    key = item["id"]
    runs = []
    for run in db.execute("SELECT * FROM source_runs WHERE source_id=? AND mode='collection' ORDER BY id", (key,)):
        runs.append({"source_key": str(key), "mode": "live", "status": run["status"], "started_at_utc": run["started_at"],
                     "finished_at_utc": run["finished_at"], "errors": []})
    return source_state({"source_key": str(key), "enabled": item["state"] == "enabled",
                         "collection_interval_hours": item["interval_hours"], "timezone": "UTC"},
                        runs, now, locked=lock_held(lock_path(path, key)))


DETAIL_CACHE = OrderedDict()
DETAIL_CACHE_LOCK = Lock()


def cached_detail(url, timeout=12):
    """Reuse fresh details briefly and conditionally revalidate expired entries."""
    with DETAIL_CACHE_LOCK:
        previous = DETAIL_CACHE.get(url)
        if previous and monotonic() - previous[0] < 900:
            DETAIL_CACHE.move_to_end(url)
            return previous[1], True
    page = fetch.fetch_page(url, previous=previous[1] if previous else None, timeout=timeout)
    with DETAIL_CACHE_LOCK:
        DETAIL_CACHE[url] = (monotonic(), page)
        DETAIL_CACHE.move_to_end(url)
        if len(DETAIL_CACHE) > 24:
            DETAIL_CACHE.popitem(last=False)
    return page, bool(previous and page.text == previous[1].text)


def execute(path, key, mode, *, confirm=False, fetcher=fetch.fetch_page, fixture=False, clock=utc_now,
            pilot_repeat=False, candidate=None, scheduled_check=None):
    """Run one human-requested action with a shared lock and durable outcome."""
    if candidate is not None and mode != "preview":
        raise ValueError("A draft candidate may only run as a preview.")
    with locked(path, key) as acquired:
        if not acquired:
            raise ValueError("A source action is already running.")
        started = utc_timestamp(clock())
        with store.connect(path) as db:
            item = source(db, key)
            if scheduled_check is not None and not scheduled_check(db, item, started):
                return {"status": "skipped", "message": "Source no longer due or approved.", "vacancies": []}
            if mode == "inspection" and confirm:
                db.execute("UPDATE sources SET rights_confirmed=1 WHERE id=?", (key,))
            elif not item["rights_confirmed"]:
                raise ValueError("Confirm that the official URL and its access terms permit inspection.")
            if mode == "preview" and candidate is None and not item["selectors"]:
                raise ValueError("Save a configuration before previewing a revision under review.")
            if mode == "collection" and item["state"] != "enabled":
                raise ValueError("Approve and enable this source before collecting.")
            if not fixture:
                last = db.execute("SELECT MAX(finished_at) FROM source_runs WHERE source_id=?", (key,)).fetchone()[0]
                if last and as_utc(started) < as_utc(last) + timedelta(seconds=5):
                    raise ValueError("Wait five seconds between requests to this source.")
                if mode == "collection" and scheduled_check is None:
                    # The current process owns the lock; only timing matters here.
                    timing = due_state(db, path, item, started)
                    if pilot_repeat:
                        prior = db.execute("""SELECT status,vacancy_count FROM source_runs WHERE source_id=?
                              AND revision=? AND mode='collection' ORDER BY id""", (key, item["revision"])).fetchall()
                        if (len(prior) != 1 or prior[0]["status"] not in {"succeeded", "partial"}
                                or not prior[0]["vacancy_count"]):
                            raise ValueError("Pilot repeat requires exactly one prior usable collection for this revision.")
                    elif timing["next_eligible_at_utc"] and as_utc(started) < as_utc(timing["next_eligible_at_utc"]):
                        raise ValueError("This source is next eligible at " + timing["next_eligible_at_utc"] + ".")
            detail_checks = {row["vacancy_key"]: (row["listing_digest"], row["checked_at"]) for row in db.execute(
                """SELECT v.vacancy_key,c.listing_digest,c.checked_at FROM vacancies v
                   JOIN career_detail_checks c ON c.vacancy_id=v.id WHERE v.source_id=?""", (key,))}
            preferences = [json.loads(row[0]) for row in db.execute("""SELECT w.preferences FROM watchlists w
                           JOIN watchlist_subscriptions m ON m.watchlist_id=w.id
                           WHERE m.organisation_id=? AND w.owner=?""", (item["organisation_id"], store.OWNER))]
        configuration = None
        if candidate is not None:
            configuration = validate_configuration(candidate, item["url"])
        elif mode != "inspection":
            configuration = adapter.Selectors.model_validate_json(item["selectors"])
        timeout = configuration.request_timeout if configuration else 12
        inspection = None
        detail_reuses = 0

        def read_page(url):
            """Apply the revision's capped request timeout to real collection."""
            return fetcher(url, timeout=timeout) if fetcher is fetch.fetch_page else fetcher(url)

        def detail_priority(vacancy):
            """Prefer roles of interest across subscribed local watchlists."""
            return max((store.match(vacancy, profile)[0] for profile in preferences), default=0)

        def detail_needed(vacancy, digest):
            """Revalidate a changed listing or a detail check older than seven days."""
            previous = detail_checks.get(vacancy["key"])
            return (scheduled_check is None or previous is None or previous[0] != digest
                    or as_utc(started) - as_utc(previous[1]) >= timedelta(days=7))

        def detail_page(url):
            """Reuse a recent live detail response for the explicit repeat only."""
            nonlocal detail_reuses
            if fixture or mode == "preview" or fetcher is not fetch.fetch_page:
                return read_page(url)
            page, reused = cached_detail(url, timeout)
            detail_reuses += int(reused)
            return page

        try:
            page = read_page((configuration.listing_url if configuration else None) or item["url"])
            if mode == "inspection":
                inspection = adapter.inspect(page)
                result = {"status": "failed" if inspection["category"] == "restricted" else "succeeded",
                          "vacancies": [], "message": inspection["category"].replace("_", " ")}
            else:
                result = expanded.run(page, configuration, read_page, detail_page, detail_priority=detail_priority,
                                      detail_needed=detail_needed)
        except fetch.CollectionFailure as error:
            result = {"status": "failed", "vacancies": [], "message": str(error), "category": error.kind}
            if mode == "inspection":
                inspection = {"category": error.kind, "url": item["url"], "message": str(error)}
        if mode == "preview":
            result["ready_for_approval"] = bool(result["vacancies"] or result.get("confirmed_empty"))
        finished = utc_timestamp(clock())
        with store.connect(path) as db:
            cursor = db.execute("""INSERT INTO source_runs(source_id,revision,mode,started_at,finished_at,status,message,vacancy_count)
                                  VALUES(?,?,?,?,?,?,?,?)""",
                                (key, None if candidate is not None else item["revision"], mode, started, finished, result["status"], result["message"],
                                 len(result["vacancies"])))
            db.execute("INSERT INTO source_run_metrics VALUES(?,?,?,?,?)",
                       (cursor.lastrowid, result.get("listings_observed", 0), result.get("pages", 0), result.get("details", 0), detail_reuses))
            coverage = {field: result.get(field) for field in ("pages_requested", "unique_vacancies",
                "duplicate_listings", "pagination_remaining", "confirmed_empty", "ready_for_approval")
                if field in result}
            if coverage:
                db.execute("INSERT INTO source_run_coverage VALUES(?,?)", (cursor.lastrowid, encode(coverage)))
            if mode == "inspection":
                usable = inspection["category"] in {"supported", "configuration_required", "unknown_structure", "unsupported"}
                state = "inspected" if item["state"] == "registered" and usable else item["state"]
                if inspection["category"] == "restricted" and item["state"] in {"enabled", "approved"}:
                    state = "needs_review"
                db.execute("UPDATE sources SET inspection=?,state=? WHERE id=?", (encode(inspection), state, key))
                result["inspection"] = inspection
            elif mode == "preview" and candidate is None and result["ready_for_approval"]:
                if item["approved_at"]:
                    # A degraded approved revision needs a fresh configuration revision.
                    result["message"] += " The approved revision was preserved."
                else:
                    db.execute("UPDATE source_configs SET tested_at=? WHERE source_id=? AND revision=?",
                               (finished, key, item["revision"]))
                    db.execute("UPDATE sources SET state='tested' WHERE id=?", (key,))
            elif mode == "preview" and candidate is None and not item["approved_at"]:
                db.execute("UPDATE source_configs SET tested_at=NULL WHERE source_id=? AND revision=?", (key, item["revision"]))
                db.execute("UPDATE sources SET state='configured' WHERE id=?", (key,))
            elif mode == "collection":
                if result["status"] != "failed":
                    result["counts"] = store.save_vacancies(db, key, cursor.lastrowid, finished, result)
                    for vacancy_key, digest in result.get("detail_checks", {}).items():
                        db.execute("""INSERT INTO career_detail_checks
                                      SELECT id,?,? FROM vacancies WHERE source_id=? AND vacancy_key=?
                                      ON CONFLICT(vacancy_id) DO UPDATE SET listing_digest=excluded.listing_digest,
                                      checked_at=excluded.checked_at""", (digest, finished, key, vacancy_key))
                    db.execute("UPDATE source_runs SET status=?,message=? WHERE id=?",
                               (result["status"], result["message"], cursor.lastrowid))
                if result.get("category") in {"restricted", "unknown_structure", "unsupported"}:
                    db.execute("UPDATE sources SET state='needs_review' WHERE id=?", (key,))
        result["run_id"] = cursor.lastrowid
        result["fixture"] = fixture
        result["detail_reuses"] = detail_reuses
        return result
