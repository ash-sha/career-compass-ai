"""Persist validated recruitment observations and facts in the approved SQLite schema.

The writer accepts the Stage 7 bundle plus explicit Stage 2 reviewed input
through ingest_recruitment.py. It returns stable SQLite IDs and never runs
against an unrecognized database. Callers own the transaction boundary.
"""

import hashlib  # Generate content-based draft assertion identities.
import json  # Store original metadata and normalized typed values.
import sqlite3  # Enforce the approved foreign keys and transactions.
from datetime import datetime, timezone
from pathlib import Path

from pipeline.collection_http import utc_now

SCHEMA = Path(__file__).with_name("proposed_schema.sql")
APPLICATION_ID = 1128481105  # A private SQLite header marker for Career Compass recruitment files.
SCHEMA_VERSION = 1


def connect(path, *, initialize=False):
    """Open the recruitment DB, enabling SQLite foreign keys for this connection."""
    path = Path(path)
    if initialize:
        path.parent.mkdir(parents=True, exist_ok=True)
    # mode=rw refuses to create a missing file for a query.
    db = sqlite3.connect(path if initialize else path.resolve().as_uri() + "?mode=rw", uri=not initialize)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        marker = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if marker == APPLICATION_ID and version == SCHEMA_VERSION:
            return db
        existing = db.execute("SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1").fetchone()
        if not initialize or marker or version or existing:
            raise ValueError("Refusing to use an existing non-recruitment database or unsupported schema version")
        # Initialize DDL as a unit. On a concurrent first open, one initializer wins.
        db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA.read_text(encoding="utf-8")
                         + f"\nPRAGMA application_id = {APPLICATION_ID};\n"
                           f"PRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;")
        return db
    except BaseException:
        db.close()
        raise


def encode(value):
    """Use canonical JSON for comparison and stable draft keys."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def utc_timestamp(value):
    """Store all observation clocks in the schema's fixed-width UTC format."""
    if value is None:
        return None
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError("Collection timestamp must include a timezone offset")
    return timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def stable_key(*parts):
    """Hash structured identifier parts so delimiter collisions cannot change identity."""
    return hashlib.sha256(encode(parts).encode()).hexdigest()


def put(db, table, id_column, identity, values=None, *, preserve=()):
    """Insert a row or return the existing ID after checking its immutable payload.

    Table/column names are internal constants at call sites; values are bound
    parameters. Preserve marks clocks or provenance owned by the first insert.
    """
    payload = {**identity, **(values or {})}
    fields = ", ".join(payload)
    parameters = ", ".join("?" for _ in payload)
    db.execute(
        f"INSERT INTO {table} ({fields}) VALUES ({parameters}) "
        f"ON CONFLICT ({', '.join(identity)}) DO NOTHING", tuple(payload.values())
    )
    where = " AND ".join(f"{field} = ?" for field in identity)
    row = db.execute(f"SELECT * FROM {table} WHERE {where}", tuple(identity.values())).fetchone()
    for key, value in payload.items():
        if key not in preserve and row[key] != value:
            raise ValueError(f"Conflicting replay for {table}.{key}: {identity}")
    return row[id_column]


def register_collection(db, source, collection):
    """Register one completed collection attempt, even when it discovered no documents."""
    source_id = put(db, "recruitment_sources", "source_id", {"source_key": source["source_key"]},
                    {"publisher_name": source["publisher_name"], "listing_url": source["listing_url"]})
    run_id = put(db, "collection_runs", "run_id", {"source_id": source_id, "run_key": collection["run_id"]},
                 {"started_at_utc": utc_timestamp(collection["started_at_utc"]),
                  "finished_at_utc": utc_timestamp(collection["finished_at_utc"]),
                  "outcome": collection["status"]})
    return source_id, run_id


def add_listing(db, source_id, run_id, listing):
    """Persist one observed listing, including listings with no attachments."""
    key = listing.get("listing_id")
    if not key:
        raise ValueError("Cannot persist a listing without a stable source identifier")
    listing_id = put(db, "source_listings", "listing_id",
                     {"source_id": source_id, "source_listing_key": key})
    return put(
        db, "listing_observations", "observation_id", {"run_id": run_id, "listing_id": listing_id},
        {"source_id": source_id, "observed_at_utc": utc_timestamp(listing["collected_at"]),
         "observed_url": listing.get("listing_url"), "observed_title": listing["title"],
         "raw_metadata_json": encode(listing.get("metadata", {}))},
    )


