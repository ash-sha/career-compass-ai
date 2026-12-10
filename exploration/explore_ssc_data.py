"""Inspect the preserved SSC snapshot from any working directory.

Inputs are the existing local CSVs, PDFs, text and indexes under data/.
The script prints inventory and lineage as JSON. It performs read-only file
operations and uses no external packages, network calls or OCR engine.
The optional Stage 2 fixture file supplies the sample attachment IDs.
"""

import csv  # Read the existing catalogue rows by column name.
import hashlib  # Fingerprint the bytes of each PDF.
import json  # Print the findings and read the reference fixture.
import re  # Locate page markers in the canonical TXT files.
import sqlite3  # Inspect index snapshots without opening them for writing.
from collections import Counter, defaultdict  # Count records and group duplicates.
from pathlib import Path  # Resolve preserved paths relative to the repository.

ROOT = Path(__file__).resolve().parents[1]  # Locate the root from this script.
DATA = ROOT / "data"  # All source material stays in the existing corpus.
PAGE_MARKER = re.compile(r"^PAGE[ \t]+(\d+)[ \t]*$", re.MULTILINE)
FIXTURE = Path(__file__).with_name("ssc_reference_fixtures.json")


def read_catalogue(name):
    """Read the named SSC catalogue, including an optional UTF-8 BOM."""
    path = DATA / f"ssc_{name}.csv"  # Resolve the catalogue filename.
    with path.open(encoding="utf-8-sig", newline="") as catalogue:
        return list(csv.DictReader(catalogue))  # Keep all original rows.


def sha256(path):
    """Return a SHA-256 fingerprint from a file without loading it all at once."""
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def missing_count(rows, field):
    """Count blank values and the literal null markers used in the snapshot."""
    return sum(row[field].strip().lower() in {"", "null", "nan"} for row in rows)


def group_by(rows, field):
    """Index rows by a field while keeping multiple rows for the same value."""
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return groups


def relative_paths(folder, pattern):
    """List matching file paths relative to the repository root."""
    return sorted(path.relative_to(ROOT).as_posix() for path in folder.glob(pattern) if path.is_file())


def inspect_indexes():
    """Read index schemas without replaying WAL or creating journal files."""
    indexes = {}
    for path in sorted(DATA.rglob("*.sqlite3")):
        # Immutable mode shows the base file. An existing WAL can contain more rows.
        with sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True) as database:
            tables = database.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        relative = path.relative_to(ROOT).as_posix()
        indexes[relative] = {
            "tables": [row[0] for row in tables],
            "wal_present": Path(f"{path}-wal").is_file(),
            "shm_present": Path(f"{path}-shm").is_file(),
        }
    return indexes


