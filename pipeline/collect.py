"""Run offline or explicitly bounded recruitment collection and write one JSON manifest.

Inputs are CLI limits, the approved registry, and either local catalogue IDs
or a public source adapter. Output is a Stage 3-compatible collection handoff
under data/collection, plus a short stdout summary. Tests inject HTTP openers.
"""

import argparse  # Require a named execution mode and bound its input.
import json  # Preserve observations and results in a temporary ingestion manifest.
import os  # Publish the final manifest without replacing another run.
from pathlib import Path  # Keep new files separate from the original corpus.
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from uuid import uuid4  # Give each run a unique manifest name.

from .collection_http import CollectionError, live_opener, utc_now
from .document_download import content_directory, download_document, file_hash
from .source_registry import load_sources
from .scheduling import source_lock

from .ssc_live import discover_ssc
from .ssc_snapshot import DATA_ROOT, collect_snapshot
from .tnpsc_live import discover_tnpsc

OUTPUT_ROOT = DATA_ROOT / "collection"


def index_history(runs, source_key):
    """Index earlier observations and live validators from completed manifests."""
    listing_ids, attachment_ids, observed_urls, content_hashes = set(), set(), set(), set()
    prior_urls, prior_attachments = {}, {}
    for path in sorted(runs.glob("*.json")):
        if path.is_symlink():
            continue
        with path.open(encoding="utf-8") as file:
            run = json.load(file)
        if run["source_key"] != source_key:
            continue
        listing_ids.update(row["listing_id"] for row in run["listings"] if row.get("listing_id") is not None)
        for row in run["documents"]:
            identity = (row["listing_id"], row["attachment_id"])
            if all(identity):
                attachment_ids.add(identity)
            url = row.get("request_url")
            if url:
                observed_urls.add(url)
            if not row.get("content_sha256"):
                continue
            content_hashes.add(row["content_sha256"])
            if row["status"] == "already_known":
                # Older snapshot references never replace an established live response.
                if url:
                    prior_urls.setdefault(url, row)
                if all(identity):
                    prior_attachments.setdefault(identity, row)
            elif row["status"] in {"downloaded", "not_modified", "shared_url"}:
                prior_urls[url] = row
                if all(identity):
                    prior_attachments[identity] = row
    return listing_ids, attachment_ids, observed_urls, content_hashes, prior_urls, prior_attachments


def offline_document(document, data_root, verified_files):
    """Verify an existing PDF reference without copying it or changing the original."""
    path_value = document.get("local_path")
    sha256 = document.get("content_sha256")
    if not path_value or not sha256:
        raise CollectionError("missing_local_document", "Attachment has no local path or content fingerprint")
    candidate = Path(path_value)
    base = data_root.parent if candidate.parts[:1] == ("data",) else data_root
    path = (base / candidate).resolve()
    if not path.is_relative_to((data_root / "raw_pdfs").resolve()) or not path.is_file():
        raise CollectionError("missing_local_document", "PDF is missing or outside the offline raw PDF directory")
    if path not in verified_files:
        verified_files[path] = (file_hash(path), path.stat().st_size)
    actual_hash, size = verified_files[path]
    if actual_hash != sha256:
        raise CollectionError("content_conflict", "Local PDF does not match its catalogue SHA-256")
    return {"status": "already_known", "local_path": path_value, "media_type": "application/pdf",
            "content_sha256": actual_hash, "file_size": size}


