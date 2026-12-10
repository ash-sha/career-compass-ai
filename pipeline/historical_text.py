"""Validate SSC notebook output before reusing canonical, embedded or OCR text.

Inputs are a verified PDF path/hash, its collection observation, and the
preserved SSC metadata. The processor consumes page blocks and warnings.
No historical files are written. Other publishers can use fresh extraction.
"""

from pathlib import Path  # Resolve old catalogue-relative paths safely.

from .pdf_pages import clean_text, read_legacy_pages
from .ssc_snapshot import catalogue_rows  # Reuse UTF-8 CSV loading and column checks.


def read_ssc_history(data_root):
    """Load the four relevant preserved catalogues once per processing run."""
    columns = {
        "pdf": {"attachment_id", "notice_id", "local_pdf_path", "pdf_sha256"},
        "canonical_document": {"attachment_id", "local_pdf_path", "canonical_text_path", "total_pages", "canonical_status"},
        "canonical_page": {"attachment_id", "local_pdf_path", "canonical_text_path", "page_number", "final_text_source"},
        "page_text": {"attachment_id", "local_pdf_path", "page_number", "text_output_path", "ocr_text_path", "ocr_status"},
    }
    grouped = {}
    for name, required in columns.items():
        rows = catalogue_rows(data_root, f"ssc_{name}_catalogue.csv", required)
        by_attachment = {}
        for row in rows:
            by_attachment.setdefault(row["attachment_id"], []).append(row)
        grouped[name] = by_attachment
    return grouped


def original_text_path(data_root, location, folder):
    """Resolve a historical text path strictly below its preserved SSC folder."""
    if not location:
        raise ValueError("Historical text path is missing")
    path = (data_root.parent / location).resolve()
    if not path.is_relative_to((data_root / folder / "ssc").resolve()) or not path.is_file():
        raise ValueError("Historical text file is missing or outside its expected folder")
    return path


def page_rows(rows, pdf_location, count):
    """Index catalogue page rows only when the PDF path and physical sequence agree."""
    numbered = {}
    for row in rows:
        page = int(row["page_number"])
        if row["local_pdf_path"] != pdf_location or page in numbered:
            raise ValueError("Historical page catalogue has mismatched or duplicate page lineage")
        numbered[page] = row
    if set(numbered) != set(range(1, count + 1)):
        raise ValueError("Historical page catalogue does not cover every physical page")
    return numbered


def historical_pages(data_root, history, document, path, sha256, count):
    """Return validated candidate reuse inputs and explain unavailable historical text."""
    inputs = {"embedded": None, "canonical": None, "ocr": {}, "paths": {}, "warnings": []}
    key = document.get("attachment_id")
    if document["source_key"] != "ssc" or key not in history.get("pdf", {}):
        return inputs
    rows = history["pdf"][key]
    expected = [row for row in rows if row["notice_id"] == document.get("listing_id")
                and row["pdf_sha256"] == sha256
                and (data_root.parent / row["local_pdf_path"]).resolve() == path]
    if len(expected) != 1:
        inputs["warnings"].append("historical_pdf_lineage_unverified")
        return inputs
    pdf_location = expected[0]["local_pdf_path"]
    try:
        original = page_rows(history["page_text"].get(key, []), pdf_location, count)
    except ValueError:
        original = {}
        inputs["warnings"].append("historical_page_catalogue_unverified")

    # OCR text is tied to both the validated attachment and the numbered extraction row.
    for page, row in original.items():
        if row["ocr_status"] not in {"completed", "already_exists"}:
            continue
        try:
            text_path = original_text_path(data_root, row["ocr_text_path"], "ocr_text")
            text = text_path.read_text(encoding="utf-8")
            if clean_text(text).strip():
                inputs["ocr"][page] = text
                inputs["paths"][f"ocr:{page}"] = str(text_path)
        except (OSError, ValueError):
            inputs["warnings"].append(f"historical_ocr_unavailable_page_{page}")

    # Reuse raw embedded text if its page boundaries and the catalogue agree.
    if original:
        try:
            locations = {row["text_output_path"] for row in original.values()}
            if len(locations) != 1:
                raise ValueError("Historical embedded paths disagree")
            text_path = original_text_path(data_root, locations.pop(), "extracted_text")
            inputs["embedded"] = [page["raw_text"] for page in read_legacy_pages(
                text_path.read_text(encoding="utf-8"), count
            )]
            inputs["paths"]["embedded"] = str(text_path)
        except (OSError, ValueError):
            inputs["warnings"].append("historical_embedded_text_unavailable")

    try:
        documents = history["canonical_document"].get(key, [])
        if len(documents) != 1:
            raise ValueError("Expected one historical canonical document record")
        record = documents[0]
        if (record["local_pdf_path"] != pdf_location or int(record["total_pages"]) != count
                or record["canonical_status"] != "complete"):
            raise ValueError("Historical canonical record is incomplete or mismatched")
        canonical = page_rows(history["canonical_page"].get(key, []), pdf_location, count)
        location = record["canonical_text_path"]
        if document.get("canonical_text_path") and document["canonical_text_path"] != location:
            raise ValueError("Collection canonical path differs from processing catalogue")
        text_path = original_text_path(data_root, location, "canonical_text")
        blocks = read_legacy_pages(text_path.read_text(encoding="utf-8"), count)
        for page, block in enumerate(blocks, start=1):
            row = canonical[page]
            method = block["method"]
            text = clean_text(block["raw_text"]).strip()
            if (not text or row["canonical_text_path"] != location
                    or method != row["final_text_source"] or method not in {"ocr", "embedded_text"}):
                raise ValueError("Historical canonical page method, contents or path could not be verified")
            if method == "ocr":
                raw = inputs["ocr"].get(page)
            else:
                raw = inputs["embedded"][page - 1] if inputs["embedded"] is not None else None
            if raw is None or clean_text(raw).strip() != text:
                raise ValueError("Historical canonical page disagrees with the recorded extraction output")
        inputs["canonical"] = blocks
        inputs["paths"]["canonical"] = str(text_path)
    except (OSError, ValueError):
        inputs["warnings"].append("historical_canonical_not_reused")
    return inputs
