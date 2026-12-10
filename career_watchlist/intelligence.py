"""Separate career evidence from vacancy-level visa and research pathway observations."""

import re

from . import reference

VISA = re.compile(r"\b(?:sponsor(?:ship|ed|ing)?|skilled worker)\b", re.I)
UNAVAILABLE = re.compile(r"(?:cannot|can not|unable to|will not|do not|does not|no)\s+(?:offer\s+|provide\s+)?(?:visa\s+)?sponsor|"
                         r"(?:cannot|unable|will not|do not)\b.{0,40}\bsponsorship|sponsor(?:ship|ed)?\b.{0,40}\b(?:not available|unavailable|not provided|not offered)", re.I)
CONDITIONAL = re.compile(r"\b(?:may|might|subject to|where eligible|where possible|eligible for|case.by.case|if eligible|consider)\b", re.I)
OFFERED = re.compile(r"\b(?:can|will|we|employer)\s+(?:offer|provide|sponsor)|"
                     r"(?:visa\s+)?sponsorship\s+(?:is\s+)?(?:available|offered|provided)|"
                     r"\bwe sponsor\b", re.I)
FUNDING = re.compile(r"\b(?:funded by|funding from|grant (?:from|reference|number|ref)|awarded by|funded through|grant funded)\b", re.I)
KTP = re.compile(r"\b(?:knowledge transfer partnership(?:s)?|KTP associate)\b", re.I)
DOCTORAL = re.compile(r"\b(?:PhD|doctoral)\b.{0,60}\b(?:studentship|candidate|position|opportunity|researcher|programme)\b|"
                      r"\b(?:studentship|funded PhD|self.funded PhD|UKRI CDT)\b", re.I)
PATTERNS = {
    "right_to_work": r"\b(?:right to work|permission to work|existing visa|international applicants?)\b",
    "contract_duration": r"\b(?:\d+[- ](?:year|month)s?|fixed.term)\b",
    "grant_reference": r"\b(?:grant|award)\s+(?:reference|number|ref\.?|no\.?)\s*[:#]?\s*[A-Z0-9][A-Z0-9/\-]+",
    "stipend": r"\bstipend\b",
    "tuition": r"\b(?:tuition|fee waiver|fees covered)\b",
    "supervisor": r"\b(?:supervisor|supervised by)\b",
    "research_topic": r"\b(?:research topic|project title|research project)\b",
    "university_partner": r"\b(?:university partner|knowledge.base partner)\b",
    "company_partner": r"\b(?:company partner|industry partner|business partner|in partnership with)\b",
    "responsibilities": r"\b(?:responsibilities|duties|you will)\b",
}


def excerpts(vacancy):
    """Read exact excerpts only from captured vacancy fields, retaining their locators."""
    evidence = vacancy.get("evidence", {})
    for field, item in evidence.get("fields", {}).items():
        text = item.get("excerpt")
        url = item.get("url") or evidence.get("url")
        if not text or not url or not url.startswith("https://"):
            continue
        for piece in re.split(r"(?<=[.!?;])\s+|\n+", text):
            piece = piece.strip()
            if piece:
                yield field, {"excerpt": piece[:650], "url": url, "selector": item.get("selector"),
                              "observed_at": item.get("observed_at") or vacancy.get("evidence_observed_at") or vacancy.get("last_seen"),
                              "scope": "detail" if item.get("url") and item["url"] != evidence.get("url") else "listing"}


def sponsorship_type(text):
    """Only classify language that refers to vacancy sponsorship or the Skilled Worker route."""
    if not VISA.search(text) or re.search(r"\b(?:sponsor a project|research sponsorship|sponsor licence only)\b", text, re.I):
        return None
    if not re.search(r"\b(?:visa|skilled worker|work permit|sponsorship)\b", text, re.I):
        return None
    if UNAVAILABLE.search(text):
        return "unavailable"
    if CONDITIONAL.search(text):
        return "conditional"
    if OFFERED.search(text):
        return "offered"
    return "ambiguous"


