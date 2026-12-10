"""Read recruitment data and calculate dashboard and archive results."""

import csv
from collections import Counter
from contextlib import closing
from functools import lru_cache
from urllib.parse import urlsplit

from assistant_rag.index import index_stats, open_index
from database.query_recruitment import query
from personalisation.opportunities import connect_read_only, list_reviewed_jobs, slot_value
from pipeline.scheduling import read_runs, source_state
from pipeline.source_registry import load_sources
from pipeline.ssc_snapshot import DATA_ROOT

STATES = ("open", "upcoming", "closed", "cancelled", "unknown")


def safe_url(value):
    """Expose only conventional external HTTP(S) URLs without credentials."""
    if not isinstance(value, str) or any(char.isspace() or char == "\\" for char in value):
        return None
    try:
        url = urlsplit(value)
        return value if url.scheme in {"https", "http"} and url.hostname and not url.username and not url.password else None
    except ValueError:
        return None


def card(job):
    """Return the reviewed public summary and preserve stable post identity."""
    value = {key: job.get(key) for key in ("job_id", "post_key", "source_key", "source_listing_key", "title",
        "organisation", "government_type", "state", "department", "application_status", "deadline",
        "deadline_utc", "application_timezone", "application_url", "official_notice_url")}
    for field in ("application_url", "official_notice_url"):
        value[field] = safe_url(value[field])
    return value


def browse(jobs, filters):
    """Apply the same filters that drive the result count and cards."""
    rows = []
    for job in jobs:
        if any(filters.get(key) and filters[key] != (job.get(field) or "")
               for key, field in (("source", "source_key"), ("status", "application_status"),
                                  ("government", "government_type"), ("state", "state"),
                                  ("department", "department"))):
            continue
        title = " ".join((job["title"], job["post_key"], job["source_listing_key"]))
        if filters.get("q", "").casefold() not in title.casefold():
            continue
        education = slot_value(job["fact_slots"], "education")
        if filters.get("qualification", "").casefold() not in str(education or "").casefold():
            continue
        if filters.get("deadline") and (not job["deadline"] or job["deadline"][:10] > filters["deadline"]):
            continue
        rows.append(card(job))
    return {"count": len(rows), "jobs": rows}


def details(job, database, at):
    """Preserve per-field review status and source evidence."""
    with closing(connect_read_only(database)) as db:
        history = query(db, "history", notification=job["notification_key"], post=job["post_key"])
    slots = {}
    for row in history:
        if row["review_status"] == "verified" and row["selected_at_utc"] and row["selected_at_utc"] <= at:
            slots.setdefault((row["field_code"], row["scope_key"]), {})[row["fact_id"]] = row
    versions = [row for group in slots.values() if len({str(row["value"]) for row in group.values()}) > 1
                for row in group.values()]
    return {**card(job), "facts": [{key: row[key] for key in (
        "field_code", "scope_key", "availability", "value", "inherited", "evidence")}
        for row in job["fact_slots"].values()], "history": versions}


@lru_cache(maxsize=1)
def historical_notices():
    """Read the archived catalogue without converting notices into jobs."""
    with (DATA_ROOT / "ssc_notice_catalogue.csv").open(encoding="utf-8", newline="") as file:
        listings = list(csv.DictReader(file))
    urls = {}
    with (DATA_ROOT / "ssc_pdf_catalogue.csv").open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            if safe_url(row["pdf_url"]):
                urls.setdefault(row["notice_id"], row["pdf_url"])
    return [dict(title=row["headline"], source_url=urls.get(row["notice_id"]),
                 document_type=row["document_type_rule_based"], observed_date=row["notice_created_at"][:10])
            for row in listings]


