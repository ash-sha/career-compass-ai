"""Persist Stage 10 source observations and draft assertions using the approved SQLite model.

Inputs are completed collection and processing manifests and a draft bundle.
Outputs are write counts and row-level errors. No code here selects a fact
or creates a reviewed link. Unscoped candidates stay with their observations.
"""

import json  # Read the current selected post title without rewriting its value.
import sqlite3  # Roll back one attachment's writes without losing the rest of the run.
from collections import defaultdict
from contextlib import closing

from database.recruitment_store import add_fact, add_listing, add_observation, connect, encode, put, register_collection, stable_key
from .collection_http import utc_now
from .process_documents import checked_pdf
from .ssc_snapshot import DATA_ROOT
from .validate_recruitment import normalized_quote, validate_drafts

TABLES = ("recruitment_sources", "collection_runs", "listing_observations", "source_attachments",
          "document_contents", "recruitment_notifications", "recruitment_documents",
          "recruitment_facts", "fact_evidence", "fact_selections")


def row_counts(db):
    """Count writes in the small MVP tables while the writer transaction is held."""
    return {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in TABLES}


def exact_document_links(db, doc):
    """Find earlier notice associations only for the same source IDs and exact bytes."""
    return db.execute(
        """SELECT r.notification_id, r.recruitment_document_id, r.link_status
           FROM recruitment_documents r
           JOIN source_attachments a USING (attachment_id)
           JOIN document_contents c USING (content_id)
           JOIN listing_observations o USING (observation_id)
           JOIN source_listings l USING (listing_id)
           JOIN recruitment_sources s ON s.source_id = l.source_id
           WHERE s.source_key = ? AND l.source_listing_key = ?
             AND a.source_attachment_key = ? AND c.sha256 = ?
           ORDER BY (r.link_status = 'verified') DESC, r.recruitment_document_id""",
        (doc["source_key"], doc["listing_id"], doc["attachment_id"], doc["content_sha256"]),
    ).fetchall()


def matching_post(db, notice_id, title, post_code=None):
    """Resolve a draft's named post only against one currently selected title."""
    if post_code:
        post = db.execute("SELECT post_id FROM advertised_posts WHERE notification_id = ? AND post_key = ?",
                          (notice_id, post_code)).fetchone()
        return post["post_id"] if post else None
    now = utc_now()
    rows = db.execute(
        """SELECT post_id, normalized_json
           FROM (
             SELECT post_id, normalized_json, review_status,
                    row_number() OVER (PARTITION BY post_id ORDER BY selected_at_utc DESC, selection_id DESC) AS priority
             FROM reviewed_fact_candidates
             WHERE notification_id = ? AND field_code = 'title' AND post_id IS NOT NULL
               AND scope_key = 'main' AND selected_at_utc <= ?
               AND (effective_at_utc IS NULL OR effective_at_utc <= ?)
           )
           WHERE priority = 1 AND review_status = 'verified'""", (notice_id, now, now),
    )
    matches = [row["post_id"] for row in rows
               if normalized_quote(json.loads(row["normalized_json"])) == normalized_quote(title)]
    return matches[0] if len(matches) == 1 else None


def retain_pending(db, attachment_id, items):
    """Append new review items on replay without replacing the raw observation or earlier items."""
    if not items:
        return 0
    raw = db.execute("SELECT raw_metadata_json FROM source_attachments WHERE attachment_id = ?",
                     (attachment_id,)).fetchone()[0]
    previous = json.loads(raw).get("pending_review", [])
    distinct = {encode(item): item for item in previous + items}
    if len(distinct) == len(previous):
        return 0
    db.execute("""UPDATE source_attachments
                  SET raw_metadata_json = json_set(raw_metadata_json, '$.pending_review', json(?))
                  WHERE attachment_id = ?""", (encode(list(distinct.values())), attachment_id))
    return 1


