"""Inspect static career pages and build evidence-backed vacancies from approved CSS selectors."""

import json
import re
from datetime import date, datetime
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field
from soupsieve import SelectorSyntaxError, compile as compile_selector

from .fetch import CollectionFailure, https_url

MAX_JOBS = 40
TEXT_FIELDS = (
    "department", "country", "location", "work_mode", "employment_type", "description",
    "required_skills", "required_qualifications", "preferred_qualifications", "experience",
    "publication_date", "deadline", "salary", "sponsorship", "research_funding", "global_talent", "right_to_work",
    "responsibilities", "contract_duration", "grant_reference", "university_partner", "company_partner",
    "stipend", "tuition", "supervisor", "research_topic",
)
OPTIONAL_SELECTORS = (*TEXT_FIELDS, "application", "identifier", "closed", "open", "empty", "pagination")


class Selectors(BaseModel):
    """Static CSS selectors relative to a row, except rows, empty and pagination."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    rows: str = Field("", max_length=160)
    title: str = Field("", max_length=160)
    detail: str = Field("", max_length=160)
    adapter_type: Literal["static_html", "jobposting"] = "static_html"
    detail_fields: dict[str, str] = Field(default_factory=dict, max_length=20)
    max_pages: int = Field(1, ge=1, le=3)
    listing_url: str | None = Field(None, max_length=1800)
    request_timeout: int = Field(12, ge=2, le=12)
    prioritize_details: bool = False
    pagination_mode: Literal["link", "page", "offset", "cursor"] = "link"
    pagination_parameter: str = Field("page", pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,24}$")
    pagination_attribute: Literal["data-pageno", "data-next-offset", "data-next-cursor"] = "data-pageno"
    max_vacancies: int = Field(MAX_JOBS, ge=1, le=MAX_JOBS)
    max_details: int = Field(0, ge=0, le=5)
    date_format: Literal["iso", "day_month_year", "day_slash_month_year"] = "iso"
    detail_attribute: Literal["href", "data-param1"] = "href"
    identifier_attribute: Literal["data-job-id", "data-param1", "href", "text"] = "data-job-id"
    identifier_path_segment: int | None = Field(None, ge=0, le=8)
    application_attribute: Literal["href", "data-vacancyapplyurl"] = "href"
    fields: dict[str, str] = Field(default_factory=dict, max_length=25)

    def compiled(self):
        """Validate the keys and compile bounded CSS without custom executable expressions."""
        selectors = {key: getattr(self, key) for key in ("rows", "title", "detail")} if self.adapter_type == "static_html" else {}
        if self.pagination_mode != "link" and not self.fields.get("pagination"):
            raise ValueError("Select the next control for documented query pagination.")
        if not all(selectors.values()):
            raise ValueError("Provide selectors for listing row, title and detail link.")
        return {**compile_fields(selectors, selectors), **compile_fields(self.fields, OPTIONAL_SELECTORS)}

    def compiled_details(self):
        """Detail selectors run only on an explicitly approved source origin."""
        return compile_fields(self.detail_fields, (*TEXT_FIELDS, "application"))


def compile_fields(selectors, allowed):
    """Compile a small declarative selector map."""
    for key, value in selectors.items():
        if key not in allowed or not value.strip() or len(value) > 160:
            raise ValueError("Use supported field names and CSS selectors up to 160 characters.")
    if any("(" in value or len(value.split(",")) > 5 for value in selectors.values()):
        raise ValueError("Use simple CSS selectors without functional pseudo-classes.")
    try:
        return {key: compile_selector(value.strip()) for key, value in selectors.items()}
    except SelectorSyntaxError as error:
        raise ValueError("One CSS selector is invalid.") from error


def safe_link(page, element, attribute="href"):
    """Resolve an ordinary public HTTPS link without fetching its target."""
    href = element.get(attribute) if element else None
    if not isinstance(href, str) or not href or len(href) > 1800 or href.startswith("#"):
        return None
    try:
        return https_url(urljoin(page, href))
    except ValueError:
        return None


def structured_jobs(soup):
    """Read only bounded JSON-LD objects and graph nodes. Scripts are never executed."""
    for script in soup.select('script[type="application/ld+json"]', limit=20):
        try:
            data = json.loads(script.string or "")
        except (ValueError, RecursionError):
            continue
        pending = [data]
        for _ in range(120):
            if not pending:
                break
            item = pending.pop()
            if isinstance(item, list):
                pending.extend(reversed(item[:50]))
            elif isinstance(item, dict):
                kind = item.get("@type")
                if kind == "JobPosting" or isinstance(kind, list) and "JobPosting" in kind:
                    yield item
                for key in ("@graph", "itemListElement", "item"):
                    if key in item:
                        pending.append(item[key])


PLATFORMS = {
    "greenhouse.io": "Greenhouse", "lever.co": "Lever", "ashbyhq.com": "Ashby",
    "myworkdayjobs.com": "Workday", "smartrecruiters.com": "SmartRecruiters",
    "engageats.co.uk": "Engage ATS", "oraclecloud.com": "Oracle Cloud HCM",
    "eploy.net": "Eploy", "tal.net": "Oleeo",
}


def platform_for(url):
    """Identify known host suffixes with exact DNS label boundaries."""
    host = urlsplit(url).hostname or ""
    return next((name for suffix, name in PLATFORMS.items()
                 if host == suffix or host.endswith("." + suffix)), None)


def pagination(soup, page_url, configuration, selectors):
    """Read a next link or a validated token for an operator-verified public GET interface."""
    configured = selectors.get("pagination")
    element = configured.select_one(soup) if configured else soup.select_one('a[rel="next"]')
    if element is not None and (element.has_attr("disabled") or element.get("aria-disabled") == "true"
                                or "disabled-button" in element.get("class", [])):
        return None, False, None
    indicated = bool(element or soup.select_one('.pagination, [aria-label="Pagination"]'))
    if not element or configuration.pagination_mode == "link":
        return safe_link(page_url, element), indicated, None
    token = element.get(configuration.pagination_attribute)
    pattern = r"[0-9]{1,7}" if configuration.pagination_mode in {"page", "offset"} else r"[A-Za-z0-9_.~-]{1,100}"
    if not isinstance(token, str) or not re.fullmatch(pattern, token):
        return None, indicated, None
    parts = urlsplit(page_url)
    key = configuration.pagination_parameter
    query = [(name, value) for name, value in parse_qsl(parts.query) if name != key]
    query.append((key, token))
    return urlunsplit(parts._replace(query=urlencode(query))), indicated, token


def inspect(page):
    """Report visible platform hints and candidate CSS, with no implicit adapter approval."""
    soup = BeautifulSoup(page.text, "html.parser")
    platform = platform_for(page.url)
    if not platform and soup.select_one(".vsr-job__title"):
        platform = "Eploy"
    structured = next(structured_jobs(soup), None) is not None
    links = []
    linked_platforms = {}
    for anchor in soup.find_all("a", href=True, limit=1200):
        title = anchor.get_text(" ", strip=True)[:160]
        url = safe_link(page.url, anchor)
        linked = platform_for(url) if url else None
        if linked and urlsplit(url).netloc != urlsplit(page.url).netloc and len(linked_platforms) < 8:
            linked_platforms.setdefault(urlsplit(url).netloc, {"platform": linked, "url": url, "label": title,
                "relationship": "linked_from_inspected_page", "approved": False})
        if len(links) < 8 and url and re.search(r"job|career|vacanc|apply|position|opportunit", title + " " + url, re.I):
            links.append({"title": title, "url": url, "kind": "application" if "apply" in title.lower() else "listing_or_detail"})
    suggestion = None
    for rows, title, detail in (
        (".vsr-job-big", ".vsr-job__title a", ".vsr-job__title a"),
        ("#searchResult-parent .ats-white-panel, #searchResult-parent .ats-gray-panel",
         ".ats-heading-font", "button.btn-search-results-view[data-param1]"),
        (".job-card", "h2, h3, a.job-title", "a[href]"),
        ("table tbody tr", "a[href]", "a[href]"),
    ):
        row = soup.select_one(rows)
        attribute = "data-param1" if detail.endswith("[data-param1]") else "href"
        if row and row.select_one(title) and safe_link(page.url, row.select_one(detail), attribute):
            fields = {}
            for field, selector in (
                ("location", ".location"), ("description", ".description, .job-description"),
                ("publication_date", "time.published"), ("deadline", "time.deadline, .deadline"),
                ("identifier", "[data-job-id]"), ("application", "a.apply[href]"),
            ):
                if row.select_one(selector):
                    fields[field] = selector
            if soup.select_one('a[rel="next"], .pagination'):
                fields["pagination"] = 'a[rel="next"], .pagination'
            suggestion = {"rows": rows, "title": title, "detail": detail, "fields": fields}
            if rows == ".vsr-job-big":
                fields.update({"identifier": detail, "publication_date": ".vsr-job__date-posted",
                               "deadline": "[data-id=div_content_VacV_AdvertisingEndDate]",
                               "location": "[data-id=div_content_VacV_AllLocations]"})
                suggestion.update(date_format="day_month_year", identifier_attribute="href", identifier_path_segment=0)
            elif attribute != "href":
                fields.update({"identifier": "button.btn-share-vacancy-share-modal[data-param1]",
                               "deadline": ".col-md-6 + .col-md-6 .ats-normal-font",
                               "description": ".ats-normal-font.col-12"})
                suggestion.update(detail_attribute=attribute, identifier_attribute="data-param1",
                                  date_format="day_slash_month_year")
            break
    access_challenge = soup.select_one('iframe[src*="captcha"], form[action*="captcha"], #challenge-form')
    if access_challenge:
        category = "restricted"
        suggestion = None
    elif suggestion:
        category = "supported"
    elif structured:
        category = "configuration_required"
    elif platform or structured or soup.select_one("#app, #root"):
        category = "unsupported"
    else:
        category = "configuration_required" if links else "unknown_structure"
    return {
        "category": category, "http_status": page.status, "content_type": page.content_type,
        "url": page.url, "redirects": page.redirects, "platform": platform,
        "structured_jobposting": structured, "links": links, "suggestion": suggestion,
        "suggested_adapter": "static_html" if suggestion else "jobposting" if structured else None,
        "linked_platforms": list(linked_platforms.values()),
        "pagination": bool(soup.select_one('a[rel="next"], .pagination, [aria-label="Pagination"]')),
        "pagination_transport": ("link" if soup.select_one('a[rel="next"][href]') else
                                 "interactive_or_unmapped" if soup.select_one('.pagination, [aria-label="Pagination"]') else "none"),
        "onboarding": "configuration_proposed" if suggestion or structured else category,
    }


def date_value(text, date_format="iso"):
    """Keep only source dates with unambiguous ISO precision in the normalized field."""
    if date_format == "day_slash_month_year":
        text = re.sub(r"^(?:Posted|Closing Date):\s*", "", text, flags=re.IGNORECASE)
        try:
            return datetime.strptime(text, "%d/%m/%Y").date().isoformat()
        except ValueError:
            pass
    if date_format == "day_month_year":
        text = re.sub(r"^Posted on\s+", "", text, flags=re.IGNORECASE)
        for pattern in ("%d %b %Y", "%d %B %Y"):
            try:
                return datetime.strptime(text, pattern).date().isoformat()
            except ValueError:
                continue
    if re.match(r"^\d{4}-\d{2}-\d{2}T", text):
        try:
            return datetime.fromisoformat(text).date().isoformat()
        except ValueError:
            return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        return None
    return text if parsed.isoformat() == text else None


def collect(page, configuration):
    """Return parsed rows and coverage, preserving unknown values and original field evidence."""
    if inspect(page)["category"] == "restricted":
        raise CollectionFailure("The page presents an access challenge.", "restricted")
    selectors = configuration.compiled()
    soup = BeautifulSoup(page.text, "html.parser")
    rows = selectors["rows"].select(soup, limit=configuration.max_vacancies + 1)
    evidence_empty = selectors.get("empty")
    next_url, paginated, token = pagination(soup, page.url, configuration, selectors)
    if not rows:
        marker = evidence_empty.select_one(soup) if evidence_empty else None
        excerpt = marker.get_text(" ", strip=True) if marker else ""
        if not paginated and re.search(r"\b(?:no|0)\s+(?:open\s+|current\s+|available\s+)?(?:jobs|vacancies|positions|opportunities|openings)\b", excerpt, re.I):
            return {"status": "succeeded", "vacancies": [], "message": f"Confirmed empty page: {excerpt[:180]}", "confirmed_empty": True}
        raise CollectionFailure("No rows matched. Check the selectors or website structure.", "unknown_structure")
    vacancy_rows = {}
    duplicates = 0
    incomplete = len(rows) > configuration.max_vacancies or (paginated and not next_url)
    for row in rows[:configuration.max_vacancies]:
        elements = {key: selector.select_one(row) for key, selector in selectors.items() if key not in {"rows", "empty", "pagination"}}
        title = elements["title"].get_text(" ", strip=True)[:240] if elements["title"] else ""
        detail = safe_link(page.url, elements["detail"], configuration.detail_attribute)
        if not title or not detail:
            incomplete = True
            continue
        values = {key: element.get_text(" ", strip=True)[:6000 if key == "description" else 500]
                  for key, element in elements.items() if element is not None and key in TEXT_FIELDS}
        evidence = {key: {"selector": configuration.fields[key], "excerpt": value}
                    for key, value in values.items() if value}
        evidence["title"] = {"selector": configuration.title, "excerpt": title}
        evidence["detail_url"] = {"selector": configuration.detail, "excerpt": detail}
        application = safe_link(page.url, elements.get("application"), configuration.application_attribute)
        if application:
            evidence["application_url"] = {"selector": configuration.fields["application"], "excerpt": application}
        identifier = elements.get("identifier")
        identifier = (identifier.get(configuration.identifier_attribute) or identifier.get_text(" ", strip=True))[:180] if identifier else ""
        raw_identifier = identifier
        if identifier and configuration.identifier_path_segment is not None:
            parts = urlsplit(identifier).path.strip("/").split("/")
            segment = configuration.identifier_path_segment
            identifier = parts[segment] if segment < len(parts) else ""
        if identifier:
            evidence["external_id"] = {"selector": configuration.fields["identifier"], "excerpt": raw_identifier}
        closed = elements.get("closed")
        closure = closed.get_text(" ", strip=True)[:240] if closed else ""
        explicitly_closed = bool(re.fullmatch(r"(?:applications? (?:are |is )?)?(?:closed|expired|no longer accepting(?: applications)?|withdrawn)[.!]?", closure, re.I))
        if explicitly_closed:
            evidence["closure"] = {"selector": configuration.fields["closed"], "excerpt": closure}
        open_element = elements.get("open")
        open_text = open_element.get_text(" ", strip=True)[:240] if open_element else ""
        explicitly_open = bool(re.fullmatch(r"(?:applications? (?:are |is )?)?open|accepting applications", open_text, re.I))
        if explicitly_open:
            evidence["availability"] = {"selector": configuration.fields["open"], "excerpt": open_text}
        for field in ("publication_date", "deadline"):
            if field in values:
                values[field] = date_value(elements[field].get("datetime") or values[field], configuration.date_format)
                if values[field] and evidence.get(field) and elements[field].get("datetime"):
                    evidence[field]["datetime"] = values[field]
        vacancy = {
            **values, "key": "id:" + identifier if identifier else "url:" + detail,
            "external_id": identifier or None, "title": title, "detail_url": detail,
            "application_url": application, "status": "closed" if explicitly_closed else "open" if explicitly_open else "unknown",
            "evidence": {"url": page.url, "fields": evidence},
        }
        previous_link = vacancy_rows.get(detail)
        if previous_link and previous_link["key"] != vacancy["key"]:
            incomplete = True
        elif previous_link is None:
            vacancy_rows[detail] = vacancy
        else:
            duplicates += 1
    jobs = {}
    for vacancy in vacancy_rows.values():
        if vacancy["key"] in jobs and jobs[vacancy["key"]]["detail_url"] != vacancy["detail_url"]:
            incomplete = True
        else:
            jobs[vacancy["key"]] = vacancy
    return {"status": "partial" if incomplete or next_url else "succeeded", "incomplete": incomplete, "vacancies": list(jobs.values()),
            "message": "Some listing rows or pagination controls were incomplete." if incomplete else "Page processed.",
            "next_url": next_url, "continuation": token, "remaining": paginated,
            "duplicates": duplicates, "listings_observed": len(rows)}
