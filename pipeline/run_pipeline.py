"""Orchestrate collection through draft ingestion and inspect source execution history.

Run once, show a read-only plan, or poll the registry in the foreground.
Operational manifests live under data/pipeline; collection rows and drafts
use the same recruitment SQLite database. No review decisions are selected.
"""

import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from database.recruitment_store import connect, register_collection
from .collect import LIVE_ADAPTERS, run_collection
from .collection_http import utc_now
from .document_download import content_directory
from .draft_ingestion import pending_observations, row_counts, store_drafts
from .extract_recruitment import extract_manifests
from .ingest_recruitment import DATABASE_PATH, read_json
from .process_documents import process_manifests
from .scheduling import lock_held, read_runs, source_lock, source_state
from .source_registry import load_sources
from .ssc_snapshot import DATA_ROOT

STATE_ROOT = DATA_ROOT / "pipeline"
STAGES = ("collection", "processing_and_classification", "extraction", "validation_and_draft_storage")
DEFAULT_LIMITS = {"max_listings": 5, "max_pages": 1, "max_documents": 1,
                  "max_bytes": 10 * 1024 * 1024, "ocr_budget": 0}


def plan(sources, root, now, *, selected=None, limits=None, mode=None, listing_ids=(), model=None,
         collection_manifest=None):
    """Show the actual known state and planned scope without reading or mutating corpus/SQLite."""
    if selected is not None and selected not in sources:
        raise ValueError(f"Unknown source: {selected}")
    runs = read_runs(root / "runs")
    states = [source_state(source, runs, now, locked=lock_held(root / "locks" / f'{key}.lock'),
                           supported=source["adapter_key"] in LIVE_ADAPTERS)
              for key, source in sources.items()]
    return {
        "dry_run": True, "writes": False, "mode": mode or "scheduled_live",
        "selected_sources": [selected] if selected else [row["source_key"] for row in states if row["due"]],
        "due_sources": [row["source_key"] for row in states if row["due"]],
        "sources": states, "stages": STAGES,
        "limits": {**DEFAULT_LIMITS, **({"max_listings": 3} if selected == "tnpsc" else {}), **(limits or {})},
        "offline_listing_ids": list(listing_ids), "collection_manifest": str(collection_manifest) if collection_manifest else None,
        "local_model": model,
    }


def publish_run(path, summary):
    """Atomically publish an operational state so other readers see complete JSON."""
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(summary, file, indent=2, ensure_ascii=False)
            file.write("\n")
            file.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def stage_errors(stage, errors):
    """Retain structured component errors with the failing pipeline stage."""
    return [{"stage": stage, **error} for error in errors]