def main():
    """Measure the whole snapshot and show exact paths for selected documents."""
    notices = read_catalogue("notice_catalogue")  # One row per collected listing.
    attachments = read_catalogue("pdf_catalogue")  # Several attachments can share a listing.
    embedded = read_catalogue("document_text_catalogue")  # Embedded extraction per attachment.
    pages = read_catalogue("page_text_catalogue")  # Embedded/OCR quality per attachment page.
    canonical = read_catalogue("canonical_document_catalogue")  # Merged text paths.
    canonical_pages = read_catalogue("canonical_page_catalogue")  # Chosen text source per page.
    classifications = read_catalogue("llm_document_classification")  # Existing draft labels.

    # Separate catalogue identity from physical paths and content identity.
    attachments_by_path = group_by(attachments, "local_pdf_path")
    paths_by_hash = defaultdict(list)
    pdf_paths = relative_paths(DATA / "raw_pdfs", "*/*.pdf")
    for pdf_path in pdf_paths:
        paths_by_hash[sha256(ROOT / pdf_path)].append(pdf_path)
    actual_hashes = {
        path: fingerprint for fingerprint, paths in paths_by_hash.items() for path in paths
    }
    duplicate_hashes = {
        key: [attachments_by_path[path] for path in paths]
        for key, paths in paths_by_hash.items()
        if len(paths) > 1
    }

    # Verify each document-level path independently, including the embedded text.
    path_checks = (
        (attachments, "local_pdf_path"),
        (embedded, "text_output_path"),
        (canonical, "canonical_text_path"),
    )
    missing_paths = {
        field: sorted({row[field] for row in rows if not row[field] or not (ROOT / row[field]).is_file()})
        for rows, field in path_checks
    }
    canonical_paths = relative_paths(DATA / "canonical_text", "*/*.txt")
    page_counts = {}
    nonsequential_files = []
    for path in canonical_paths:
        # Physical PDF page numbers should be one-based and consecutive.
        numbers = [int(number) for number in PAGE_MARKER.findall((ROOT / path).read_text(encoding="utf-8"))]
        page_counts[path] = len(numbers)
        if numbers != list(range(1, len(numbers) + 1)):
            nonsequential_files.append(path)

    # Compare OCR references with files to find stale or missing output paths.
    ocr_paths = set(relative_paths(DATA / "ocr_text", "*/*.txt"))
    image_paths = set(relative_paths(DATA / "ocr_images", "*/*.png"))
    referenced_ocr = {row["ocr_text_path"] for row in pages if row["ocr_text_path"]}
    referenced_images = {row["ocr_image_path"] for row in pages if row["ocr_image_path"]}
    notice_dates = sorted(row["notice_created_at"] for row in notices if row["notice_created_at"])
    retrieval_times = sorted(row["retrieved_at_utc"] for row in notices if row["retrieved_at_utc"])
    inventory = {
        "sources": dict(Counter(row["source"] for row in notices)),
        "notice_rows": len(notices),
        "attachment_rows": len(attachments),
        "unique_attachment_ids": len({row["attachment_id"] for row in attachments}),
        "pdf_files": len(pdf_paths),
        "unique_pdf_hashes": len(paths_by_hash),
        "hash_mismatches": sum(
            actual_hashes.get(row["local_pdf_path"]) != row["pdf_sha256"] for row in attachments
        ),
        "pdfs_without_catalogue_paths": sorted(set(pdf_paths) - attachments_by_path.keys()),
        "canonical_txt_files": len(canonical_paths),
        "unpaired_pdf_stems": sorted({Path(p).stem for p in pdf_paths} - {Path(p).stem for p in canonical_paths}),
        "unpaired_canonical_stems": sorted({Path(p).stem for p in canonical_paths} - {Path(p).stem for p in pdf_paths}),
        "embedded_txt_files": len(relative_paths(DATA / "extracted_text", "*/*.txt")),
        "ocr_txt_files": len(ocr_paths),
        "ocr_png_files": len(image_paths),
        "distinct_referenced_ocr_txt": len(referenced_ocr),
        "unreferenced_ocr_txt": len(ocr_paths - referenced_ocr),
        "missing_referenced_ocr_txt": sorted(referenced_ocr - ocr_paths),
        "distinct_referenced_ocr_png": len(referenced_images),
        "unreferenced_ocr_png": len(image_paths - referenced_images),
        "missing_referenced_ocr_png": sorted(referenced_images - image_paths),
        "document_metadata_rows": len(embedded),
        "canonical_document_rows": len(canonical),
        "page_metadata_rows": len(pages),
        "canonical_page_rows": len(canonical_pages),
        "physical_canonical_page_markers": sum(page_counts.values()),
        "nonsequential_canonical_files": nonsequential_files,
        "canonical_page_sources": dict(Counter(row["final_text_source"] for row in canonical_pages)),
        "embedded_page_quality": dict(Counter(row["text_quality"] for row in pages)),
        "notice_date_range_utc": [notice_dates[0], notice_dates[-1]],
        "retrieval_time_range_utc": [retrieval_times[0], retrieval_times[-1]],
        "headline_labels": dict(Counter(row["document_type_rule_based"] for row in notices)),
        "llm_classification_rows": len(classifications),
        "llm_label_counts": dict(Counter(row["document_type"] for row in classifications)),
        "llm_needs_review": sum(row["needs_human_review"] == "True" for row in classifications),
        "llm_missing_notice_ids": missing_count(classifications, "notice_id"),
        "missing_notice_metadata": {
            field: missing_count(notices, field)
            for field in ("exam_id_from_source", "start_date_from_api", "end_date_from_api", "redirect_url")
        },
        "missing_attachment_urls": missing_count(attachments, "pdf_url"),
        "missing_catalogue_paths": missing_paths,
        "metadata_files": relative_paths(DATA, "*.csv"),
        "indexes": inspect_indexes(),
    }

    # Join sampled documents by attachment ID. A notice headline alone is not a key.
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    by_attachment = group_by(attachments, "attachment_id")
    embedded_by_attachment = group_by(embedded, "attachment_id")
    canonical_by_attachment = group_by(canonical, "attachment_id")
    pages_by_attachment = group_by(pages, "attachment_id")
    notices_by_id = group_by(notices, "notice_id")
    lineage = {}
    for name, sample in fixture["documents"].items():
        attachment_id = sample["attachment_id"]
        attachment, = by_attachment[attachment_id]
        notice, = notices_by_id[attachment["notice_id"]]
        embedded_row, = embedded_by_attachment[attachment_id]
        canonical_row, = canonical_by_attachment[attachment_id]
        pdf_path = attachment["local_pdf_path"]
        canonical_path = canonical_row["canonical_text_path"]
        lineage[name] = {
            "original_filename": attachment["original_filename"],
            "source": notice["source"],
            "listing_title": notice["headline"],
            "listing_url": notice["parent_url"],
            "observed_pdf_url": attachment["pdf_url"],
            "notice_id": notice["notice_id"],
            "attachment_id": attachment_id,
            "listing_created_at": notice["notice_created_at"],
            "retrieved_at": notice["retrieved_at_utc"],
            "pdf_path": pdf_path,
            "sha256": actual_hashes[pdf_path],
            "embedded_text_path": embedded_row["text_output_path"],
            "canonical_text_path": canonical_path,
            "physical_pages": page_counts[canonical_path],
            "ocr_text_by_pdf_page": {
                row["page_number"]: row["ocr_text_path"]
                for row in pages_by_attachment[attachment_id]
                if row["ocr_text_path"]
            },
        }

    # Print observables, keeping the original catalogue metadata visible for audit.
    print(json.dumps({
        "inventory": inventory,
        "shared_local_paths": {
            path: rows for path, rows in attachments_by_path.items() if len(rows) > 1
        },
        "byte_duplicate_groups": duplicate_hashes,
        "sample_lineage": lineage,
    }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()  # Only run the report when called as a script.