def save_attachment(db, source, collection, downloaded, processed, claims, rejected, data_root):
    """Save source lineage and eligible drafts for one validated attachment identity."""
    doc = processed or downloaded
    if downloaded.get("status") not in {"downloaded", "not_modified", "already_known", "shared_url"}:
        doc = {**downloaded, "content_sha256": None, "local_path": None}
    elif doc.get("content_sha256"):
        # Verify even unprocessed content before registering a path in the approved database.
        checked_pdf(doc, data_root)

    prior = exact_document_links(db, doc) if doc.get("content_sha256") else []
    notices = {row["notification_id"] for row in prior}
    link = prior[0] if len(notices) == 1 and prior[0]["link_status"] in {"verified", "unverified"} else None
    classification = (processed or {}).get("classification") or {}
    conflicting = "listing_document_conflict" in classification.get("warnings", [])
    if conflicting:
        link = None
    # An original notice may get a provisional identity. Supplementary and unlinked amendments do not.
    provisional = not prior and not conflicting and bool(claims) and (
        classification.get("category") == "original_recruitment_notification"
    )
    pending = list(rejected)
    listing = next(row for row in collection["listings"] if row["listing_id"] == doc["listing_id"])
    observed_close = (listing.get("metadata") or {}).get("registration_to")
    ready = []
    for claim in claims:
        if (claim["field"] == "application_closes" and observed_close and claim["normalized_value"]
                and claim["normalized_value"][:10] != observed_close):
            pending.append({"claim": claim, "reason": "Original PDF and listing registration deadlines differ",
                            "listing_registration_to": observed_close})
        post = matching_post(db, link["notification_id"], claim["post"], claim.get("post_code")) if claim.get("post") and link else None
        if (link is None and not provisional) or (claim.get("post") and post is None):
            pending.append({"claim": claim, "reason": "No unique approved target for this scope"})
        else:
            ready.append((claim, post))
    if conflicting or classification.get("category") == "unknown" or doc.get("language") == "ta":
        pending.append({"reason": "Document classification or listing relationship needs review",
                        "classification": classification})
    if processed and processed["status"] != "complete":
        pending.append({"reason": "Document processing is incomplete",
                        "warnings": processed.get("warnings", []), "errors": processed.get("errors", [])})
    attachment_id = add_observation(db, source, collection, doc, data_root.parent, pending_review=pending)
    if ready and provisional:
        notice_parts = [doc["source_key"], doc["listing_id"]]
        if doc["source_key"] == "ssc":
            notice_parts.extend((doc["attachment_id"], doc["content_sha256"]))
        notice_id = put(db, "recruitment_notifications", "notification_id", {
            "notification_key": "draft:" + stable_key(*notice_parts)
        })
        link_id = put(db, "recruitment_documents", "recruitment_document_id",
                      {"notification_id": notice_id, "attachment_id": attachment_id},
                      {"document_role": classification["category"], "link_status": "unverified"})
        link = {"notification_id": notice_id, "recruitment_document_id": link_id}
    for claim, post_id in ready:
        # Match Stage 9's draft identity for an already validated SSC claim.
        key = "draft:" + stable_key(doc["attachment_id"], doc["content_sha256"], claim)
        if doc["source_key"] != "ssc":
            key = "draft:" + stable_key(doc["source_key"], doc["listing_id"], key)
        add_fact(db, link["notification_id"], post_id, link["recruitment_document_id"], key, claim)
    return len(pending), bool(doc.get("content_sha256")), retain_pending(db, attachment_id, pending)