def add_observation(db, source, collection, document, workspace, *, pending_review=None):
    """Register one attachment observation and any validated content reference."""
    source_id, run_id = register_collection(db, source, collection)
    listing = next(row for row in collection["listings"] if row.get("listing_id") == document["listing_id"])
    observation_id = add_listing(db, source_id, run_id, listing)
    attachment = next(row for row in listing["documents"] if row["attachment_id"] == document["attachment_id"])
    downloaded = next(row for row in collection["documents"] if row.get("listing_id") == document["listing_id"]
                      and row.get("attachment_id") == document["attachment_id"])
    content_id, relative_path = None, None
    if document.get("content_sha256"):
        pdf_path = (workspace / document["local_path"]).resolve()
        relative_path = pdf_path.relative_to(workspace.resolve()).as_posix()
        content_id = put(db, "document_contents", "content_id", {"sha256": document["content_sha256"]},
                         {"storage_path": relative_path, "byte_size": pdf_path.stat().st_size,
                          "media_type": "application/pdf", "page_count": document.get("page_count")},
                         preserve={"storage_path", "page_count"})
        # Fill an unknown count when a later processing attempt succeeds. Keep a known count immutable.
        if document.get("page_count") is not None:
            db.execute("UPDATE document_contents SET page_count = ? WHERE content_id = ? AND page_count IS NULL",
                       (document["page_count"], content_id))
            if db.execute("SELECT page_count FROM document_contents WHERE content_id = ?", (content_id,)).fetchone()[0] != document["page_count"]:
                raise ValueError("Conflicting physical page counts for the same PDF bytes")
    raw = attachment.get("metadata") or {}
    historical = raw.get("attachment_row") or {}
    acquired_at = historical.get("downloaded_at_utc") or (
        downloaded.get("processed_at_utc") if downloaded["status"] == "downloaded" else None
    )
    metadata = {"collection": downloaded, "metadata": raw,
                "processing": {"page_artifact_path": document.get("page_artifact_path"),
                               "page_artifact_sha256": document.get("page_artifact_sha256")}}
    if pending_review:
        metadata["pending_review"] = pending_review
    return put(
        db, "source_attachments", "attachment_id", {"observation_id": observation_id,
                                                    "source_attachment_key": document["attachment_id"]},
        {"content_id": content_id, "observed_url": document.get("original_url"),
         "observed_filename": downloaded.get("original_filename"), "observed_local_path": relative_path,
         "retrieved_at_utc": utc_timestamp(acquired_at),
         "raw_metadata_json": encode(metadata)},
        preserve={"raw_metadata_json"},
    )


def add_fact(db, notice_id, post_id, link_id, key, claim, *, select=False, scope_key="main",
             effective_at=None, decision_note="Explicit import of Stage 2 manually reviewed source evidence"):
    """Insert an assertion and exact excerpt, optionally replaying an explicit review decision."""
    observed = utc_now()
    if select and claim["status"] not in {"verified", "ambiguous", "missing", "not_applicable"}:
        raise ValueError("An unverified assertion cannot be selected")
    raw = claim["value"]
    normalized = claim["normalized_value"]
    note = claim.get("note") or ""
    details = {"warnings": claim["warnings"], "citation_match": claim["citation_match"], "note": note}
    fact_id = put(
        db, "recruitment_facts", "fact_id", {"assertion_key": key},
        {"notification_id": notice_id, "post_id": post_id, "recruitment_document_id": link_id,
         "field_code": claim["field"], "scope_key": scope_key,
         "raw_value": raw if isinstance(raw, str) else encode(raw) if raw is not None else None,
         "normalized_json": encode(normalized) if normalized is not None else None,
         "extraction_method": claim["method"], "review_status": claim["status"],
         "recorded_at_utc": observed, "review_note": encode(details)},
        preserve={"recorded_at_utc"},
    )
    put(db, "fact_evidence", "evidence_id", {"fact_id": fact_id, "evidence_key": "source_excerpt"},
        {"notification_id": notice_id, "recruitment_document_id": link_id,
         "pdf_page": claim["pdf_page"], "printed_page": claim["printed_page"], "excerpt": claim["excerpt"]})
    scope = claim.get("supporting_scope")
    if scope:
        put(db, "fact_evidence", "evidence_id", {"fact_id": fact_id, "evidence_key": "annexure_scope"},
            {"notification_id": notice_id, "recruitment_document_id": link_id, "evidence_role": "context",
             "pdf_page": scope["pdf_page"], "printed_page": scope["printed_page"], "excerpt": scope["excerpt"]})
    if select:
        put(db, "fact_selections", "selection_id", {"selection_key": key},
            {"fact_id": fact_id, "selected_at_utc": utc_now(), "effective_at_utc": utc_timestamp(effective_at),
             "decision_note": decision_note},
            preserve={"selected_at_utc"})
    return fact_id
