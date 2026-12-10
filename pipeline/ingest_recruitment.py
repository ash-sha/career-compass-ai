"""Load trusted Stage 6 observations, validated drafts and reviewed fixtures into SQLite.

Inputs are the processing run paths, one independently generated Stage 7
bundle and an explicit reviewed reference file. Outputs are the approved
SQLite tables. All rows in a load commit together, or none do.
"""

import argparse  # Keep ingestion explicit and reproducible.
import csv  # Check that reviewed Stage 2 facts still refer to the original snapshot bytes.
import json  # Load manifests and the separately reviewed handoff.
from contextlib import closing  # Close the SQLite connection after commit or rollback.
from pathlib import Path

from database.recruitment_store import add_fact, add_observation, connect, put, stable_key
from .extract_recruitment import page_artifact
from .process_documents import checked_pdf
from .source_registry import load_sources
from .ssc_snapshot import DATA_ROOT
from .validate_recruitment import normalized_quote, validate_assertion, validate_drafts

DATABASE_PATH = DATA_ROOT / "recruitment.sqlite3"


def read_json(path):
    """Read a local UTF-8 pipeline artifact."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_documents(paths):
    """Index trusted processing observations and verify their collection relationships."""
    documents = {}
    collections = {}
    for path in paths:
        for document in read_json(path)["documents"]:
            if document["status"] == "failed":
                continue
            key = document["attachment_id"]
            if not isinstance(key, str) or not key or not document.get("listing_id"):
                raise ValueError("Initial ingestion requires stable attachment and listing IDs")
            checked_pdf(document, DATA_ROOT)
            page_artifact(document)
            manifest = document["collection_manifest"]
            if manifest not in collections:
                collections[manifest] = read_json(manifest)
            collection = collections[manifest]
            matching = [row for row in collection["documents"]
                        if all(row.get(field) == document.get(field) for field in
                               ("source_key", "listing_id", "attachment_id", "content_sha256", "local_path"))]
            if len(matching) != 1 or collection["run_id"] != document["collection_run_id"]:
                raise ValueError(f"Processing document has no matching collection observation: {key}")
            if key in documents:
                raise ValueError(f"Select only one processing observation per attachment in this initial load: {key}")
            documents[key] = document
    return documents, collections


def reviewed_assertions(fixture, documents):
    """Convert the reviewed Stage 2 handoff, preserving unknowns and reviewed amendment scope."""
    rows = [(notice, None, fact) for notice, group in fixture["shared_facts"].items() for fact in group]
    rows += [(post["notice"], post["key"], fact) for post in fixture["posts"] for fact in post["facts"]]
    rows += [("cgl", None, relation.get("evidence", relation.get("related_fact")))
             for relation in fixture["amendment_relationships"]]
    validated = []
    with (DATA_ROOT / "ssc_pdf_catalogue.csv").open(encoding="utf-8-sig", newline="") as catalogue:
        snapshot_hashes = {row["attachment_id"]: row["pdf_sha256"] for row in csv.DictReader(catalogue)}
    for entry in fixture["documents"].values():
        attachment = entry["attachment_id"]
        if documents[attachment]["content_sha256"] != snapshot_hashes.get(attachment):
            raise ValueError(f"Reviewed fixture does not refer to the preserved snapshot bytes: {attachment}")
    for notice, post, fact in rows:
        evidence = fact["evidence"]
        fixture_document = evidence["document"]
        attachment = fixture["documents"][fixture_document]["attachment_id"]
        document = documents[attachment]
        normalized_status = "unverified" if fact["status"] == "extracted_unverified" else fact["status"]
        claim = {**evidence, "field": fact["field"], "post": post, "value": fact["value"],
                 "status": normalized_status, "method": "manual_stage2_fixture", "note": fact.get("note", "")}
        checked = validate_assertion(claim, page_artifact(document), reviewed=True)
        if not checked["citation_match"]:
            # Stage 2 visually reviewed the original scanned Accounts Officer PDF p. 3.
            # Only these two reviewed transcriptions can bypass canonical text mismatch.
            if (fixture_document, claim["pdf_page"], claim["field"], claim["excerpt"]) not in {
                ("ocr", 3, "title", "Accounts Officer"),
                ("ocr", 3, "experience", "Five years’ experience in Cash, Accounts and Budget work."),
            } or normalized_status != "verified":
                raise ValueError(f"Reviewed excerpt not found on the trusted source page: {claim['field']}")
            checked["note"] += " Stage 2 visual PDF transcription; canonical OCR differs."
        slot = "department_exception_pending" if fact["field"] == "age_band" and normalized_status == "ambiguous" else "main"
        validated.append((notice, post, fixture_document, checked, slot))
    # This records import order as knowledge time, not source publication or official effective time.
    amendment_keys = {relation["document"] for relation in fixture["amendment_relationships"] if "amends" in relation}
    return sorted(validated, key=lambda row: row[2] in amendment_keys)


def link_reviewed(db, fixture, attachments):
    """Bind reviewed posts and document roles to stable notice identities."""
    notices = {key: put(db, "recruitment_notifications", "notification_id", {"notification_key": key})
               for key in fixture["shared_facts"]}
    posts = {row["key"]: put(db, "advertised_posts", "post_id",
                             {"notification_id": notices[row["notice"]], "post_key": row["key"]})
             for row in fixture["posts"]}
    # Only these existing reviewed fixture roles are associated. This is not an automatic crosswalk.
    targets = {"result": "steno", "vacancy": "cgl", "collision": "cgl"}
    relations = {r["document"]: r for r in fixture["amendment_relationships"] if "amends" in r}
    links = {}
    for key, row in fixture["documents"].items():
        relation = relations.get(key, {})
        notice = relation.get("amends", targets.get(key, key))
        link = put(db, "recruitment_documents", "recruitment_document_id",
                   {"notification_id": notices[notice], "attachment_id": attachments[row["attachment_id"]]},
                   {"document_role": row["observed_type"], "link_status": "verified",
                    "issued_on": {"prev": "2025-06-25", "corr": "2025-06-26"}.get(key),
                    "amends_document_id": links[relation["amends"]][1] if "amends" in relation else None,
                    "supersedes_document_id": links[relation["supersedes"]][1] if "supersedes" in relation else None,
                    "link_note": relation.get("note")})
        links[key] = (notice, link)
    return notices, posts, links


def ingest(database, manifests, drafts_path, reviewed_path):
    """Load trusted observations, the explicit reviewed handoff, and accepted drafts atomically."""
    documents, collections = load_documents(manifests)
    fixture = read_json(reviewed_path)
    manual = reviewed_assertions(fixture, documents)
    trusted = {(key, doc["content_sha256"]): doc for key, doc in documents.items()}
    drafts, rejected = validate_drafts(read_json(drafts_path), trusted)
    sources = load_sources()
    with closing(connect(database, initialize=True)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            attachments = {key: add_observation(db, sources[doc["source_key"]],
                                               collections[doc["collection_manifest"]], doc, DATA_ROOT.parent)
                           for key, doc in documents.items()}
            notices, posts, links = link_reviewed(db, fixture, attachments)
            for notice, post, fixture_document, claim, slot in manual:
                key = "reviewed:" + stable_key(notice, post, fixture_document, claim["field"], slot,
                                               claim["pdf_page"], claim["value"], claim["excerpt"])
                add_fact(db, notices[notice], posts.get(post), links[fixture_document][1], key, claim,
                         select=claim["status"] != "unverified", scope_key=slot)

            reviewed_links = {row["attachment_id"]: links[key] for key, row in fixture["documents"].items()}
            # A draft may use a verified attachment-to-notice link without inheriting its review status.
            # Explicit names matching one reviewed title in that notice can share the post identity.
            post_matches = {}
            for notice, post, _, claim, _ in manual:
                if post and claim["field"] == "title":
                    post_matches.setdefault((notice, normalized_quote(claim["value"])), set()).add(post)
            stored = 0
            for item in drafts:
                doc, claim = item["document"], item["claim"]
                attachment = doc["attachment_id"]
                if attachment not in reviewed_links:
                    rejected.append({"document": attachment, "claim": claim, "reason": "No reviewed notice association"})
                    continue
                notice, link = reviewed_links[attachment]
                post_id = None
                if claim.get("post"):
                    matches = post_matches.get((notice, normalized_quote(claim["post"])), set())
                    if len(matches) == 1:
                        post_id = posts[next(iter(matches))]
                    else:
                        rejected.append({"document": attachment, "claim": claim,
                                         "reason": "Draft post has no unique reviewed crosswalk"})
                        continue
                key = "draft:" + stable_key(attachment, doc["content_sha256"], claim)
                add_fact(db, notices[notice], post_id, link, key, claim)
                stored += 1
        counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in (
            "recruitment_sources", "collection_runs", "source_listings", "listing_observations",
            "source_attachments", "document_contents", "recruitment_notifications", "advertised_posts",
            "recruitment_documents", "recruitment_facts", "fact_evidence", "fact_selections",
        )}
        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("Recruitment database failed SQLite foreign-key validation")
    return {"database": str(database), "reviewed_input_assertions": len(manual),
            "accepted_drafts": stored, "rejections": rejected, "row_counts": counts}


def main():
    """Load a bounded milestone bundle after explicitly naming the reviewed handoff."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE_PATH)
    parser.add_argument("--drafts", required=True, type=Path)
    parser.add_argument("--reviewed", required=True, type=Path)
    parser.add_argument("manifests", nargs="+", type=Path)
    args = parser.parse_args()
    print(json.dumps(ingest(args.db, args.manifests, args.drafts, args.reviewed), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