def assess(vacancy, versions):
    """Return specific source evidence and uncertainty, with no immigration eligibility decision."""
    visa, funding, ktp, doctoral = [], [], [], []
    metadata = {}
    for field, item in excerpts(vacancy):
        text = item["excerpt"]
        # Unrelated sponsor names and bare organisation identities cannot establish a visa outcome.
        if field in {"sponsorship", "right_to_work", "description", "required_qualifications", "responsibilities"}:
            category = sponsorship_type(text)
            if category and len(visa) < 8:
                candidate = {**item, "category": category}
                if candidate not in visa:
                    visa.append(candidate)
        affirmative = not re.search(r"\b(?:not funded by|no funding from|no grant|no external funding)\b", text, re.I)
        if affirmative and (FUNDING.search(text) or field == "research_funding"):
            if len(funding) < 8 and item not in funding:
                funding.append(item)
        explicit_ktp = field == "title" or field in {"description", "research_funding", "responsibilities"} and re.search(
            r"\b(?:this|the|funded by|as part of|for our|join)\b.{0,75}(?:knowledge transfer partnership|KTP associate)", text, re.I)
        if explicit_ktp and KTP.search(text) and len(ktp) < 6:
            ktp.append(item)
        if (field == "title" and DOCTORAL.search(text) or field == "description" and re.search(
                r"\b(?:this (?:PhD|studentship|doctoral)|funded PhD studentship|doctoral studentship)\b", text, re.I)) and len(doctoral) < 6:
            doctoral.append(item)
        for key, pattern in PATTERNS.items():
            if key not in metadata and (field == key or re.search(pattern, text, re.I)):
                metadata[key] = item

    categories = {item["category"] for item in visa}
    if "unavailable" in categories and categories & {"offered", "conditional"}:
        sponsorship = "conflicting"
    else:
        sponsorship = next((kind for kind in ("unavailable", "conditional", "offered", "ambiguous")
                            if kind in categories), "not_stated")

    host = reference.identity(vacancy.get("employer", ""), versions.get("hosts"))
    endorsed = []
    funder_version = versions.get("funders")
    if funder_version:
        for item in funding:
            text = reference.normalize(item["excerpt"])
            for key, names in funder_version["entries"].items():
                if len(key) >= 8 and re.search(r"\b" + re.escape(key) + r"\b", text):
                    endorsed.extend({"name": name, "source_url": funder_version["url"], "evidence": item} for name in names)
            if re.search(r"\bukri\b|\buk research and innovation\b", text):
                key = reference.normalize("UK Research and Innovation, and its Councils")
                endorsed.extend({"name": name, "source_url": funder_version["url"], "evidence": item}
                                for name in funder_version["entries"].get(key, ()))
    guidance = versions.get("guidance")
    context = {key: guidance[key] for key in ("url", "updated", "retrieved_at", "digest")} if guidance else None
    missing = ["Research contribution and applicant-specific requirements", "Documented time allocation and offer/HR confirmation"]
    if host["status"] != "verified":
        missing.append("Verified UKRI host identity")
    if not endorsed:
        missing.append("Named endorsed funder linked to the vacancy")
    if not metadata.get("grant_reference"):
        missing.append("Grant reference and award evidence")
    if not metadata.get("contract_duration"):
        missing.append("Contract duration")
    missing.append("Grant amount, duration and award type")
    pathway = ("relevant_pathway_evidence" if host["status"] == "verified" and endorsed else
               "further_verification" if funding or endorsed else "insufficient_evidence")
    self_funded = any(re.search(r"\bself[ -]funded\b", x["excerpt"], re.I) for x in doctoral)
    funded = any(re.search(r"\bfunded\b", re.sub(r"\bself[ -]funded\b", "", x["excerpt"], flags=re.I), re.I)
                 for x in doctoral)
    doctoral_status = ("conflicting" if self_funded and funded else "self_funded" if self_funded else
                       "funding_stated" if funded else "funding_unknown" if doctoral else "not_identified")
    return {"host": host, "sponsorship": sponsorship, "visa_evidence": visa, "funding_evidence": funding,
            "endorsed_funders": endorsed[:8], "ktp": bool(ktp), "ktp_evidence": ktp,
            "doctoral": doctoral_status, "doctoral_evidence": doctoral, "details": metadata,
            "global_talent": pathway, "guidance": context, "missing_pathway_evidence": missing}
