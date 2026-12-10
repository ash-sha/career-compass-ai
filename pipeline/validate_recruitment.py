"""Validate and normalize Stage 7 assertions without promoting evidence to verified.

Inputs are draft assertions, their trusted Stage 6 page artifacts, and optionally
reviewed claims from the separate manual import. Output preserves the raw value,
the normalized value and the citation-check result for evaluation and storage.
"""

import json  # Read draft bundles and validate JSON compatibility.
import re  # Recognize typed field slots and normalize date spellings.
import unicodedata  # Compare curly punctuation conservatively in evidence.
from datetime import date, datetime, timezone  # Reject impossible calendar dates and times.
from pathlib import Path
from urllib.parse import urlsplit

from .extract_recruitment import MODEL_FIELDS, page_artifact, tnpsc_post_identity

DATE_FIELDS = {"stated_upload_date", "application_opens", "application_closes", "fee_payment_closes",
               "qualification_cutoff", "superseded_date", "notification_date", "age_reference_date"}
COUNTS = {"minimum_age", "vacancies", "tentative_vacancies", "pay_level", "skill_test_wpm"}
OBJECT_FIELDS = {"age_band", "maximum_age", "deadline_rule", "employee_relaxation",
                 "conditional_option_window", "general_correction_window", "standard_fee", "age_concession"}
DRAFT_FIELDS = MODEL_FIELDS | DATE_FIELDS | COUNTS | OBJECT_FIELDS | {
    "notice_reference", "notice_title", "recruiting_organisation", "application_portal", "post_group",
    "post_code", "physical_test", "employment_type", "source_reference", "advertisement_number",
    "government_type", "region", "language_requirement", "salary", "reservation_category",
    "recruitment_state", "application_closes_utc", "application_open_confirmed_utc",
    "eligibility_readiness", "experience_requirement", "age_concession",
}
REVIEW_STATES = {"unverified", "ambiguous", "missing", "verified", "not_applicable", "contradicted", "rejected"}


def normalized_quote(value):
    """Fold whitespace, Unicode presentation forms and curly quote variants for matching."""
    text = unicodedata.normalize("NFKC", value).translate(str.maketrans("’‘“”", "''\"\""))
    return " ".join(text.split()).casefold()


def local_date(value):
    """Normalize day-first recruitment dates and preserve a time only if the text supplies one."""
    if not isinstance(value, str):
        raise ValueError("date value must be text")
    twelve_hour = re.fullmatch(r"(\d{2}[./-]\d{2}[./-]\d{4})\s+(\d{1,2}):(\d{2})\s+([AP]M)",
                               value.strip(), re.I)
    if twelve_hour:
        day, hour, minute, part = twelve_hour.groups()
        if not 1 <= int(hour) <= 12:
            raise ValueError("Invalid twelve-hour clock")
        hour = int(hour) % 12 + (12 if part.upper() == "PM" else 0)
        value = f"{day} ({hour:02d}:{minute})"
    iso = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:T(\d{2}:\d{2}))?", value)
    if iso:
        day, time = iso.groups()
    else:
        original = re.fullmatch(
            r"(\d{2})[-./](\d{2})[-./](\d{4})(?:\s*\(\s*(\d{2}:\d{2})(?:\s*(?:hrs|hours)\.?)?\s*\))?",
            value.strip(), re.I,
        )
        if not original:
            raise ValueError("Invalid date or time format")
        day_number, month, year, time = original.groups()
        day = f"{year}-{month}-{day_number}"
    date.fromisoformat(day)
    if time:
        return datetime.fromisoformat(f"{day}T{time}").isoformat(timespec="minutes")
    return day


