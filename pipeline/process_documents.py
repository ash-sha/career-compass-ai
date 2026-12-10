"""Process bounded Stage 5 manifest PDFs into reusable page and canonical artifacts.

Input is one or more local collection manifests plus the existing source registry.
The CLI writes a processing manifest with one result per observation. Content
artifacts are reusable by SHA-256 and configuration, outside the historic corpus.
"""

import argparse  # Accept explicit input manifests and a small optional OCR budget.
import hashlib  # Compute stable output keys from PDF content and recipe.
import json  # Read collection observations and write structured artifacts.
import re  # Validate collection keys and detect layout cues.
from pathlib import Path  # Restrict PDF reads and derived writes to their intended roots.
from tempfile import mkdtemp  # Give each new derivation its own non-overwriting directory.

from .collection_http import utc_now
from .document_classification import classify_document
from .document_download import content_directory, file_hash
from .historical_text import historical_pages, read_ssc_history
from .pdf_pages import clean_text, extract_layout, image_pages, needs_ocr, ocr_page, physical_page_count, printed_page
from .source_registry import load_sources
from .ssc_snapshot import DATA_ROOT

PROCESSOR_VERSION = "stage6-poppler-v2"
OUTPUT_ROOT = DATA_ROOT / "processing"
COLLECTED_STATUSES = {"already_known", "downloaded", "not_modified", "shared_url"}


def checked_pdf(document, data_root):
    """Resolve a collected PDF and verify the SHA-256 before trusting any prior text."""
    if document.get("media_type") != "application/pdf":
        raise ValueError("Only collected PDF documents are supported")
    expected_hash = document.get("content_sha256")
    if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        raise ValueError("Missing or invalid collection SHA-256")
    location = document.get("local_path")
    if not isinstance(location, str) or not location:
        raise ValueError("Missing collected PDF path")
    path = (data_root.parent / location).resolve()
    roots = [data_root / "raw_pdfs", data_root / "collection" / "raw_blobs"]
    if not any(path.is_relative_to(root.resolve()) for root in roots) or not path.is_file():
        raise ValueError("Collected PDF is missing or outside approved raw directories")
    if file_hash(path) != expected_hash:
        raise ValueError("Collected PDF SHA-256 does not match the manifest")
    with path.open("rb") as file:
        if not file.read(5) == b"%PDF-":
            raise ValueError("Collected bytes lack a PDF header")
    return path, expected_hash


def cache_key(pdf_hash, inputs, ocr_settings):
    """Key processing on content, recipe, OCR policy and reusable input bytes."""
    digest = hashlib.sha256()
    # Hash actual historical files so a stale or edited text input cannot hit a prior cache.
    reused_hashes = {kind: file_hash(Path(path)) for kind, path in inputs["paths"].items()}
    specification = {
        "processor_version": PROCESSOR_VERSION, "sha256": pdf_hash,
        "ocr_settings": ocr_settings, "historical_inputs": reused_hashes,
    }
    digest.update(json.dumps(specification, sort_keys=True).encode("utf-8"))
    return digest.hexdigest()


def read_cached(artifacts, key, count):
    """Find a complete derivative and verify its text artifacts before reusing it."""
    for directory in sorted(artifacts.glob(f"{key}-*"), reverse=True):
        if directory.is_symlink():
            continue
        metadata = directory / "artifact.json"
        try:
            result = json.loads(metadata.read_text(encoding="utf-8"))
            page_path = directory / "pages.json"
            canonical = directory / "canonical.txt"
            if (result["status"] != "complete" or result["page_count"] != count
                    or result["page_artifact_sha256"] != file_hash(page_path)
                    or result["canonical_sha256"] != file_hash(canonical)):
                continue
            pages = json.loads(page_path.read_text(encoding="utf-8"))
            if [page["pdf_page"] for page in pages] != list(range(1, count + 1)):
                continue
            return result, pages, directory
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def page_record(number, raw_embedded, raw_selected, method, pdf_has_image):
    """Preserve untouched extraction, cleaned text, layout warnings and both page labels."""
    embedded = clean_text(raw_embedded)
    text = clean_text(raw_selected)
    ocr_needed = needs_ocr(embedded)
    quality = "usable_embedded_text"
    warnings = []
    if not embedded.strip():
        quality = "image_only" if pdf_has_image else "no_embedded_text"
    elif ocr_needed:
        quality = "sparse_or_suspicious_embedded_text"
    if method in {"ocr", "tesseract"}:
        warnings.append("ocr_verify_numbers_dates_titles_and_table_relationships")
    elif ocr_needed:
        warnings.append("ocr_required_but_unavailable_or_not_run")
    # Wide internal gaps or parallel amendment headings suggest layout relationships.
    spaced_rows = sum(bool(re.search(r"\S {3,}\S", line)) for line in text.splitlines())
    if spaced_rows >= 4 or re.search(r"\bread\s+as\b", text, re.IGNORECASE):
        warnings.append("layout_or_table_review_original_pdf")
    return {
        "pdf_page": number, "printed_page": printed_page(text),
        "embedded_quality": quality, "ocr_needed": ocr_needed, "method": method,
        "raw_embedded_text": raw_embedded, "raw_selected_text": raw_selected,
        "text": text, "warnings": warnings,
    }


