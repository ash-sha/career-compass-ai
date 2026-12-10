"""Read the official TNPSC notification table into the shared source contract."""

import hashlib
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit

from .adapter_contract import validate_adapter_result
from .collection_http import CollectionError, read_with_retry, utc_now

HOST = "www.tnpsc.gov.in"
REFERENCE = re.compile(r"\b\d{1,3}[A-Z]?/\d{4}\b", re.I)


class NotificationTable(HTMLParser):
    """Collect cells and their links only inside the named notification table."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.table_depth = 0
        self.row = self.cell = self.link = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            if self.table_depth or attrs.get("id") == "noti_table":
                self.table_depth += 1
        if self.table_depth != 1:
            return
        if tag == "tr":
            self.row = []
        if tag == "td" and self.row is not None:
            self.cell = {"text": [], "links": []}
            self.row.append(self.cell)
        if tag == "a" and self.cell is not None:
            self.link = {"text": [], **attrs}
            self.cell["links"].append(self.link)

    def handle_endtag(self, tag):
        if tag == "table" and self.table_depth:
            self.table_depth -= 1
        if self.table_depth != 1:
            return
        if tag in {"a", "td", "tr"}:
            self.link = None
        if tag in {"td", "tr"}:
            self.cell = None
        if tag == "tr" and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.table_depth == 1 and self.cell is not None:
            self.cell["text"].append(data)
            if self.link is not None:
                self.link["text"].append(data)


def clean(parts):
    """Collapse markup whitespace within a text field."""
    return " ".join("".join(parts).split())


def listing_date(parts):
    """Return an ISO registration date when the source supplies a valid day."""
    try:
        return datetime.strptime(clean(parts), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def digest(value):
    """Derive a stable identifier from the original source value."""
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def map_row(cells, url, collected_at):
    """Map one observed six-cell row, preserving the issuer's relationship labels."""
    if len(cells) != 6:
        raise ValueError("Expected six TNPSC table cells")
    ref = clean(cells[1]["text"]).upper()
    reference = ref if REFERENCE.fullmatch(ref) else None
    documents, applications = {}, {}
    title = None
    for link in cells[2]["links"]:
        label = clean(link["text"])
        target = quote(urljoin(url, (link.get("href") or "").strip()), safe=":/?&=#%+@;,$")
        address = urlsplit(target)
        if label.casefold() == "apply online" and address.scheme in {"http", "https"} and address.hostname:
            applications[target] = not re.search(r"display\s*:\s*none", link.get("style") or "", re.I)
        if address.scheme != "https" or address.netloc != HOST or not address.path.lower().endswith(".pdf"):
            continue
        role_match = re.search(r"\b(addendum|corrigendum|amendment|revised)\b", label, re.I)
        role = role_match[1].lower() if role_match else "listed_notice"
        language_match = re.search(r"/(english|tamil)/", address.path, re.I)
        language = {"english": "en", "tamil": "ta"}.get(language_match[1].lower()) if language_match else None
        if role == "listed_notice" and title is None and label:
            title = label
        attachment_ref = REFERENCE.search(label) if role_match else None
        documents.setdefault(target, {"attachment_id": "tnpsc:pdf:" + digest(target),
                                      "document_url": target, "media_type": "application/pdf",
                                      "metadata": {"label": label, "language": language, "role": role,
                                                   "attachment_reference": attachment_ref[0] if attachment_ref else None}})
    if not title or not documents:
        raise ValueError("TNPSC row has no official titled notice PDF")
    original_url = next(item["document_url"] for item in documents.values()
                        if item["metadata"]["role"] == "listed_notice")
    key = "tnpsc:" + (reference or "url:" + digest(original_url))
    for item in documents.values():
        metadata = item["metadata"]
        metadata["parent_listing_id"] = key
        # This identifies a source grouping, without asserting translation equivalence.
        metadata["language_group"] = key if metadata["role"] == "listed_notice" else None
    return {
        "listing_id": key, "title": title, "publication_date": None,
        "listing_url": url, "collected_at": collected_at, "application_urls": list(applications),
        "documents": sorted(documents.values(), key=lambda item: (
            item["metadata"]["role"] != "listed_notice", item["metadata"]["language"] != "en"
        )),
        "metadata": {"notification_number": reference, "observed_reference": ref or None,
                     "registration_from": listing_date(cells[3]["text"]),
                     "registration_to": listing_date(cells[4]["text"]),
                     "examination_date_label": clean(cells[5]["text"]) or None,
                     "application_link_visibility": applications},
    }


def parse_tnpsc_html(html, url, collected_at, max_listings):
    """Return bounded observations, reporting markup changes instead of silent success."""
    parser = NotificationTable()
    parser.feed(html)
    listings, errors, seen = [], [], set()
    skipped = 0
    for row in parser.rows:
        if len(listings) >= max_listings:
            break
        try:
            listing = map_row(row, url, collected_at)
        except ValueError as error:
            errors.append({"code": "invalid_listing", "message": str(error)})
            continue
        if listing["listing_id"] in seen:
            skipped += 1
            continue
        seen.add(listing["listing_id"])
        listings.append(listing)
    if not listings and not errors:
        errors.append({"code": "unexpected_html", "message": "TNPSC notification table is missing or empty"})
    status = ("partial" if listings else "failed") if errors else "succeeded"
    return {"source_key": "tnpsc", "status": status, "listings": listings,
            "errors": errors, "skipped_listings": skipped}


def read_html(response):
    """Read a bounded HTML response without fetching linked pages."""
    limit = 1024 * 1024
    data = response.read(limit + 1)
    if len(data) > limit:
        raise CollectionError("listing_too_large", "TNPSC listing exceeded 1 MiB")
    return data.decode("utf-8-sig")


def discover_tnpsc(sources, *, opener, max_listings, max_pages):
    """Fetch the configured single table and validate its shared adapter output."""
    url = sources["tnpsc"]["listing_url"]
    if urlsplit(url).netloc != HOST or not 1 <= max_listings <= 3 or max_pages != 1:
        raise ValueError("TNPSC requires the official host, 1–3 listings and one listing page")
    html = read_with_retry(url, read_html, opener=opener, headers={"Accept": "text/html"})
    result = parse_tnpsc_html(html, url, utc_now(), max_listings)
    validate_adapter_result(result, sources)
    return result