def execute_source(source, *, mode, root=STATE_ROOT, database=DATABASE_PATH, listing_ids=(),
                   limits=None, model=None, opener=None, scheduled=False, clock=utc_now,
                   collection_manifest=None, data_root=DATA_ROOT, selected_documents=None, model_limit=None):
    """Run one source under a filesystem lock, preserving successes and failure context."""
    key = source["source_key"]
    if not source["enabled"] or source["adapter_key"] not in LIVE_ADAPTERS:
        return {"source_key": key, "status": "skipped", "reason": "disabled_or_no_adapter",
                "sources_considered": 1, "sources_executed": 0, "sources_skipped": 1}
    if mode not in {"offline", "live"}:
        raise ValueError("Pipeline mode must be offline or live")
    if mode == "live" and (listing_ids or collection_manifest):
        raise ValueError("Live collection cannot use historical listing IDs or manifests")
    if mode == "offline" and bool(listing_ids) == bool(collection_manifest):
        raise ValueError("Offline mode requires listing IDs or one saved collection manifest")
    limits = {**DEFAULT_LIMITS, **({"max_listings": 3} if key == "tnpsc" else {}), **(limits or {})}
    if key == "tnpsc" and mode == "live" and (limits["max_listings"] > 3 or limits["max_pages"] != 1):
        raise ValueError("Use at most three TNPSC listings and one listing page")
    if not 1 <= limits["max_listings"] <= 20 or not 1 <= limits["max_pages"] <= 5:
        raise ValueError("Use 1–20 listings and 1–5 pages")
    if not 0 <= limits["max_documents"] <= 5 or not 0 <= limits["ocr_budget"] <= 5:
        raise ValueError("Use 0–5 downloaded documents and 0–5 attempted OCR pages")
    if not 1 <= limits["max_bytes"] <= 50 * 1024 * 1024:
        raise ValueError("Use 1 byte–50 MiB per downloaded document")
    if len(listing_ids) > limits["max_listings"]:
        raise ValueError("Too many offline listings for this run's limit")
    root = content_directory(root)
    runs = content_directory(root / "runs")
    lock = content_directory(root / "locks") / f"{key}.lock"
    with source_lock(lock) as acquired:
        if not acquired:
            return {"source_key": key, "status": "skipped", "reason": "overlap"}
        if scheduled:
            # Recheck under the lock so two schedulers cannot dispatch the same just-completed tick.
            decision = source_state(source, read_runs(runs), clock())
            if not decision["due"]:
                return {"source_key": key, "status": "skipped", "reason": decision["reason"]}
        run = {
            "source_key": key, "run_id": uuid4().hex, "mode": mode, "status": "running",
            "started_at_utc": clock(), "errors": [], "stages": {}, "counts": {},
            "sources_considered": 1, "sources_executed": 1, "sources_skipped": 0,
        }
        manifest = runs / f'{run["run_id"]}.json'
        run["manifest"] = str(manifest)
        publish_run(manifest, run)
        start = time.monotonic()
        stage = "collection"
        try:
            if collection_manifest:
                path = Path(collection_manifest)
                collection = read_json(path)
                if collection["source_key"] != key:
                    raise ValueError("Saved collection belongs to a different source")
                if selected_documents is None and (len(collection["listings"]) > limits["max_listings"]
                                                   or len(collection["documents"]) > 20):
                    raise ValueError("Saved collection exceeds the local replay limit")
                run["collection_replayed"] = True
            else:
                collection, path = run_collection(
                    mode, source_key=key, listing_ids=listing_ids, opener=opener, data_root=data_root,
                    root=data_root / "collection",
                    **{option: value for option, value in limits.items() if option != "ocr_budget"},
                )
            run["stages"][stage] = str(path)
            run["collection_status"] = collection["status"]
            run["collection_finished_at_utc"] = collection["finished_at_utc"]
            run["counts"].update(collection["summary"])
            run["errors"].extend(stage_errors(stage, collection["errors"]))

            # Commit the actual collection result even if a later stage crashes.
            stage = "collection_registration"
            with closing(connect(database, initialize=True)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                before = row_counts(db)
                register_collection(db, source, collection)
                run["database_writes"] = {table: count - before[table] for table, count in row_counts(db).items()}
            if collection["status"] == "failed":
                run["status"] = "failed"
                return run

            stage = "processing"
            processed, path = process_manifests([path], max_documents=20, ocr_budget=limits["ocr_budget"],
                                                data_root=data_root, output_root=data_root / "processing",
                                                selected_documents=selected_documents)
            run["stages"][stage] = str(path)
            run["counts"].update({f"documents_{key}": value for key, value in processed["summary"].items()})
            run["counts"]["processing_reuses"] = sum(d["processing_mode"] == "artifact_reused" for d in processed["documents"])
            run["counts"]["ocr_executions"] = processed["ocr_pages_attempted"]
            run["errors"].extend(stage_errors(stage, processed["errors"]))
            for document in processed["documents"]:
                run["errors"].extend(stage_errors(stage, [
                    {**error, "attachment_id": document["attachment_id"]} for error in document["errors"]
                ]))

            stage = "extraction"
            drafts_path, rows = extract_manifests(
                [path], model=model, cache_root=root / "extraction_cache", output_root=data_root / "extraction",
                model_limit=model_limit
            )
            run["stages"][stage] = str(drafts_path)
            run["counts"]["extraction_attempts"] = sum(not row["extraction_reused"] for row in rows)
            run["counts"]["extraction_reuses"] = sum(row["extraction_reused"] for row in rows)
            run["counts"]["llm_requests"] = sum(not row["extraction_reused"] and row["llm"]["status"] in {
                "completed", "failed"
            } for row in rows)
            run["counts"]["llm_rejected_candidates"] = sum(len(row["llm"].get("rejected", [])) for row in rows)
            run["errors"].extend(stage_errors(stage, [
                {"message": message, "attachment_id": row["document"]["attachment_id"]}
                for row in rows for message in row["errors"]
            ]))

            stage = "validation_and_draft_storage"
            selected_collection = collection
            if selected_documents is not None:
                selected_collection = {**collection, "documents": [
                    item for item in collection["documents"]
                    if (item["listing_id"], item["attachment_id"]) in selected_documents
                ]}
            stored = store_drafts(database, source, selected_collection, processed, {"documents": rows},
                                  data_root=data_root)
            for table, count in stored["writes"].items():
                run["database_writes"][table] += count
            run["counts"].update({
                "new_document_contents": stored["writes"]["document_contents"],
                "reused_document_observations": stored["available"] - stored["writes"]["document_contents"],
                "draft_assertions_created": stored["writes"]["recruitment_facts"],
                "validated_draft_candidates": stored["validated"],
                "records_requiring_review": stored["validated"] + stored["rejected"],
                "unassigned_review_items": stored["pending"],
                "extraction_coverage_gaps": stored["coverage_gaps"],
                "existing_review_observations_updated": stored["review_updates"],
                "rejected_draft_candidates": stored["rejected"],
                "rejected_writes": sum(error["stage"] == "database" for error in stored["errors"]),
                "validation_errors": sum(error["stage"] == "validation" for error in stored["errors"]),
            })
            run["errors"].extend(stored["errors"])
            run["status"] = ("partial" if run["errors"] or stored["rejected"]
                             or collection["status"] == "partial" or processed["status"] != "succeeded"
                             else "succeeded")
        except KeyboardInterrupt:
            run["status"] = "interrupted"
            run["errors"].append({"stage": stage, "message": "Interrupted by operator"})
            raise
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
            run["status"] = "failed"
            run["errors"].append({"stage": stage, "message": str(error)})
        finally:
            run["finished_at_utc"] = clock()
            run["duration_seconds"] = round(time.monotonic() - start, 3)
            publish_run(manifest, run)
        return run


def tick(sources, root, database, *, limits=None, model=None, clock=utc_now):
    """Dispatch due sources once, leaving disabled and manual-only sources untouched."""
    current = plan(sources, root, clock(), limits=limits)
    executions = []
    for key in current["due_sources"]:
        executions.append(execute_source(sources[key], mode="live", root=root, database=database,
                                        limits=limits, model=model, scheduled=True, clock=clock))
    executed = sum(run["status"] != "skipped" for run in executions)
    return {"sources_considered": len(sources), "sources_executed": executed,
            "sources_skipped": len(sources) - executed, "runs": executions, "plan": current}


def add_limits(parser):
    """Share CLI limit options across manual, scheduled and dry-run commands."""
    for key, value in DEFAULT_LIMITS.items():
        parser.add_argument("--" + key.replace("_", "-"), type=int, default=None if key == "max_listings" else value)
    parser.add_argument("--model", help="Optional local Ollama model; default is deterministic only")


def main():
    """Run manually, plan, poll the foreground scheduler, or read monitoring status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE_PATH)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "dry-run"):
        command = commands.add_parser(name)
        command.add_argument("--source", required=name == "run")
        command.add_argument("--mode", choices=["offline", "live"], required=name == "run")
        command.add_argument("--listing-id", action="append", default=[])
        command.add_argument("--collection-manifest", type=Path)
        add_limits(command)
    from .recruitment_batch import add_batch_arguments
    add_batch_arguments(commands.add_parser("batch"))
    schedule = commands.add_parser("schedule")
    schedule.add_argument("--once", action="store_true")
    schedule.add_argument("--poll-seconds", type=int, default=60)
    add_limits(schedule)
    for name in ("status", "pending"):
        command = commands.add_parser(name)
        command.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    try:
        sources = load_sources()
        limits = {key: getattr(args, key) for key in DEFAULT_LIMITS if getattr(args, key, None) is not None}
        if args.command == "run":
            if args.source not in sources:
                parser.error(f"Unknown source: {args.source}")
            result = execute_source(sources[args.source], mode=args.mode, database=args.database,
                                    listing_ids=args.listing_id, limits=limits, model=args.model,
                                    collection_manifest=args.collection_manifest)
            print(json.dumps(result, indent=2))
            return {"succeeded": 0, "partial": 2, "failed": 1, "skipped": 3}[result["status"]]
        if args.command == "batch":
            from .recruitment_batch import run_batch
            report = run_batch(args, sources, STATE_ROOT)
            print(json.dumps(report, indent=2))
            outcome = report["result"]
            return {"succeeded": 0, "partial": 2, "failed": 1, "skipped": 3}[outcome["status"]] if outcome else 0
        if args.command == "dry-run":
            result = plan(sources, STATE_ROOT, utc_now(), selected=args.source, limits=limits, mode=args.mode,
                          listing_ids=args.listing_id, model=args.model, collection_manifest=args.collection_manifest)
        elif args.command == "status":
            if not 1 <= args.limit <= 100:
                parser.error("Choose a limit between 1 and 100")
            result = {"source_state": plan(sources, STATE_ROOT, utc_now())["sources"],
                      "recent_runs": list(reversed(read_runs(STATE_ROOT / "runs")[-args.limit:]))}
        elif args.command == "pending":
            if not 1 <= args.limit <= 100:
                parser.error("Choose a limit between 1 and 100")
            with closing(connect(args.database)) as db:
                result = pending_observations(db, args.limit)
        else:
            if args.poll_seconds < 1:
                parser.error("Polling interval must be positive")
            while True:
                result = tick(load_sources(), STATE_ROOT, args.database, limits=limits, model=args.model)
                if args.once:
                    break
                print(json.dumps(result), flush=True)
                time.sleep(args.poll_seconds)
        print(json.dumps(result, indent=2))
        if args.command == "schedule":
            statuses = {run["status"] for run in result["runs"]}
            return 1 if "failed" in statuses else 2 if "partial" in statuses else 0
        return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