def archive(source, text, database):
    """Return source documents separately from reviewed job results."""
    rows = []
    if source in ("", "ssc"):
        try:
            rows += historical_notices()
        except FileNotFoundError:
            # A small approved demo can omit the legacy archive catalogues.
            pass
    if source in ("", "tnpsc"):
        with closing(connect_read_only(database)) as db:
            records = db.execute("""SELECT DISTINCT o.observed_title,l.source_listing_key,a.observed_url
                FROM source_listings l JOIN recruitment_sources s USING(source_id)
                JOIN listing_observations o USING(listing_id) JOIN source_attachments a USING(observation_id)
                WHERE s.source_key=? ORDER BY l.source_listing_key DESC""", ("tnpsc",)).fetchall()
        rows += [dict(title=row[0], source_url=safe_url(row[2]), document_type="observed attachment",
                      observed_date=None) for row in records]
    return [row for row in rows if text.casefold() in row["title"].casefold()][:60]


def analytics(database, at, jobs):
    """Count reviewed units, coverage and operational history independently."""
    with closing(connect_read_only(database)) as db:
        sources = query(db, "organisations")
        notices = query(db, "notifications")
        drafts = db.execute("SELECT count(*) FROM recruitment_facts WHERE review_status='unverified'").fetchone()[0]
        pending = db.execute("""SELECT count(*) FROM source_attachments
            WHERE json_array_length(json_extract(raw_metadata_json,'$.pending_review'))>0""").fetchone()[0]
    status = Counter(job["application_status"] for job in jobs)
    runs = read_runs(DATA_ROOT / "pipeline" / "runs")
    freshness = []
    for key in (row["source_key"] for row in sources):
        # Exclude offline replays from operational collection freshness.
        live = [run for run in runs if run["source_key"] == key and run["mode"] == "live"]
        state = source_state(load_sources()[key], live, at)
        failure = next((run for run in reversed(live) if run.get("errors")), None)
        freshness.append({"source": key, "schedule": state["reason"],
                          "last_attempt": state.get("last_attempt_at_utc"),
                          "last_success": state.get("last_successful_collection_at_utc"),
                          "recent_errors": [item.get("code") or item.get("stage") or "collection error"
                                            for item in failure.get("errors", [])][:3] if failure else []})
    deadlines = sorted((card(job) for job in jobs if job["application_status"] in {"open", "upcoming"}
                        and job["deadline_utc"]), key=lambda job: (job["deadline_utc"], job["post_key"]))
    return {"sources": sources, "reviewed_notices": len({row["notification_key"] for row in notices}),
            "reviewed_posts": len(jobs), "status": {key: status[key] for key in STATES},
            "by_organisation": dict(Counter(job["organisation"] for job in jobs)),
            "by_government": dict(Counter(job["government_type"] for job in jobs)),
            "by_department": dict(Counter(job["department"] or "Unrecorded" for job in jobs)),
            "draft_assertions": drafts, "pending_attachments": pending, "deadlines": deadlines[:8],
            "freshness": freshness, "as_of": at}


def index_health():
    """Summarize the active bounded index while leaving jobs usable if it is unavailable."""
    try:
        return index_stats(open_index())
    except (OSError, ValueError, RuntimeError):
        return None


def effective_amendments(database, at):
    """Find already selected, effective amendments with verified parent links."""
    with closing(connect_read_only(database)) as db:
        rows = db.execute("""SELECT DISTINCT n.notification_key, p.post_key, r.recruitment_document_id, a.observed_url
            FROM recruitment_documents r JOIN recruitment_notifications n USING(notification_id)
            JOIN source_attachments a USING(attachment_id)
            JOIN recruitment_facts f ON f.recruitment_document_id=r.recruitment_document_id
            JOIN fact_selections z USING(fact_id)
            LEFT JOIN advertised_posts p ON p.post_id=f.post_id
            WHERE r.link_status='verified' AND r.amends_document_id IS NOT NULL AND f.review_status='verified'
              AND z.selected_at_utc<=? AND z.effective_at_utc<=?""", (at, at)).fetchall()
    return [(row[0],row[1],str(row[2]),safe_url(row[3])) for row in rows]
