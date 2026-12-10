"""Run approved HTML and JSON-LD collection with bounded pages and evidence-backed detail fields."""

import re
from hashlib import sha256
from database.recruitment_store import encode
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from . import adapter
from .fetch import CollectionFailure


def plain(value):
    """Keep scalar structured values as inert text, preserving short lists as text."""
    if isinstance(value, list):
        return ", ".join(filter(None, (plain(item) for item in value[:10])))[:6000]
    if isinstance(value, str):
        return BeautifulSoup(value[:12000], "html.parser").get_text(" ", strip=True)[:6000]
    return ""


def posting_page(page, configuration):
    """Parse standalone or graph JobPosting objects as dated evidence, with unknown availability."""
    soup = BeautifulSoup(page.text, "html.parser")
    vacancies = {}
    incomplete = False
    for record in adapter.structured_jobs(soup):
        if len(vacancies) >= configuration.max_vacancies:
            incomplete = True
            break
        title = plain(record.get("title"))[:240]
        raw_url = record.get("url") or record.get("mainEntityOfPage") or page.url
        if isinstance(raw_url, dict):
            raw_url = raw_url.get("@id")
        # Reuse link normalization via a temporary inert element.
        anchor = soup.new_tag("a", href=raw_url) if isinstance(raw_url, str) else None
        detail = adapter.safe_link(page.url, anchor)
        if not title or not detail:
            incomplete = True
            continue
        identifier = record.get("identifier")
        if isinstance(identifier, dict):
            identifier = identifier.get("value")
        if isinstance(identifier, int) and not isinstance(identifier, bool):
            identifier = str(identifier)
        identifier = plain(identifier)[:180]
        key = "id:" + identifier if identifier else "url:" + detail
        fields = {"title": ("title", title), "detail_url": ("url", detail)}
        if identifier:
            fields["external_id"] = ("identifier", identifier)
        mapping = {"description": "description", "employment_type": "employmentType",
                   "required_qualifications": "qualifications", "required_skills": "skills",
                   "experience": "experienceRequirements", "publication_date": "datePosted", "deadline": "validThrough",
                   "work_mode": "jobLocationType"}
        for field, json_key in mapping.items():
            value = plain(record.get(json_key))
            if value:
                fields[field] = (json_key, value)
        location = record.get("jobLocation")
        if isinstance(location, list):
            location = next((value for value in location if isinstance(value, dict)), None)
        address = location.get("address") if isinstance(location, dict) else None
        if isinstance(address, dict):
            parts = [plain(address.get(key)) for key in ("addressLocality", "addressRegion", "addressCountry")]
            if any(parts):
                fields["location"] = ("jobLocation.address", ", ".join(filter(None, parts)))
            if parts[-1]:
                fields["country"] = ("jobLocation.address.addressCountry", parts[-1])
        values = {field: value for field, (_, value) in fields.items()}
        for field in ("publication_date", "deadline"):
            if field in values:
                values[field] = adapter.date_value(values[field])
        evidence = {field: {"selector": "JSON-LD " + selector, "excerpt": value, "url": page.url}
                    for field, (selector, value) in fields.items()}
        if key in vacancies and vacancies[key]["detail_url"] != detail:
            incomplete = True
            continue
        vacancies[key] = {**values, "key": key, "external_id": identifier or None, "application_url": None,
                          "status": "unknown", "evidence": {"url": page.url, "fields": evidence}}
    if not vacancies:
        raise CollectionFailure("No valid JobPosting objects were observed.", "unknown_structure")
    selectors = configuration.compiled()
    next_url, indicated, token = adapter.pagination(soup, page.url, configuration, selectors)
    incomplete |= indicated and not next_url
    return {"status": "partial" if incomplete or next_url else "succeeded", "incomplete": incomplete,
            "vacancies": list(vacancies.values()), "next_url": next_url, "continuation": token,
            "remaining": indicated, "message": "Structured records parsed."}


def preserve_statements(vacancy, text, locator, url):
    """Retain explicit vacancy statements without converting them to immigration decisions."""
    statements = re.split(r"(?<=[.!?])\s+|\n+", text)
    patterns = {
        "sponsorship": r"\b(?:skilled worker|visa sponsorship|sponsor (?:a|the|this) visa)\b",
        "right_to_work": r"\b(?:right to work|eligible to work|eligibility to work)\b",
        "research_funding": r"\b(?:funded by|funding from|knowledge transfer partnership)\b",
    }
    for field, pattern in patterns.items():
        if vacancy.get(field):
            continue
        sentence = next((item.strip()[:500] for item in statements
                         if len(item) <= 1200 and re.search(pattern, item, re.I)), None)
        if sentence:
            vacancy[field] = sentence
            vacancy["evidence"]["fields"][field] = {"selector": locator, "excerpt": sentence, "url": url}


