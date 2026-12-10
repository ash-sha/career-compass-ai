"""Map bounded pages from the public SSC Notice Board API into adapter observations.

Input is a registered SSC configuration and an injected HTTP opener. Output is
a validated discovery result used by collect.py. No downloads occur here.
"""

import json  # Decode the bounded API response.
from urllib.parse import quote, urlencode, urlsplit  # Encode the API query and attachment paths.

from .adapter_contract import validate_adapter_result
from .collection_http import CollectionError, read_with_retry, utc_now
from .source_registry import require_text, validate_date, validate_url

API_URL = "https://ssc.gov.in/api/general-website/portal/records"
ATTACHMENT_BASE = "https://ssc.gov.in/api/attachment/"


def page_url(page, limit):
    """Build the GET query observed in the original SSC notebook."""
    parameters = {
        "page": page, "limit": limit, "contentType": "notice-boards",
        "key": "createdAt", "order": "DESC", "pageType": "filter", "isAttachment": "true",
        "attributes": "id,headline,examId,contentType,redirectUrl,startDate,endDate,language,createdAt",
        "queryKey": "startDate,endDate", "customKey": "createdAt",
        "exams": "false", "date": "false", "language": "english",
    }
    return f"{API_URL}?{urlencode(parameters)}"


def read_page(response):
    """Read a small complete JSON page and verify its expected envelope."""
    if response.code != 200 or response.headers.get_content_type() != "application/json":
        raise CollectionError("invalid_response", "SSC did not return an HTTP 200 JSON page")
    body = response.read(1048577)
    if len(body) > 1048576:
        raise CollectionError("invalid_response", "SSC page exceeded the 1 MiB response limit")
    try:
        envelope = json.loads(body)
    except (ValueError, UnicodeError) as error:
        raise CollectionError("invalid_response", "SSC returned invalid JSON") from error
    if (
        not isinstance(envelope, dict) or str(envelope.get("statusCode")) != "200"
        or not isinstance(envelope.get("data"), list)
    ):
        raise CollectionError("invalid_response", "SSC response did not contain a successful data list")
    return envelope


def map_attachment(attachment):
    """Resolve only archive-relative SSC paths and preserve the original attachment object."""
    if not isinstance(attachment, dict):
        raise ValueError("SSC attachment must be an object")
    path = attachment.get("path")
    url = None
    if path is not None:
        require_text(path, "SSC attachment path")
        # The source uses Windows separators. This endpoint accepts URL-encoded segments.
        segments = path.replace("\\", "/").split("/")
        if not segments or segments[0] != "uploads" or any(segment in {"", ".", ".."} for segment in segments):
            raise ValueError("SSC attachment path is outside the public uploads path")
        url = ATTACHMENT_BASE + "/".join(quote(segment, safe="") for segment in segments)
    attachment_id = attachment.get("id")
    if not attachment_id and url is None:
        raise ValueError("SSC attachment has neither an ID nor a URL")
    return {
        "attachment_id": attachment_id,
        "document_url": url,
        "filename": attachment.get("fileName") or None,
        "media_type": attachment.get("type") or None,
        "metadata": attachment,
    }


def map_notice(notice, collected_at, errors):
    """Map one source observation without treating API creation as publication."""
    if not isinstance(notice, dict):
        raise ValueError("SSC listing must be an object")
    require_text(notice.get("headline"), "SSC headline")
    identifier = notice.get("id") or None
    if identifier is not None:
        require_text(identifier, "SSC listing ID")
    attachments = notice.get("attachments")
    documents = []
    if attachments is not None and not isinstance(attachments, list):
        errors.append({"code": "invalid_attachments", "message": f"Listing {identifier} has invalid attachments"})
    seen_ids = set()
    for attachment in attachments if isinstance(attachments, list) else []:
        try:
            document = map_attachment(attachment)
            document_id = document["attachment_id"]
            if document_id is not None:
                require_text(document_id, "SSC attachment ID")
                if document_id in seen_ids:
                    raise ValueError("SSC repeated an attachment ID in the same listing")
                seen_ids.add(document_id)
            for field in ("filename", "media_type"):
                if document[field] is not None:
                    require_text(document[field], f"SSC attachment {field}")
            documents.append(document)
        except ValueError as error:
            errors.append({"code": "invalid_attachment", "message": f"Listing {identifier}: {error}"})

    # Generic redirectUrl does not establish that a URL is an application form.
    application_urls = []
    publication_date = None
    if notice.get("publicationDate"):
        try:
            validate_date(notice["publicationDate"], "SSC publicationDate")
            publication_date = notice["publicationDate"]
        except ValueError as error:
            errors.append({"code": "invalid_date", "message": f"Listing {identifier}: {error}"})
    if notice.get("applicationUrl"):
        try:
            validate_url(notice["applicationUrl"], "SSC applicationUrl")
            application_urls.append(notice["applicationUrl"])
        except ValueError as error:
            errors.append({"code": "invalid_application_url", "message": f"Listing {identifier}: {error}"})
    return {
        "listing_id": identifier, "title": notice["headline"], "listing_url": None,
        "publication_date": publication_date, "collected_at": collected_at,
        "application_urls": application_urls, "documents": documents, "metadata": notice,
    }


def discover_ssc(sources, *, opener, max_listings, max_pages):
    """Read at most max_pages SSC pages and preserve discoveries before a later failure."""
    source = sources.get("ssc")
    if not source or not source["enabled"] or urlsplit(source["listing_url"]).hostname != "ssc.gov.in":
        raise ValueError("SSC must be enabled and registered with its official listing host")
    if not 1 <= max_listings <= 50 or not 1 <= max_pages <= 5:
        raise ValueError("SSC discovery limits must be 1–50 listings and 1–5 pages")

    listings, errors = [], []
    seen_ids = set()
    page = 1
    page_requests = 0
    skipped = 0
    # Keep page size fixed across requests so the server's page offsets stay consistent.
    page_size = min(10, max_listings)
    for _ in range(max_pages):
        try:
            page_requests += 1
            envelope = read_with_retry(
                page_url(page, page_size), read_page, opener=opener, headers={"Accept": "application/json"}
            )
        except CollectionError as error:
            errors.append({"code": error.code, "message": str(error)})
            break
        collected_at = utc_now()
        for row in envelope["data"]:
            if len(listings) == max_listings:
                skipped += 1
                continue
            try:
                listing = map_notice(row, collected_at, errors)
                key = listing["listing_id"]
                if key is not None and key in seen_ids:
                    skipped += 1
                    continue
                if key is not None:
                    seen_ids.add(key)
                listings.append(listing)
            except ValueError as error:
                skipped += 1
                errors.append({"code": "invalid_listing", "message": str(error)})
        if not envelope["data"] or len(listings) == max_listings:
            break
        pagination = envelope.get("paginate")
        next_page = pagination.get("nextPage") if isinstance(pagination, dict) else None
        if next_page in (None, "", 0, "0"):
            break
        if str(next_page) != str(page + 1):
            errors.append({"code": "invalid_pagination", "message": f"Unexpected next page after page {page}"})
            break
        page += 1

    status = ("partial" if listings else "failed") if errors else "succeeded"
    result = {
        "source_key": "ssc", "status": status, "errors": errors, "listings": listings,
        "pages_requested": page_requests, "skipped_listings": skipped,
    }
    validate_adapter_result(result, sources)
    return result