def write_manifest(runs, manifest):
    """Write the JSON in the run directory and publish it once atomically."""
    key = manifest["started_at_utc"].replace(":", "") + "-" + manifest["run_id"]
    destination = runs / f"{key}.json"
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=runs, mode="w", encoding="utf-8", delete=False) as file:
            temporary_path = Path(file.name)
            json.dump(manifest, file, indent=2, ensure_ascii=False, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.link(temporary_path, destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return destination


def collect_documents(discovery, *, mode, root, data_root, max_documents, max_bytes, opener, started_at):
    """Preserve all observations while recording independent download results and counters."""
    if mode not in {"offline", "live"}:
        raise ValueError("collection mode must be offline or live")
    root = content_directory(root)
    runs = content_directory(root / "runs")
    blobs = root / "raw_blobs"
    known_listings, known_attachments, known_urls, known_hashes, prior_urls, prior_attachments = index_history(
        runs, discovery["source_key"]
    )
    documents = []
    errors = list(discovery["errors"])
    url_outcomes, verified_files = {}, {}
    hashes_seen = set()
    summary = dict.fromkeys((
        "listings_discovered", "known_listings", "attachments_discovered", "known_attachments",
        "known_url_observations", "documents_requested", "downloaded_documents", "already_known_documents",
        "duplicate_contents", "changed_documents", "failed_downloads", "skipped_records",
        "offline_reference_failures",
    ), 0)
    summary["listings_discovered"] = len(discovery["listings"])
    summary["skipped_records"] = discovery.get("skipped_listings", 0)
    stop_requests = False
    for listing in discovery["listings"]:
        key = listing.get("listing_id")
        summary["known_listings"] += key in known_listings
        for attachment in listing["documents"]:
            identity = (key, attachment.get("attachment_id"))
            source_url = attachment.get("document_url")
            metadata = attachment.get("metadata") or {}
            observed_url = (metadata.get("attachment_row") or {}).get("pdf_url") or source_url
            row = {
                "source_key": discovery["source_key"], "listing_id": key,
                "attachment_id": identity[1], "original_url": observed_url, "request_url": source_url,
                "original_filename": attachment.get("filename"),
                "language": metadata.get("language"),
                "canonical_text_path": attachment.get("canonical_text_path"),
                "collected_at": listing["collected_at"], "publication_date": listing.get("publication_date"),
                "error": None,
            }
            summary["attachments_discovered"] += 1
            summary["known_attachments"] += identity in known_attachments
            summary["known_url_observations"] += source_url is not None and (
                source_url in known_urls or source_url in url_outcomes
            )
            try:
                if mode == "offline":
                    row.update(offline_document(attachment, data_root, verified_files))
                elif not source_url:
                    row.update(status="skipped", error="No document URL was observed")
                elif source_url in url_outcomes:
                    # Reuse this run's success or failure for another observation of the same URL.
                    outcome = url_outcomes[source_url]
                    row.update(outcome)
                    if outcome["status"] != "failed":
                        row["status"] = "shared_url"
                elif stop_requests or summary["documents_requested"] >= max_documents:
                    row.update(status="skipped", error="Collection request budget or access stop reached")
                else:
                    summary["documents_requested"] += 1
                    try:
                        outcome = download_document(
                            source_url, blobs, opener=opener, max_bytes=max_bytes, previous=prior_urls.get(source_url)
                        )
                    except (CollectionError, OSError, ValueError) as error:
                        outcome = {"status": "failed", "error": str(error)}
                        errors.append({"code": getattr(error, "code", "download_error"), "message": str(error),
                                       "url": source_url})
                        summary["failed_downloads"] += 1
                        stop_requests = getattr(error, "code", "") in {
                            "access_restricted", "retry_later", "request_limit",
                        }
                    url_outcomes[source_url] = outcome
                    row.update(outcome)
            except (CollectionError, OSError) as error:
                row.update(status="failed", error=str(error))
                summary["offline_reference_failures"] += 1
                errors.append({"code": getattr(error, "code", "offline_reference_error"), "message": str(error)})

            content_hash = row.get("content_sha256")
            if content_hash:
                previous_url = prior_urls.get(source_url, {}).get("content_sha256")
                previous_attachment = prior_attachments.get(identity, {}).get("content_sha256")
                changed = any(previous and previous != content_hash for previous in (previous_url, previous_attachment))
                row["changed_content"] = changed if mode == "live" else False
                row["duplicate_content"] = bool(
                    row.get("duplicate_content") or content_hash in hashes_seen
                    or (mode == "live" and content_hash in known_hashes)
                )
                hashes_seen.add(content_hash)
                summary["changed_documents"] += row["status"] == "downloaded" and changed
                summary["duplicate_contents"] += row["duplicate_content"]
            summary["downloaded_documents"] += row["status"] == "downloaded"
            summary["already_known_documents"] += row["status"] in {"already_known", "shared_url", "not_modified"}
            summary["skipped_records"] += row["status"] == "skipped"
            row["processed_at_utc"] = utc_now()
            documents.append(row)

    status = ("partial" if discovery["listings"] else "failed") if errors else "succeeded"
    manifest = {
        "run_id": uuid4().hex, "source_key": discovery["source_key"], "mode": mode, "status": status,
        "started_at_utc": started_at, "finished_at_utc": utc_now(), "summary": summary,
        "errors": errors, "listings": discovery["listings"], "documents": documents,
        "pages_requested": discovery.get("pages_requested", 0),
    }
    return manifest, write_manifest(runs, manifest)


LIVE_ADAPTERS = {"ssc_snapshot": discover_ssc, "tnpsc_notifications": discover_tnpsc}


def run_collection(mode, *, source_key="ssc", root=OUTPUT_ROOT, data_root=DATA_ROOT, listing_ids=(),
                   max_listings=5, max_documents=1, max_pages=1, max_bytes=10 * 1024 * 1024, opener=None):
    """Run one collection, allowing injected transport only for tests or local integration."""
    started_at = utc_now()
    sources = load_sources()
    if mode == "offline":
        if source_key != "ssc":
            raise ValueError("Use a saved collection manifest to replay this source")
        try:
            discovery = collect_snapshot(sources, listing_ids, data_root)
        except (ValueError, OSError) as error:
            discovery = {"source_key": source_key, "status": "failed", "listings": [],
                         "errors": [{"code": "offline_catalogue_error", "message": str(error)}]}
    elif mode == "live":
        if not 0 <= max_documents <= 5 or not 1 <= max_bytes <= 50 * 1024 * 1024:
            raise ValueError("live limits are 0–5 documents and 1 byte–50 MiB per document")
        if not 1 <= max_listings <= 50 or not 1 <= max_pages <= 5:
            raise ValueError("live limits are 1–50 listings and 1–5 pages")
        try:
            source = sources.get(source_key, {})
            if not source.get("enabled"):
                raise CollectionError("source_disabled", f"{source_key} is disabled in the registry")
            if opener is None:
                # One robots check, at most two attempts for each page and unique document URL.
                opener = live_opener(urlsplit(source["listing_url"]).hostname, request_limit=1 + 2 * (max_pages + max_documents))
            adapter = LIVE_ADAPTERS.get(source["adapter_key"])
            if adapter is None:
                raise ValueError("No live adapter configured")
            discovery = adapter(sources, opener=opener, max_listings=max_listings, max_pages=max_pages)
        except (CollectionError, OSError, ValueError) as error:
            discovery = {"source_key": source_key, "status": "failed", "listings": [],
                         "errors": [{"code": getattr(error, "code", "collection_error"), "message": str(error)}]}
    else:
        raise ValueError("collection mode must be offline or live")
    return collect_documents(discovery, mode=mode, root=root, data_root=data_root,
                             max_documents=max_documents, max_bytes=max_bytes, opener=opener,
                             started_at=started_at)


def main():
    """Expose offline listing IDs and explicitly bounded live collection."""
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    offline = modes.add_parser("offline")
    offline.add_argument("listing_ids", nargs="+")
    live = modes.add_parser("live")
    live.add_argument("--max-listings", type=int, default=5)
    live.add_argument("--max-documents", type=int, default=1)
    live.add_argument("--max-pages", type=int, default=1)
    live.add_argument("--max-bytes", type=int, default=10 * 1024 * 1024)
    args = vars(parser.parse_args())
    try:
        # Standalone manual collection shares the orchestrator's lock, too.
        with source_lock(DATA_ROOT / "pipeline" / "locks" / "ssc.lock") as acquired:
            if not acquired:
                print(json.dumps({"source_key": "ssc", "status": "skipped", "reason": "overlap"}))
                return 3
            manifest, path = run_collection(**args)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    # Print counters and errors separately from the longer provenance in the manifest.
    fields = ("source_key", "mode", "status", "started_at_utc", "finished_at_utc",
              "pages_requested", "summary", "errors")
    print(json.dumps({**{field: manifest[field] for field in fields}, "manifest": str(path)}, indent=2))
    return {"succeeded": 0, "partial": 2, "failed": 1}[manifest["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