def apply_details(vacancy, page, selectors, configuration):
    """Attach explicit field excerpts with their own detail-page locator and URL."""
    if adapter.inspect(page)["category"] == "restricted":
        raise CollectionFailure("The detail page presents a challenge.", "restricted")
    soup = BeautifulSoup(page.text, "html.parser")
    for field, selector in selectors.items():
        element = selector.select_one(soup)
        if element is None:
            continue
        raw_text = element.get_text(" ", strip=True)
        excerpt = (adapter.safe_link(page.url, element, configuration.application_attribute)
                   if field == "application" else raw_text[:6000])
        if not excerpt:
            continue
        key = "application_url" if field == "application" else field
        value = adapter.date_value(element.get("datetime") or excerpt, configuration.date_format) if field in {
            "deadline", "publication_date"} else excerpt
        if value is None and vacancy.get(key):
            continue
        vacancy[key] = value
        vacancy["evidence"]["fields"][key] = {
            "selector": configuration.detail_fields[field], "excerpt": excerpt, "url": page.url,
        }
        if field == "description":
            preserve_statements(vacancy, raw_text[:18000], configuration.detail_fields[field], page.url)


def run(first, configuration, fetch_page, detail_page, *, detail_priority=None, detail_needed=None):
    """Follow only same-origin URLs and track distinct processed pages and vacancies."""
    origin = urlsplit(first.url).netloc
    visited, tokens, signatures = set(), set(), set()
    jobs, identities_by_url = {}, {}
    pages_requested, pages_processed, duplicates, observed, detail_count = 1, 0, 0, 0, 0
    errors = []
    page = first
    incomplete, remaining = False, False
    selectors = configuration.compiled_details()
    parser = posting_page if configuration.adapter_type == "jobposting" else adapter.collect

    for position in range(configuration.max_pages):
        if page.url in visited:
            errors.append("Pagination redirected to an already processed page.")
            incomplete = remaining = True
            break
        visited.add(page.url)
        try:
            result = parser(page, configuration)
        except CollectionFailure as error:
            if position == 0:
                raise
            errors.append(str(error))
            incomplete = remaining = True
            break
        observed += result.get("listings_observed", len(result["vacancies"]))
        duplicates += result.get("duplicates", 0)
        signature = frozenset((row["key"], row["detail_url"]) for row in result["vacancies"])
        if signature and signature in signatures:
            errors.append("Pagination repeated an earlier vacancy page.")
            duplicates += len(result["vacancies"])
            incomplete = remaining = True
            break
        signatures.add(signature)
        pages_processed += 1
        incomplete |= result.get("incomplete", False)
        for vacancy in result["vacancies"]:
            key, url = vacancy["key"], vacancy["detail_url"]
            previous = jobs.get(key)
            if previous and previous["detail_url"] != url or url in identities_by_url and identities_by_url[url] != key:
                incomplete = True
                errors.append("The same vacancy identifier or URL described different records.")
            elif previous is not None:
                duplicates += 1
            elif len(jobs) < configuration.max_vacancies:
                jobs[key] = vacancy
                identities_by_url[url] = key
            else:
                incomplete = True
        next_url = result.get("next_url")
        remaining = bool(result.get("remaining"))
        if not next_url:
            break
        token = result.get("continuation")
        if next_url in visited or token is not None and token in tokens:
            errors.append("Pagination repeated a URL or continuation token.")
            incomplete = remaining = True
            break
        if urlsplit(next_url).netloc != origin:
            errors.append("A next link outside the approved origin was blocked.")
            incomplete = remaining = True
            break
        if position + 1 >= configuration.max_pages or len(jobs) >= configuration.max_vacancies:
            incomplete = remaining = True
            break
        if token:
            tokens.add(token)
        pages_requested += 1
        try:
            page = fetch_page(next_url)
        except CollectionFailure as error:
            errors.append(str(error))
            incomplete = remaining = True
            break

    detail_checks = {}
    if selectors:
        candidates = list(jobs.values())
        if configuration.prioritize_details and detail_priority:
            candidates.sort(key=detail_priority, reverse=True)
        checks = [(vacancy, sha256(encode([configuration.model_dump(), vacancy]).encode()).hexdigest()) for vacancy in candidates]
        if detail_needed:
            checks = [(vacancy, digest) for vacancy, digest in checks if detail_needed(vacancy, digest)]
        for vacancy, digest in checks[:configuration.max_details]:
            url = vacancy["detail_url"]
            if urlsplit(url).netloc != origin:
                errors.append("A detail link outside the approved origin was skipped.")
                continue
            try:
                apply_details(vacancy, first if url == first.url else detail_page(url), selectors, configuration)
                detail_count += 1
                detail_checks[vacancy["key"]] = digest
            except CollectionFailure as error:
                errors.append(str(error))

    # Detail failures and incomplete pagination never support deletion inference.
    incomplete |= bool(errors)
    confirmed_empty = not jobs and result.get("confirmed_empty", False) and not incomplete
    return {"status": "partial" if incomplete else "succeeded", "vacancies": list(jobs.values()),
            "message": (" · ".join(dict.fromkeys(errors)) if errors else "Bounded listing coverage was incomplete.")
            if incomplete else result["message"], "pages": pages_processed, "pages_requested": pages_requested,
            "details": detail_count, "detail_checks": detail_checks, "confirmed_empty": confirmed_empty, "listings_observed": observed,
            "duplicate_listings": duplicates, "unique_vacancies": len(jobs), "pagination_remaining": remaining}
