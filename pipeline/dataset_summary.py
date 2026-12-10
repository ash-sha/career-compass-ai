"""Summarize current reviewed coverage and separately count inventory observations."""

import argparse
import json
from collections import Counter
from contextlib import closing
from pathlib import Path

from database.query_recruitment import DEFAULT_DATABASE, query
from database.recruitment_store import connect


def summarize(db, inventory):
    """Count the different data units against the current SQLite snapshot."""
    statuses = Counter(row["application_status"] for row in query(db, "status"))
    eligibility = query(db, "eligibility")
    return {
        "registered_sources": len(query(db, "organisations")),
        "sqlite_listing_observations": db.execute("SELECT count(*) FROM listing_observations").fetchone()[0],
        "sqlite_attachment_observations": db.execute("SELECT count(*) FROM source_attachments").fetchone()[0],
        "sqlite_unique_documents": db.execute("SELECT count(*) FROM document_contents").fetchone()[0],
        "historical_documents_classified": len(inventory["classifications"]),
        "historical_listing_attachment_observations_classified": len(inventory["observations"]),
        "historical_original_notice_candidates": inventory["contents_by_category"].get(
            "original_recruitment_notification", 0),
        "reviewed_notifications": len({row["notification_key"] for row in query(db, "notifications")}),
        "reviewed_posts": len(eligibility),
        "draft_post_claim_targets": db.execute("""
            SELECT count(*) FROM (
                SELECT DISTINCT a.attachment_id,
                       coalesce(json_extract(j.value,'$.claim.post_code'), json_extract(j.value,'$.claim.post'))
                FROM source_attachments AS a, json_each(a.raw_metadata_json,'$.pending_review') AS j
                WHERE json_extract(j.value,'$.claim.field') = 'title'
            )
        """).fetchone()[0],
        "application_status": {status: statuses[status] for status in
                               ("open", "closed", "unknown", "upcoming", "cancelled")},
        "reviewed_base_age": sum(row["age"] == "base_bounds_reviewed" for row in eligibility),
        "reviewed_education": sum(row["education"] == "available" for row in eligibility),
        "reviewed_experience": sum(row["experience"] in {"available", "preference_only",
                                                        "no_mandatory_experience_in_qualification_row"}
                                   for row in eligibility),
        "reviewed_base_inputs": sum(row["base_inputs_reviewed"] for row in eligibility),
        "pending_database_assertions": db.execute(
            "SELECT count(*) FROM recruitment_facts WHERE review_status='unverified'"
        ).fetchone()[0],
        "observations_with_pending_items": db.execute("""
            SELECT count(*) FROM source_attachments
            WHERE json_array_length(json_extract(raw_metadata_json, '$.pending_review')) > 0
        """).fetchone()[0],
        "registered_amendments_with_pending_items": db.execute("""
            SELECT count(DISTINCT a.attachment_id)
            FROM source_attachments AS a
            WHERE json_extract(a.raw_metadata_json, '$.metadata.role') IN ('addendum','corrigendum','amendment','revised')
              AND json_array_length(json_extract(a.raw_metadata_json, '$.pending_review')) > 0
        """).fetchone()[0],
        "verified_amendment_relationships": db.execute("""
            SELECT count(*) FROM recruitment_documents WHERE link_status='verified' AND amends_document_id IS NOT NULL
        """).fetchone()[0],
    }


def main():
    """Read the inventory and database and print JSON counts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    args = parser.parse_args()
    with closing(connect(args.database)) as db:
        print(json.dumps(summarize(db, json.loads(args.inventory.read_text())), indent=2))


if __name__ == "__main__":
    main()
