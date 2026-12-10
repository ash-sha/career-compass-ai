"""Plan bounded batches and hand selected observations to the central orchestrator."""

import json
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from database.query_recruitment import query
from database.recruitment_store import connect
from .extract_recruitment import EXTRACTION_VERSION, page_artifact, require_local_model
from .process_documents import COLLECTED_STATUSES, PROCESSOR_VERSION
from .recruitment_inventory import classify_snapshot, explicit_document_date


def add_batch_arguments(parser):
    """Expose the saved-input filters and explicit processing budgets."""
    parser.add_argument("--source", required=True, choices=["ssc", "tnpsc"])
    parser.add_argument("--collection-manifest", type=Path)
    parser.add_argument("--category")
    parser.add_argument("--since", type=date.fromisoformat)
    parser.add_argument("--until", type=date.fromisoformat)
    parser.add_argument("--max-documents", type=int, default=3)
    parser.add_argument("--ocr-budget", type=int, default=0)
    parser.add_argument("--model")
    parser.add_argument("--model-limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--checkpoint", type=Path)


def choose_documents(rows, *, category, since, until, completed, limit):
    """Select known original dates where requested and reuse duplicate content."""
    eligible = []
    seen = {key[2] for key in completed}
    for row in rows:
        key = (row["listing_id"], row["attachment_id"], row["content_sha256"])
        if row["content_sha256"] in seen or key in completed:
            continue
        if category and row.get("category") != category:
            continue
        issued = row.get("publication_date") or row.get("document_date")
        if (since or until) and (not issued or (since and date.fromisoformat(issued) < since)
                                 or (until and date.fromisoformat(issued) > until)):
            continue
        seen.add(row["content_sha256"])
        eligible.append(key)
        if len(eligible) == limit:
            break
    return eligible


def saved_candidates(path, processing_runs):
    """Read existing collection rows and prior content-based classifications."""
    collection = json.loads(path.read_text())
    classifications = {}
    listings = {row["listing_id"]: row for row in collection["listings"]}
    paths = sorted(processing_runs.glob("*.json"))
    for result_path in paths:
        result = json.loads(result_path.read_text())
        for item in result["documents"]:
            if item["status"] != "failed":
                classifications[item["content_sha256"]] = item
    rows = []
    for row in collection["documents"]:
        sha = row.get("content_sha256")
        if row["status"] not in COLLECTED_STATUSES or not sha:
            continue
        previous = classifications.get(sha)
        category, day, basis = None, None, None
        if previous:
            category = previous["classification"]["category"]
            try:
                day, basis = explicit_document_date(page_artifact(previous)[0]["text"])
            except (OSError, ValueError, KeyError, IndexError):
                pass  # An unavailable derivative supplies no date for filtering.
        listing = listings.get(row["listing_id"], {})
        metadata = listing.get("metadata") or {}
        rows.append({**row, "category": category, "document_date": day, "date_basis": basis,
                     "registration_from": metadata.get("registration_from"),
                     "registration_to": metadata.get("registration_to")})
    return collection["source_key"], rows


def ordered_candidates(rows, database, source, timezone):
    """Put verified open originals and their observed amendments ahead of other files."""
    open_listings = set()
    if database.is_file():
        with closing(connect(database)) as db:
            open_notices = {row["notification_key"] for row in query(db, "status", source=source)
                            if row["application_status"] == "open"}
            open_listings = {row["source_listing_key"] for row in query(db, "notifications", source=source)
                             if row["notification_key"] in open_notices}
    today = datetime.now(ZoneInfo(timezone)).date().isoformat()

    def priority(row):
        category = row.get("category")
        day = row.get("publication_date") or row.get("document_date")
        if category == "original_recruitment_notification":
            opening, closing_day = row.get("registration_from"), row.get("registration_to")
            if row["listing_id"] in open_listings:
                tier = 0
            elif opening and closing_day and opening <= today <= closing_day:
                tier = 1  # An observed window can prioritize processing. It never sets application status.
            else:
                tier = 3
        elif row["listing_id"] in open_listings and category == "corrigendum_or_amendment":
            tier = 2
        else:
            tier = 4
        return tier, -date.fromisoformat(day).toordinal() if day else 0
    return sorted(rows, key=priority)


def run_batch(args, sources, root):
    """Run the normal offline orchestration with a bounded document selection."""
    from .run_pipeline import execute_source, publish_run

    if not 1 <= args.max_documents <= 20 or not 0 <= args.ocr_budget <= 5 or not 0 <= args.model_limit <= 5:
        raise ValueError("Choose 1–20 documents and 0–5 OCR pages and model requests")
    if (args.model_limit > 0) != bool(args.model):
        raise ValueError("Set both --model and a positive --model-limit together")
    if args.since and args.until and args.since > args.until:
        raise ValueError("The start date must precede the end date")
    if args.collection_manifest:
        source, rows = saved_candidates(args.collection_manifest, root.parent / "processing" / "runs")
        if source != args.source:
            raise ValueError("Saved collection belongs to a different source")
    elif args.source == "ssc":
        rows = classify_snapshot(sources)["observations"]
    else:
        raise ValueError("Provide a saved TNPSC collection manifest")

    config = [args.source, str(args.collection_manifest.resolve()) if args.collection_manifest else None,
              args.model, args.model_limit, args.ocr_budget, PROCESSOR_VERSION, EXTRACTION_VERSION]
    completed = set()
    if args.resume:
        previous = json.loads(args.resume.read_text())
        if previous["config"] != config:
            raise ValueError("Checkpoint does not match the input source and recipe")
        completed = {tuple(key) for key in previous["completed"]}
    selected = choose_documents(ordered_candidates(rows, args.database, args.source, sources[args.source]["timezone"]), category=args.category, since=args.since, until=args.until,
                                completed=completed, limit=args.max_documents)
    report = {"dry_run": args.dry_run, "config": config, "selected": selected,
              "completed": sorted(completed), "result": None}
    if args.dry_run or not selected:
        return report
    if args.model:
        require_local_model(args.model)
    keys = {(listing, attachment) for listing, attachment, _ in selected}
    outcome = execute_source(
        sources[args.source], mode="offline", root=root, database=args.database,
        collection_manifest=args.collection_manifest, selected_documents=keys,
        listing_ids=() if args.collection_manifest else list(dict.fromkeys(row[0] for row in selected)),
        limits={"max_listings": 20, "ocr_budget": args.ocr_budget},
        model=args.model, model_limit=args.model_limit,
    )
    report["result"] = outcome
    if not outcome.get("errors") and "extraction" in outcome.get("stages", {}):
        bundle = json.loads(Path(outcome["stages"]["extraction"]).read_text())
        for row in bundle["documents"]:
            doc = row["document"]
            # Incomplete processing and unattempted model requests remain resumable.
            if doc["status"] == "complete" and (not args.model or row["llm"]["status"] == "completed"
                    or doc["classification"]["route"] not in {"new_recruitment_review", "amendment_review"}
                    or doc.get("language") == "ta"):
                completed.add((doc["listing_id"], doc["attachment_id"], doc["content_sha256"]))
    report["completed"] = sorted(completed)
    if args.checkpoint:
        publish_run(args.checkpoint, report)
    return report