def normal_value(field, value):
    """Normalize supported field shapes while retaining original text elsewhere."""
    if value is None:
        return None
    if field in {"application_closes_utc", "application_open_confirmed_utc"}:
        if not isinstance(value, str):
            raise ValueError("Expected a timezone-aware timestamp")
        timestamp = datetime.fromisoformat(value)
        if timestamp.utcoffset() is None:
            raise ValueError("Expected an explicit timezone offset")
        return timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    if field in DATE_FIELDS:
        return local_date(value)
    if field in COUNTS:
        if type(value) is not int or value < 0:
            raise ValueError(f"{field} must be a nonnegative integer")
        return value
    if field in OBJECT_FIELDS:
        if not isinstance(value, dict):
            raise ValueError(f"{field} must be an object")
        value = dict(value)
        for key in {"start", "end", "opens", "closes", "as_of", "dob_from", "dob_through"} & value.keys():
            value[key] = local_date(value[key])
        for key in {"amount", "fee_inr", "minimum", "maximum", "years", "offset", "cap", "minimum_service_years"} & value.keys():
            if type(value[key]) is not int or value[key] < 0:
                raise ValueError(f"{field}.{key} must be a nonnegative integer")
        for lower, upper in (("start", "end"), ("opens", "closes"), ("dob_from", "dob_through"), ("minimum", "maximum")):
            if lower in value and upper in value and value[lower] > value[upper]:
                raise ValueError(f"{field}: {lower} is after {upper}")
        if field == "standard_fee" and (set(value) != {"amount", "currency"}
                                        or not isinstance(value["currency"], str)
                                        or not re.fullmatch(r"[A-Z]{3}", value["currency"])):
            raise ValueError("standard_fee requires an amount and ISO currency")
        return value
    if field in {"education", "experience"} and isinstance(value, dict):
        if not value or (field == "experience" and (type(value.get("years")) is not int or value["years"] < 0)):
            raise ValueError(f"Invalid structured {field}")
        return json.loads(json.dumps(value, allow_nan=False))
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be nonblank text or explicitly unknown")
    if field == "application_portal":
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or any(c.isspace() for c in value):
            raise ValueError("Invalid application portal URL")
    return " ".join(value.split())


def validate_assertion(claim, pages, *, reviewed=False):
    """Check shape and page evidence. Only an explicit reviewed import accepts reviewed states."""
    field, status = claim["field"], claim["status"]
    if (field not in DRAFT_FIELDS or status not in REVIEW_STATES
            or (not reviewed and status not in {"unverified", "ambiguous", "missing"})):
        raise ValueError("Unsupported field or review status")
    if not isinstance(claim.get("method"), str) or not claim["method"].strip():
        raise ValueError("Extraction method is required")
    page = claim["pdf_page"]
    if type(page) is not int or not 1 <= page <= len(pages) or pages[page - 1]["pdf_page"] != page:
        raise ValueError("Evidence page does not exist")
    excerpt = claim["excerpt"]
    if not isinstance(excerpt, str) or not excerpt.strip():
        raise ValueError("Supporting excerpt is required")
    if claim.get("post") is not None and (not isinstance(claim["post"], str) or not claim["post"].strip()):
        raise ValueError("Invalid post association")
    if status in {"missing", "not_applicable"} and claim["value"] is not None:
        raise ValueError("Missing or not applicable facts require null")
    if status in {"verified", "unverified"} and claim["value"] is None:
        raise ValueError("Known candidate facts require a value")
    value = normal_value(field, claim["value"])
    matched = normalized_quote(excerpt) in normalized_quote(pages[page - 1]["text"])
    # A matching quote can nevertheless be in a wrong column or describe another post.
    warnings = list(dict.fromkeys(pages[page - 1].get("warnings", []) + claim.get("warnings", [])))
    if not matched:
        warnings.append("excerpt_not_in_canonical_page")
    printed = claim.get("printed_page") or pages[page - 1].get("printed_page")
    if printed is not None and type(printed) not in (str, int):
        raise ValueError("Printed page label must be a string or integer")
    return {**claim, "normalized_value": value, "citation_match": matched,
            "printed_page": str(printed) if printed is not None else None,
            "warnings": warnings}


