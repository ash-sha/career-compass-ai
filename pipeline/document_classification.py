"""Assign a preliminary processing route from the PDF's own opening text.

Input is a list of canonical page records and an optional observed listing title.
Output includes the category, evidence excerpt and suggested route. The document
processor uses the result for review only. No listing metadata can create a job.
"""

import re  # Match explicit intent phrases instead of broad job-related keywords.

# Explicit updates and lifecycle events take precedence over generic application language.
RULES = (
    ("corrigendum_or_amendment", r"^\s*(?:revised\s+)?(?:corrigendum|addendum|amendment)\b|\bthe\s+following\s+amendments\s+are\s+made\b", "amendment_review"),
    ("recruitment_cancellation", r"\b(?:cancellation\s+of\s+(?:the\s+)?recruitment|recruitment\s+(?:hereby\s+)?(?:stands\s+|is\s+)?cancelled)\b", "recruitment_status_review"),
    ("revised_recruitment_notification", r"\brevised\s+(?:recruitment\s+(?:notification|notice)|notification\s+for\s+recruitment)\b", "revision_review"),
    ("answer_key_notice", r"\buploading\s+of\s+(?:(?:tentative|final)\s+)?answer\s+keys?\b", "supplementary_review"),
    ("result", r"\bdeclaration\s+of\s+(?:(?:the\s+)?(?:final\s+)?result|first\s+round\s+of\s+tentative\s+allocation)\b|^\s*(?:final\s+)?result\s+of\b", "supplementary_review"),
    ("admit_card_announcement", r"\b(?:download|issuance\s+of|availability\s+of)\s+(?:the\s+)?(?:admit\s+cards?|admission\s+certificates?)\b", "supplementary_review"),
    ("examination_schedule", r"\b(?:schedule|scheduling|rescheduling)\s+of\s+(?:(?:the|various)\s+)?(?:examinations?|(?:staff\s+selection\s+commission)\s+examinations?)\b|^\s*examination\s+schedule\b", "examination_date_review"),
    ("vacancy_revision", r"\b(?:revised|final|updated)\s+vacanc(?:y|ies)\s+(?:for|of|position)\b", "vacancy_update_review"),
    ("application_instructions", r"^\s*instructions\s+(?:to|for)\s+applicants\s*$|\bnotice\s+regarding\s+(?:extension\s+of\s+(?:the\s+)?(?:application|correction)\s+window|application\s+instructions)\b", "application_details_review"),
    ("other_announcement", r"^\s*(?:public\s+advisory|holiday\s+notice|office\s+closure)\b", "supplementary_review"),
)

RECRUITMENT = re.compile(
    r"\binvites?\s+applications\s+for\s+(?:filling|recruitment)\b"
    r"|\bapplications\s+are\s+invited\b[^.]{0,220}?\b(?:direct\s+)?recruitment\b"
    r"|\bwill\s+hold\b[^.]{0,180}?\b(?:for\s+filling\s+up|for\s+(?:direct\s+)?recruitment\s+(?:to|of))\b",
    re.IGNORECASE,
)
APPLICATION_WINDOW = re.compile(r"\bdates?\s+for\s+submission\s+of\s+(?:online\s+)?applications\b", re.IGNORECASE)
# These cues only flag contradictions. They never assign a classification on their own.
TITLE_FAMILIES = {
    "selection_posts": r"\bselection\s+posts?\b",
    "combined_graduate_level": r"\bcombined\s+graduate\s+level\b|\bcgle?\b",
    "stenographer": r"\bstenograph(?:er|ers|y)\b",
}


def evidence(page, match):
    """Record the verbatim matched fragment and its physical page."""
    return {"pdf_page": page["pdf_page"], "printed_page": page["printed_page"],
            "excerpt": match.group(0).strip()}


def classify_document(pages, listing_title=None):
    """Return an evidence-based candidate category or unknown for manual review."""
    category, route = "unknown", "manual_review"
    supporting = []
    page = pages[0] if pages else None
    opening = page["text"][:7500] if page else ""
    # A recruitment invitation is stronger than schedules cited inside a full notice.
    invitation = RECRUITMENT.search(opening)
    window = APPLICATION_WINDOW.search(opening)
    for candidate, pattern, candidate_route in RULES:
        scope = opening[:2200]  # Avoid interpreting requirements and annexures as standalone events.
        match = re.search(pattern, scope, re.IGNORECASE | re.MULTILINE)
        if not match:
            continue
        if candidate == "examination_schedule" and invitation and window:
            continue
        category, route = candidate, candidate_route
        supporting.append(evidence(page, match))
        # A result corrigendum attaches to the result and does not imply an eligibility change.
        if category == "corrigendum_or_amendment":
            target = re.search(r"\bsubject:\s*[-–]?\s*declaration\s+of\s+result\b", scope, re.IGNORECASE)
            if target:
                route = "supplementary_review"
                supporting.append(evidence(page, target))
        break
    if category == "unknown" and invitation:
        category, route = "original_recruitment_notification", "new_recruitment_review"
        supporting.append(evidence(page, invitation))
        if window:
            supporting.append(evidence(page, window))

    title = listing_title or ""
    warnings = []
    # Compare distinct exam-family cues only when both sides actually name one.
    named_title = {name for name, pattern in TITLE_FAMILIES.items() if re.search(pattern, title, re.IGNORECASE)}
    named_document = {name for name, pattern in TITLE_FAMILIES.items() if re.search(pattern, opening[:1800], re.IGNORECASE)}
    if named_title and named_document and named_title.isdisjoint(named_document):
        warnings.append("listing_document_conflict")
    if category == "unknown":
        warnings.append("insufficient_document_classification_evidence")
    return {
        "category": category, "route": route, "review_status": "review_required",
        "evidence": supporting, "warnings": warnings,
    }