def derive_pages(path, count, inputs, remaining_ocr, language):
    """Choose reusable text first, then embedded text and optional bounded OCR."""
    embedded = inputs["embedded"]
    warnings = list(inputs["warnings"])
    if embedded is None:
        embedded, diagnostics = extract_layout(path, count)
        if diagnostics:
            warnings.append("poppler_extraction_diagnostics")
    images = set()
    if any(not clean_text(raw).strip() for raw in embedded):
        try:
            images = image_pages(path)
        except ValueError:
            warnings.append("image_detection_unavailable")

    pages, errors = [], []
    historical = inputs["canonical"]
    for number, raw_embedded in enumerate(embedded, start=1):
        raw, method = raw_embedded, "embedded_text"
        if historical is not None:
            chosen = historical[number - 1]
            raw, method = chosen["raw_text"], chosen["method"]
        elif needs_ocr(clean_text(raw_embedded)):
            if number in inputs["ocr"]:
                raw, method = inputs["ocr"][number], "ocr"
            elif remaining_ocr[0] > 0:
                remaining_ocr[0] -= 1  # Count every attempted rasterization, including tool failures.
                try:
                    ocr = ocr_page(path, number, language)
                    if not clean_text(ocr).strip():
                        raise ValueError("Tesseract returned empty text")
                    raw, method = ocr, "tesseract"
                except (OSError, ValueError) as error:
                    errors.append({"pdf_page": number, "message": str(error)})
        pages.append(page_record(number, raw_embedded, raw, method, number in images))
    return pages, warnings, errors


