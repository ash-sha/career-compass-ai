"""Import explicit, page-cited review decisions for a saved pipeline run."""

import argparse
import json
from contextlib import closing
from pathlib import Path

from database.recruitment_store import add_fact, add_observation, connect, put, stable_key
from .draft_ingestion import exact_document_links
from .extract_recruitment import page_artifact
from .process_documents import checked_pdf
from .source_registry import load_sources
from .ssc_snapshot import DATA_ROOT
from .validate_recruitment import normalized_quote, validate_assertion


def import_review(database, collection, processing, review, *, data_root=DATA_ROOT):
    """Write reviewed original facts atomically for matching observation IDs and PDF bytes."""
    source = load_sources()[collection["source_key"]]
    original_link_note = "Manually matched original header, reference and issuer to this source listing"
    with closing(connect(database)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for entry in review.get("originals", []):
            doc, = (row for row in processing["documents"] if all(
                row.get(key) == entry[key] for key in ("listing_id", "attachment_id", "content_sha256")
            ))
            collected, = (row for row in collection["documents"] if all(
                row.get(key) == entry[key] for key in ("listing_id", "attachment_id", "content_sha256")
            ))
            if doc["source_key"] != source["source_key"] or doc["local_path"] != collected["local_path"]:
                raise ValueError("Reviewed document belongs to a different source")
            if doc["classification"]["category"] != "original_recruitment_notification":
                raise ValueError("An original-only review import requires a classified original")
            checked_pdf(doc, data_root)
            pages = page_artifact(doc)
            attachment = add_observation(db, source, collection, doc, data_root.parent)
            existing = exact_document_links(db, doc)
            if existing:
                notice, = {row["notification_id"] for row in existing}
            else:
                notice = put(db, "recruitment_notifications", "notification_id", {
                    "notification_key": entry["listing_id"],
                })
            # Upgrade only this exact observation's earlier provisional association.
            db.execute("""UPDATE recruitment_documents
                          SET document_role = 'recruitment_notification', link_status = 'verified',
                              issued_on = ?, link_note = ?
                          WHERE notification_id = ? AND attachment_id = ? AND link_status = 'unverified'""",
                       (entry["issued_on"], original_link_note,
                        notice, attachment))
            link = put(db, "recruitment_documents", "recruitment_document_id",
                       {"notification_id": notice, "attachment_id": attachment},
                       {"document_role": "recruitment_notification", "link_status": "verified",
                        "issued_on": entry["issued_on"],
                        "link_note": original_link_note})
            for item in entry["claims"]:
                post = item.get("post_code")
                status = item.get("status", "verified")
                fact = validate_assertion({**item, "status": status, "method": "manual_pdf_review"}, pages,
                                          reviewed=True)
                if not fact["citation_match"]:
                    raise ValueError(f"Review excerpt absent from physical page {item['pdf_page']}")
                post_id = put(db, "advertised_posts", "post_id",
                              {"notification_id": notice, "post_key": post}) if post else None
                scope = item.get("scope_key", "main")
                key = "review:" + stable_key(source["source_key"], entry["listing_id"],
                                              doc["content_sha256"], post, scope, item)
                add_fact(db, notice, post_id, link, key, fact,
                         select=status in {"verified", "ambiguous", "missing", "not_applicable"}, scope_key=scope,
                         effective_at=item.get("effective_at"),
                         decision_note=item.get("note", "Manually reviewed against the original PDF"))


        for decision in review.get("amendment_links", []):
            link_amendment(db, source, collection, processing, decision, data_root)


def link_amendment(db, source, collection, processing, decision, data_root):
    """Verify an explicit parent relationship while leaving amended values unselected."""
    listing_id = decision["listing_id"]
    documents = {doc["content_sha256"]: doc for doc in processing["documents"]
                 if doc["source_key"] == source["source_key"] and doc["listing_id"] == listing_id}
    original = documents[decision["original_sha256"]]
    amendment = documents[decision["amendment_sha256"]]
    if (original["classification"]["category"] != "original_recruitment_notification"
            or amendment["classification"]["route"] != "amendment_review"):
        raise ValueError("Review decision requires an original and its amendment")
    for doc in (original, amendment):
        checked_pdf(doc, data_root)
        if not any(row["listing_id"] == listing_id and row["attachment_id"] == doc["attachment_id"]
                   and row.get("content_sha256") == doc["content_sha256"] for row in collection["documents"]):
            raise ValueError("Amendment decision has inconsistent collection lineage")
    original_links = exact_document_links(db, original)
    targets = {(row["notification_id"], row["recruitment_document_id"]) for row in original_links
               if row["link_status"] in {"unverified", "verified"}}
    if len(targets) != 1:
        raise ValueError("No unique original association for amendment review")
    notice, target = targets.pop()
    pages = page_artifact(amendment)
    citation = decision["excerpt"]
    page = decision["pdf_page"]
    if not 1 <= page <= len(pages) or normalized_quote(citation) not in normalized_quote(pages[page - 1]["text"]):
        raise ValueError("Amendment relationship evidence is missing")
    attachment = add_observation(db, source, collection, amendment, data_root.parent)
    link = put(db, "recruitment_documents", "recruitment_document_id",
               {"notification_id": notice, "attachment_id": attachment},
               {"document_role": "corrigendum_or_amendment", "link_status": "verified",
                "amends_document_id": target, "link_note": decision["note"]})
    claim = validate_assertion({"field": "amendment_text", "status": "unverified", "method": "manual_link_review",
                               "value": citation, "excerpt": citation, "pdf_page": page}, pages)
    add_fact(db, notice, None, link, "review-link:" + stable_key(decision), claim)


def main():
    """Read review and run artifacts selected by the operator."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("collection", type=Path)
    parser.add_argument("processing", type=Path)
    parser.add_argument("review", type=Path)
    parser.add_argument("--database", type=Path, default=DATA_ROOT / "recruitment.sqlite3")
    args = parser.parse_args()
    import_review(args.database, *(json.loads(path.read_text()) for path in
                                  (args.collection, args.processing, args.review)))


if __name__ == "__main__":
    main()