def store_drafts(path, source, collection, processing, bundle, *, data_root=DATA_ROOT):
    """Commit valid observations separately from any row-level SQLite or validation failures."""
    processed = {(doc["listing_id"], doc["attachment_id"]): doc for doc in processing["documents"]}
    accepted, rejected, validation_errors = [], [], []
    extraction_notes, rejected_by_attachment = defaultdict(list), defaultdict(list)
    for row in bundle["documents"]:
        document = row["document"]
        attachment = (document["listing_id"], document["attachment_id"])
        extraction_notes[attachment].extend(
            {"reason": message, "stage": "extraction"} for message in row.get("errors", [])
        )
        # Retain rejected model proposals for review without treating them as assertions.
        extraction_notes[attachment].extend(
            {"reason": "Model candidate did not pass extraction", "diagnostic": candidate}
            for candidate in row.get("llm", {}).get("rejected", [])
        )
        if not row["claims"]:
            continue
        try:
            trusted = processed.get(attachment)
            if trusted is None or trusted["status"] == "failed":
                raise ValueError("Draft has no trusted processing observation")
            valid, invalid = validate_drafts({"documents": [row]}, {
                (trusted["attachment_id"], trusted["content_sha256"]): trusted,
            })
            accepted.extend(valid)
            rejected.extend(invalid)
            rejected_by_attachment[attachment].extend(invalid)
        except (ValueError, OSError, KeyError, TypeError) as error:
            validation_errors.append({"stage": "validation", "observation": attachment, "message": str(error)})
            extraction_notes[attachment].append({"stage": "validation", "reason": str(error)})
    claims_by_attachment = defaultdict(list)
    for item in accepted:
        doc = item["document"]
        claims_by_attachment[(doc["listing_id"], doc["attachment_id"])].append(item["claim"])
    coverage_gaps = 0
    for row in bundle["documents"]:
        doc = row["document"]
        route = doc["classification"]["route"]
        expected = (
            {"notice_reference", "notice_title", "application_opens", "application_closes", "title"}
            if route == "new_recruitment_review" else {"amendment_text"} if route == "amendment_review" else set()
        )
        recognized = {claim["field"] for claim in claims_by_attachment[(doc["listing_id"], doc["attachment_id"])]
                      if claim["normalized_value"] is not None and claim["status"] not in {"missing", "ambiguous"}}
        gaps = sorted(expected - recognized)
        if gaps:
            coverage_gaps += len(gaps)
            extraction_notes[(doc["listing_id"], doc["attachment_id"])].append({
                "reason": "Fields not established by the bounded extractor", "fields": gaps,
            })
    errors = validation_errors
    pending, available, review_updates = 0, 0, 0
    with closing(connect(path, initialize=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        before = row_counts(db)
        source_id, run_id = register_collection(db, source, collection)
        for listing in collection["listings"]:
            if listing.get("listing_id"):
                add_listing(db, source_id, run_id, listing)
            else:
                errors.append({"stage": "database", "message": "No stable listing ID; kept in collection manifest"})
        for downloaded in collection["documents"]:
            key = (downloaded["listing_id"], downloaded["attachment_id"])
            if not all(key):
                errors.append({"stage": "database", "message": "No stable listing or attachment ID", "observation": key})
                continue
            doc = processed.get(key)
            if doc and any(doc.get(field) != downloaded.get(field) for field in (
                    "source_key", "listing_id", "attachment_id", "content_sha256", "local_path"
            )):
                errors.append({"stage": "database", "message": "Processing lineage does not match collection", "observation": key})
                continue
            db.execute("SAVEPOINT attachment_write")
            try:
                review_items, registered_content, updated_review = save_attachment(
                    db, source, collection, downloaded, doc,
                    claims_by_attachment[key], rejected_by_attachment[key] + extraction_notes[key], data_root,
                )
                pending += review_items
                available += registered_content
                review_updates += updated_review
            except (ValueError, OSError, KeyError, sqlite3.IntegrityError) as error:
                db.execute("ROLLBACK TO attachment_write")
                errors.append({"stage": "database", "observation": key, "message": str(error)})
            finally:
                db.execute("RELEASE attachment_write")
        after = row_counts(db)
    writes = {table: after[table] - before[table] for table in TABLES}
    return {"writes": writes, "pending": pending, "rejected": len(rejected), "available": available,
            "validated": len(accepted), "coverage_gaps": coverage_gaps, "review_updates": review_updates, "errors": errors}


def pending_observations(db, limit):
    """List recent source attachments whose draft scopes were left for manual review."""
    rows = db.execute(
        """SELECT s.source_key, l.source_listing_key, a.source_attachment_key, r.started_at_utc,
                  a.observed_url, json_extract(a.raw_metadata_json, '$.pending_review') AS pending_review
           FROM source_attachments a JOIN listing_observations o USING (observation_id)
           JOIN source_listings l USING (listing_id) JOIN collection_runs r USING (run_id)
           JOIN recruitment_sources s ON s.source_id = l.source_id
           WHERE json_array_length(json_extract(a.raw_metadata_json, '$.pending_review')) > 0
           ORDER BY r.started_at_utc DESC, a.attachment_id DESC LIMIT ?""", (limit,)
    )
    return [{**dict(row), "pending_review": json.loads(row["pending_review"])} for row in rows]