def validate_drafts(bundle, trusted_documents=None):
    """Return JSON-ready accepted drafts and rejected attempts with their original inputs."""
    accepted, rejected = [], []
    for row in bundle["documents"]:
        document = row["document"]
        if trusted_documents is not None:
            key = (document["attachment_id"], document["content_sha256"])
            trusted = trusted_documents.get(key)
            # Draft input cannot retarget an assertion or replace the trusted Stage 6 artifact.
            if trusted is None or any(document.get(name) != trusted.get(name) for name in (
                    "source_key", "listing_id", "local_path", "page_artifact_path", "page_artifact_sha256",
                    "page_count", "classification")):
                raise ValueError("Draft document does not match the trusted processing observation")
        pages = page_artifact(document)
        titles = set()
        annexure_links = {}
        valid_claims = []
        # Resolve title evidence before checking any post-specific claim, regardless of output order.
        for claim in row["claims"]:
            try:
                validated = validate_assertion(claim, pages)
                if not validated["citation_match"]:
                    raise ValueError("Excerpt is unsupported on the claimed page")
                if claim.get("post_code"):
                    identity = tnpsc_post_identity(claim["excerpt"])
                    if (document["source_key"] != "tnpsc" or identity != (claim.get("post"), claim["post_code"])
                            or claim["field"] not in {"title", "post_code"}
                            or (claim["field"] == "post_code" and claim["value"] != claim["post_code"])):
                        raise ValueError("Unsubstantiated post code")
                if claim["field"] == "title":
                    title = claim.get("post")
                    if (document["classification"]["route"] != "new_recruitment_review" or not title
                            or normalized_quote(title) != normalized_quote(claim["value"])
                            or normalized_quote(title) not in normalized_quote(claim["excerpt"])):
                        raise ValueError("Unsubstantiated post title or inappropriate document route")
                    titles.add(normalized_quote(title))
                    if (claim["method"] == "deterministic_single_post_annexure"
                            and claim["pdf_page"] == 1
                            and re.search(r"invites\s+applications\s+for\s+filling\s+up", claim["excerpt"], re.I)
                            and re.search(r"annexure\s*[-–]\s*i\b", claim["excerpt"], re.I)):
                        # This deterministic invitation names the post and explicitly refers to Annexure I.
                        annexure_links[normalized_quote(title)] = validated
                valid_claims.append(validated)
            except (KeyError, ValueError, TypeError) as error:
                rejected.append({"document": document["attachment_id"], "claim": claim, "reason": str(error)})
        # The same notice cannot open after it closes. Reject the conflicting slots together.
        date_fields = ("application_opens", "application_closes")
        bounds = {field: {claim["normalized_value"] for claim in valid_claims if claim["field"] == field
                          and not claim.get("post") and claim["normalized_value"] is not None}
                  for field in date_fields}
        inconsistent = (
            any(len(values) > 1 for values in bounds.values())
            or (all(bounds.values()) and max(bounds["application_opens"]) > min(bounds["application_closes"]))
        )
        for claim in valid_claims:
            if inconsistent and not claim.get("post") and claim["field"] in date_fields:
                rejected.append({"document": document["attachment_id"], "claim": claim,
                                 "reason": "Conflicting application date boundaries"})
                continue
            post = normalized_quote(claim["post"]) if claim.get("post") else None
            direct = post in titles and post in normalized_quote(claim["excerpt"]) if post else True
            linked = False
            if post in annexure_links and not direct:
                # Only bridge an exact Annexure I header in a document with one supported post.
                title = annexure_links[post]
                linked = len(titles) == 1 and bool(re.search(
                    r"^\s*ANNEXURE\s*[-–]\s*I\b", pages[claim["pdf_page"] - 1]["text"], re.I | re.M
                )) and claim["pdf_page"] != title["pdf_page"]
                if linked:
                    claim["supporting_scope"] = {key: title[key] for key in ("pdf_page", "printed_page", "excerpt")}
                    claim["warnings"].append("cross_page_annexure_association_requires_review")
            if not direct and not linked:
                rejected.append({"document": document["attachment_id"], "claim": claim,
                                 "reason": "Post is not explicitly supported by this excerpt"})
            else:
                accepted.append({"document": document, "claim": claim})
    return accepted, rejected