def write_artifact(artifacts, key, pages, count, inputs, warnings, errors):
    """Save an independent derivative without modifying prior canonical or raw text."""
    directory = Path(mkdtemp(prefix=f"{key}-", dir=artifacts))
    canonical = directory / "canonical.txt"
    page_path = directory / "pages.json"
    canonical.write_text("".join(
        f'{"=" * 72}\nPAGE {page["pdf_page"]}\nTEXT SOURCE: {page["method"]}\n{"=" * 72}\n'
        f'{page["text"]}\n' for page in pages
    ), encoding="utf-8")
    page_path.write_text(json.dumps(pages, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    missing = any(
        not page["text"].strip() or "ocr_required_but_unavailable_or_not_run" in page["warnings"]
        for page in pages
    )
    result = {
        "status": "partial" if missing or errors else "complete",
        "page_count": count, "warnings": warnings, "errors": errors,
        "historical_inputs": inputs["paths"], "processor_version": PROCESSOR_VERSION,
        "canonical_sha256": file_hash(canonical), "page_artifact_sha256": file_hash(page_path),
    }
    # This completion marker is written last. An interrupted derivative cannot be reused.
    (directory / "artifact.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result, directory


def process_document(document, *, data_root, artifacts, history, remaining_ocr, ocr_settings):
    """Return one provenance-bearing result for a collected PDF observation."""
    context = {field: document.get(field) for field in (
        "source_key", "listing_id", "attachment_id", "content_sha256", "media_type",
        "original_url", "local_path", "collected_at", "publication_date", "collection_run_id",
        "listing_title", "collection_manifest", "language",
    )}
    try:
        path, sha256 = checked_pdf(document, data_root)
        count = physical_page_count(path)
        inputs = historical_pages(data_root, history, document, path, sha256, count)
        key = cache_key(sha256, inputs, ocr_settings)
        cached = read_cached(artifacts, key, count)
        if cached:
            result, pages, directory = cached
            mode = "artifact_reused"
        else:
            pages, warnings, errors = derive_pages(path, count, inputs, remaining_ocr, ocr_settings["language"])
            result, directory = write_artifact(artifacts, key, pages, count, inputs, warnings, errors)
            mode = "historical_canonical_reused" if inputs["canonical"] is not None else "fresh_derivative"
        classification = classify_document(pages, document.get("listing_title"))
        if document.get("language") == "ta":
            classification["route"] = "manual_review"
            classification["warnings"].append("tamil_document_review_required")
        return {
            **context, **result, "document_format": "pdf", "processing_mode": mode,
            "warnings": sorted(set(result["warnings"] + inputs["warnings"])),
            "observation_historical_inputs": inputs["paths"],
            "canonical_text_path": str(directory / "canonical.txt"),
            "page_artifact_path": str(directory / "pages.json"), "classification": classification,
            "review_status": "review_required",
            "page_methods": {method: sum(page["method"] == method for page in pages)
                             for method in sorted({page["method"] for page in pages})},
            "page_warnings": [{"pdf_page": page["pdf_page"], "warnings": page["warnings"]}
                              for page in pages if page["warnings"]],
        }
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {
            **context, "status": "failed", "processing_mode": None, "document_format": None,
            "page_count": None, "canonical_text_path": None, "page_artifact_path": None,
            "review_status": "review_required", "classification": classify_document([]),
            "warnings": [], "errors": [{"message": str(error)}],
        }


def process_manifests(manifest_paths, *, output_root=OUTPUT_ROOT, data_root=DATA_ROOT,
                      max_documents=12, ocr_budget=0, language="eng+hin", selected_documents=None):
    """Process a bounded set of collection observations and write a run summary."""
    if not 1 <= max_documents <= 20 or not 0 <= ocr_budget <= 5:
        raise ValueError("Choose 1–20 documents and an OCR budget of 0–5 pages")
    if not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*", language):
        raise ValueError("OCR language must be a Tesseract code such as eng or eng+hin")
    sources = load_sources()
    root = content_directory(output_root)
    artifacts = content_directory(root / "artifacts")
    runs = content_directory(root / "runs")
    # A missing historical catalogue disables reuse without blocking fresh extraction.
    history, run_warnings = {}, []
    if (data_root / "ssc_pdf_catalogue.csv").is_file():
        try:
            history = read_ssc_history(data_root)
        except (OSError, ValueError) as error:
            run_warnings.append(f"Historical catalogues could not be loaded: {error}")
    started = utc_now()
    remaining_ocr = [ocr_budget]
    ocr_settings = {"budget": ocr_budget, "language": language}
    results, errors = [], []
    skipped = 0
    for location in manifest_paths:
        try:
            manifest = json.loads(Path(location).read_text(encoding="utf-8"))
            source = manifest["source_key"]
            if source not in sources:
                raise ValueError(f"Unknown source in manifest: {source}")
            listing_titles = {listing["listing_id"]: listing["title"] for listing in manifest["listings"]
                              if listing.get("listing_id") is not None}
            for document in manifest["documents"]:
                identity = (document["listing_id"], document["attachment_id"])
                if selected_documents is not None and identity not in selected_documents:
                    continue
                if document["status"] not in COLLECTED_STATUSES or len(results) >= max_documents:
                    skipped += 1
                    continue
                if document.get("source_key") != source:
                    errors.append({"manifest": str(location), "message": "Document source differs from collection source"})
                    continue
                observation = {
                    **document, "collection_run_id": manifest["run_id"],
                    "collection_manifest": str(location),
                    "listing_title": listing_titles.get(document.get("listing_id")),
                }
                results.append(process_document(
                    observation, data_root=data_root, artifacts=artifacts, history=history,
                    remaining_ocr=remaining_ocr, ocr_settings=ocr_settings,
                ))
        except (OSError, ValueError, KeyError, TypeError) as error:
            errors.append({"manifest": str(location), "message": str(error)})
    counts = {status: sum(result["status"] == status for result in results)
              for status in ("complete", "partial", "failed")}
    status = "succeeded"
    if errors or counts["failed"] or counts["partial"]:
        status = "partial" if counts["complete"] or counts["partial"] else "failed"
    run = {
        "status": status, "started_at_utc": started, "finished_at_utc": utc_now(),
        "processor_version": PROCESSOR_VERSION, "ocr_settings": ocr_settings,
        "ocr_pages_attempted": ocr_budget - remaining_ocr[0], "summary": counts,
        "skipped": skipped, "errors": errors, "warnings": run_warnings, "documents": results,
    }
    # Exclusive create preserves every prior run and per-observation provenance.
    with (runs / (started.replace(":", "") + ".json")).open("x", encoding="utf-8") as output:
        json.dump(run, output, indent=2, ensure_ascii=False)
        output.write("\n")
        return run, Path(output.name)


def main():
    """Print a compact processing summary, with a linkable manifest path."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", type=Path, nargs="+")
    parser.add_argument("--max-documents", type=int, default=12)
    parser.add_argument("--ocr-pages", type=int, default=0)
    parser.add_argument("--ocr-language", default="eng+hin")
    args = parser.parse_args()
    try:
        run, path = process_manifests(args.manifests, max_documents=args.max_documents,
                                      ocr_budget=args.ocr_pages, language=args.ocr_language)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({"status": run["status"], "summary": run["summary"], "skipped": run["skipped"],
                      "ocr_pages_attempted": run["ocr_pages_attempted"], "manifest": str(path),
                      "documents": [{"attachment_id": d["attachment_id"], "status": d["status"],
                                     "mode": d["processing_mode"], "pages": d["page_count"],
                                     "category": d["classification"]["category"]} for d in run["documents"]]},
                     indent=2))
    return {"succeeded": 0, "partial": 2, "failed": 1}[run["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
