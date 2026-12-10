"""Validate a source adapter's collected observations before shared processing.

Input is a result dictionary and the loaded source registry. Validation raises
ValueError on invalid data and does not modify the input. The SSC snapshot
adapter uses this contract now. Future live adapters can use the same function.
"""

import json  # Ensure source metadata can be saved in the Stage 3 JSON columns.
import re  # Validate optional SHA-256 fingerprints.
from datetime import datetime  # Check that observation timestamps have a UTC offset.

from .source_registry import require_text, validate_date, validate_url

COLLECTION_STATUSES = {"succeeded", "partial", "failed"}


def object_rows(value, field):
    """Return a list of objects or raise a field-specific error."""
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError(f"{field} must be a list of objects")
    return value


def validate_metadata(row, field):
    """Check that optional metadata is a JSON-compatible object."""
    metadata = row.get("metadata")
    if metadata is None:
        return
    if not isinstance(metadata, dict):
        raise ValueError(f"{field}.metadata must be an object")
    try:
        json.dumps(metadata, allow_nan=False)
    except (ValueError, TypeError) as error:
        raise ValueError(f"{field}.metadata must be JSON-compatible") from error


def validate_optional_id(row, key, seen_ids, field):
    """Check an upstream ID and reject repeated IDs in the same collection scope."""
    value = row.get(key)
    if value is None:
        return  # An adapter may have no upstream identifier for a valid observation.
    require_text(value, f"{field}.{key}")
    if value in seen_ids:
        raise ValueError(f"{field}.{key} is repeated: {value}")
    seen_ids.add(value)


def validate_listing(listing, field, seen_listing_ids):
    """Check one listing and its attached document observations."""
    validate_optional_id(listing, "listing_id", seen_listing_ids, field)
    require_text(listing.get("title"), f"{field}.title")
    if listing.get("listing_url") is not None:
        validate_url(listing["listing_url"], f"{field}.listing_url")
    if listing.get("publication_date") is not None:
        validate_date(listing["publication_date"], f"{field}.publication_date")
    collected_at = listing.get("collected_at")
    require_text(collected_at, f"{field}.collected_at")
    try:
        timestamp = datetime.fromisoformat(collected_at)  # An ISO datetime carries the observation clock.
    except ValueError as error:
        raise ValueError(f"{field}.collected_at must be an ISO datetime with a timezone offset") from error
    if timestamp.utcoffset() is None or "T" not in collected_at:
        raise ValueError(f"{field}.collected_at must be an ISO datetime with a timezone offset")
    validate_metadata(listing, field)

    application_urls = listing.get("application_urls", [])
    if not isinstance(application_urls, list):
        raise ValueError(f"{field}.application_urls must be a list")
    for position, url in enumerate(application_urls, start=1):
        validate_url(url, f"{field}.application_urls[{position}]")

    seen_attachment_ids = set()  # Attachment IDs are scoped to their parent listing.
    for position, document in enumerate(object_rows(listing.get("documents"), f"{field}.documents"), start=1):
        document_field = f"{field}.documents[{position}]"
        validate_optional_id(document, "attachment_id", seen_attachment_ids, document_field)
        if document.get("document_url") is not None:
            validate_url(document["document_url"], f"{document_field}.document_url")
        for key in ("media_type", "filename", "local_path", "canonical_text_path"):
            if document.get(key) is not None:
                require_text(document[key], f"{document_field}.{key}")
        sha256 = document.get("content_sha256")
        if sha256 is not None and (not isinstance(sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", sha256)):
            raise ValueError(f"{document_field}.content_sha256 must be a lowercase SHA-256")
        if not any(document.get(key) for key in ("attachment_id", "document_url", "local_path", "content_sha256")):
            raise ValueError(f"{document_field} must reference an attachment, URL, path, or content hash")
        validate_metadata(document, document_field)


def validate_adapter_result(result, sources):
    """Check a collection result for a registered source, including partial and failed results."""
    if not isinstance(result, dict):
        raise ValueError("adapter result must be an object")
    key = result.get("source_key")
    require_text(key, "source_key")
    if key not in sources:
        raise ValueError(f"unknown source_key: {key}")
    status = result.get("status")
    require_text(status, "status")
    if status not in COLLECTION_STATUSES:
        raise ValueError("status must be succeeded, partial, or failed")

    errors = object_rows(result.get("errors"), "errors")
    for position, error in enumerate(errors, start=1):
        require_text(error.get("message"), f"errors[{position}].message")
        if error.get("code") is not None:
            require_text(error["code"], f"errors[{position}].code")
    listings = object_rows(result.get("listings"), "listings")
    if status == "succeeded" and errors:
        raise ValueError("succeeded results cannot include collection errors")
    if status in {"partial", "failed"} and not errors:
        raise ValueError(f"{status} results must report a collection error")
    if status == "failed" and listings:
        raise ValueError("failed results cannot include collected listings; use partial")
    seen_listing_ids = set()
    for position, listing in enumerate(listings, start=1):
        validate_listing(listing, f"listings[{position}]", seen_listing_ids)
