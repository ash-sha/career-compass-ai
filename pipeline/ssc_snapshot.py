"""Read selected historical SSC listings and emit the common adapter result.

Inputs are the registry and three preserved SSC catalogues under data/.
The module joins listing ID to attachment rows and attachment ID to canonical
text. It prints JSON for selected IDs and never writes files or opens URLs.
Future ingestion can call collect_snapshot instead of parsing CLI output.
"""

import argparse  # Require explicit historical listing IDs at the CLI.
import csv  # Read the existing source, PDF and canonical-text catalogues.
import json  # Print the validated observation result.
from pathlib import Path  # Resolve the default data root regardless of working directory.

from .adapter_contract import validate_adapter_result
from .source_registry import load_sources

DATA_ROOT = Path(__file__).resolve().parents[1] / "data"


def catalogue_rows(data_root, filename, required_columns):
    """Read a preserved catalogue and reject absent columns before mapping it."""
    path = data_root / filename
    with path.open(encoding="utf-8-sig", newline="") as catalogue:
        reader = csv.DictReader(catalogue)
        missing_columns = required_columns - set(reader.fieldnames or ())
        if missing_columns:
            raise ValueError(f"{filename} is missing columns: {', '.join(sorted(missing_columns))}")
        return list(reader)


def observed_value(value):
    """Convert catalogue blanks and null markers to None, keeping observed text."""
    if value is None or value.strip().lower() in {"", "null", "nan"}:
        return None
    return value  # Compare a stripped copy above, but preserve the original observed spelling.


def observed_url(value):
    """Escape legacy literal spaces for URL syntax while retaining the raw URL in metadata."""
    text = observed_value(value)
    return None if text is None else text.strip().replace(" ", "%20")


def map_document(attachment, canonical):
    """Map one attachment and its optional canonical TXT without merging shared content."""
    return {
        "attachment_id": observed_value(attachment["attachment_id"]),
        "document_url": observed_url(attachment["pdf_url"]),
        "filename": observed_value(attachment["original_filename"]),
        "media_type": observed_value(attachment["attachment_type"]),
        "local_path": observed_value(attachment["local_pdf_path"]),
        "canonical_text_path": observed_value(canonical["canonical_text_path"]) if canonical else None,
        "content_sha256": observed_value(attachment["pdf_sha256"]),
        # Preserve download metadata and the raw URL exactly as observed in the historical catalogue.
        "metadata": {"attachment_row": attachment, "canonical_row": canonical},
    }


def map_listing(notice, documents):
    """Keep discovery data separate from publication and recruitment conclusions."""
    return {
        "listing_id": notice["notice_id"],
        "title": notice["headline"],
        "listing_url": None,  # parent_url is the board, not a historical permalink for this listing.
        "publication_date": None,  # The API record creation timestamp is not an issuer date.
        "collected_at": notice["retrieved_at_utc"],
        "application_urls": [],  # redirect_url has no confirmed application-link semantics.
        "documents": documents,
        "metadata": {"notice_row": notice},  # Includes the observed board URL, API and headline hints.
    }


def collect_snapshot(sources, listing_ids, data_root=DATA_ROOT):
    """Return validated offline observations for the requested SSC listing IDs in input order."""
    source = sources.get("ssc")
    if source is None or source["adapter_key"] != "ssc_snapshot" or source["source_type"] != "offline_snapshot":
        raise ValueError("SSC must be registered with the ssc_snapshot offline adapter")
    if not source["enabled"]:
        raise ValueError("SSC snapshot source is disabled")
    requested = set(listing_ids)
    if not requested or len(requested) != len(listing_ids):
        raise ValueError("supply one or more distinct SSC listing IDs")

    notice_rows = catalogue_rows(data_root, "ssc_notice_catalogue.csv", {
        "source", "notice_id", "headline", "retrieved_at_utc", "attachment_count",
    })
    notices = {}
    for notice in notice_rows:
        key = notice["notice_id"]
        if key not in requested:
            continue
        if notice["source"] != "SSC" or key in notices:
            raise ValueError(f"invalid source or repeated notice ID: {key}")
        notices[key] = notice
    missing = requested - notices.keys()
    if missing:
        raise ValueError(f"SSC listing IDs not found: {', '.join(sorted(missing))}")

    attachment_rows = catalogue_rows(data_root, "ssc_pdf_catalogue.csv", {
        "source", "notice_id", "attachment_id", "pdf_url", "original_filename",
        "attachment_type", "local_pdf_path", "pdf_sha256",
    })
    # Index only the attachment rows related to selected listings.
    selected_attachments = [row for row in attachment_rows if row["notice_id"] in requested]
    attachment_ids = {row["attachment_id"] for row in selected_attachments if observed_value(row["attachment_id"])}
    canonical_rows = catalogue_rows(data_root, "ssc_canonical_document_catalogue.csv", {
        "attachment_id", "local_pdf_path", "canonical_text_path",
    })
    canonical_by_attachment = {}
    for row in canonical_rows:
        attachment_id = row["attachment_id"]
        if attachment_id not in attachment_ids:
            continue
        if attachment_id in canonical_by_attachment:
            raise ValueError(f"repeated canonical row for attachment: {attachment_id}")
        canonical_by_attachment[attachment_id] = row

    documents_by_notice = {key: [] for key in listing_ids}
    for attachment in selected_attachments:
        attachment_id = attachment["attachment_id"]
        canonical = canonical_by_attachment.get(attachment_id)
        if attachment["source"] != "SSC":
            raise ValueError(f"invalid source for SSC attachment: {attachment_id}")
        if canonical and observed_value(canonical["local_pdf_path"]) != observed_value(attachment["local_pdf_path"]):
            raise ValueError(f"canonical PDF path conflicts with attachment: {attachment_id}")
        documents_by_notice[attachment["notice_id"]].append(map_document(attachment, canonical))

    # A gap in the attachment catalogue is caught rather than reporting a complete mapping.
    listings = []
    for key in listing_ids:
        notice = notices[key]
        documents = documents_by_notice[key]
        try:
            expected = int(notice["attachment_count"])
        except (TypeError, ValueError) as error:
            raise ValueError(f"invalid SSC attachment count for listing: {key}") from error
        if expected != len(documents):
            raise ValueError(f"SSC attachment count differs from catalogue rows for listing: {key}")
        listings.append(map_listing(notice, documents))
    result = {"source_key": source["source_key"], "status": "succeeded", "errors": [], "listings": listings}
    validate_adapter_result(result, sources)
    return result


def main():
    """Print validated output for selected local SSC observations."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("listing_ids", nargs="+", help="notice_id values from the existing SSC notice CSV")
    args = parser.parse_args()
    try:
        result = collect_snapshot(load_sources(), args.listing_ids)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()  # Run only when invoked as a module.
