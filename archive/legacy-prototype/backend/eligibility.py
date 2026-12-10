"""Evidence-backed, deterministic eligibility matching.

The LLM must not decide whether a candidate is eligible. This module compares
candidate facts with reviewed rule values and returns the evidence used.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field


EducationLevel = Literal[
    "10th", "12th", "diploma", "bachelors", "masters", "phd", "other"
]
ReservationCategory = Literal["UR", "EWS", "OBC", "SC", "ST", "PwBD"]
INDIA_TIME_ZONE = ZoneInfo("Asia/Kolkata")

EDUCATION_RANK = {
    "10th": 1,
    "12th": 2,
    "diploma": 3,
    "bachelors": 4,
    "masters": 5,
    "phd": 6,
    "other": 0,
}


class CandidateProfile(BaseModel):
    age: int | None = Field(default=None, ge=15, le=100)
    age_as_of: date | None = None
    date_of_birth: date | None = None
    category: ReservationCategory | None = None
    education: EducationLevel | None = None
    discipline: str | None = Field(default=None, max_length=120)
    state: str | None = Field(default=None, max_length=100)


class RuleEvidence(BaseModel):
    """A criterion plus a quote and source that a human has reviewed."""

    value: Any
    verified: bool = False
    source_url: str
    page: int | None = None
    quote: str
    reviewed_at: date | None = None


class OpportunityRules(BaseModel):
    opportunity_id: str
    title: str
    organisation: str
    official_notice_url: str
    application_url: str | None = None
    application_deadline: date | None = None
    deadline_evidence: RuleEvidence | None = None
    last_status_checked: date | None = None
    status: Literal["open", "upcoming", "closed", "unknown"] = "unknown"
    status_evidence: RuleEvidence | None = None
    publication_status: Literal["draft", "reviewed"] = "draft"

    # These values become matchable only when each RuleEvidence is reviewed.
    minimum_education: RuleEvidence | None = None
    accepted_disciplines: RuleEvidence | None = None
    categories: RuleEvidence | None = None
    minimum_age: RuleEvidence | None = None
    maximum_age_by_category: RuleEvidence | None = None
    eligible_states: RuleEvidence | None = None
    required_documents: RuleEvidence | None = None


class MatchResult(BaseModel):
    opportunity_id: str
    title: str
    organisation: str
    status: Literal["eligible", "not_eligible", "needs_review"]
    application_status: Literal["open", "upcoming", "closed", "unknown"]
    reasons: list[str]
    evidence: list[dict[str, Any]]
    deadline: date | None = None
    application_url: str | None = None
    official_notice_url: str


def _is_verified(rule: RuleEvidence | None) -> bool:
    return bool(
        rule
        and rule.verified
        and rule.reviewed_at
        and rule.quote.strip()
        and rule.source_url.strip()
    )


def _evidence(rule: RuleEvidence | None, criterion: str) -> dict[str, Any] | None:
    if not _is_verified(rule):
        return None
    assert rule is not None
    return {
        "criterion": criterion,
        "source_url": rule.source_url,
        "page": rule.page,
        "quote": rule.quote,
    }


def _age_on_reference(profile: CandidateProfile, reference_date: date | None) -> int | None:
    # Prefer an exact calculation when the user consented to sending DOB for this
    # one-time request. Otherwise compare an entered age only on the same date.
    if profile.date_of_birth and reference_date:
        return reference_date.year - profile.date_of_birth.year - (
            (reference_date.month, reference_date.day)
            < (profile.date_of_birth.month, profile.date_of_birth.day)
        )
    if profile.age is None or profile.age_as_of is None or reference_date is None:
        return None
    if profile.age_as_of != reference_date:
        return None
    return profile.age


def effective_application_status(opportunity: OpportunityRules, today: date | None = None) -> str:
    """Downgrade stale or unsupported status to unknown for public display."""
    today = today or datetime.now(INDIA_TIME_ZONE).date()
    if (
        opportunity.application_deadline
        and _is_verified(opportunity.deadline_evidence)
        and today > opportunity.application_deadline
    ):
        return "closed"
    if (
        not _is_verified(opportunity.status_evidence)
        or opportunity.last_status_checked is None
        or (today - opportunity.last_status_checked).days > 2
    ):
        return "unknown"
    return opportunity.status


def evaluate_match(
    profile: CandidateProfile,
    opportunity: OpportunityRules,
    *,
    today: date | None = None,
) -> MatchResult:
    today = today or datetime.now(INDIA_TIME_ZONE).date()
    current_status = effective_application_status(opportunity, today)
    reasons: list[str] = []
    evidence: list[dict[str, Any]] = []
    definite_mismatch = False
    missing_information = opportunity.publication_status != "reviewed"

    if opportunity.publication_status != "reviewed":
        reasons.append("Opportunity rules have not passed human review.")

    if _is_verified(opportunity.status_evidence):
        evidence.append(_evidence(opportunity.status_evidence, "application_status"))

    if current_status == "unknown":
        reasons.append("Application status is unknown or its verification is stale.")
        missing_information = True
    elif current_status == "closed":
        reasons.append("The verified application window is closed.")
        definite_mismatch = True
    elif current_status == "upcoming":
        reasons.append("The opportunity is upcoming; applications are not yet open.")
        missing_information = True

    if opportunity.application_deadline:
        if _is_verified(opportunity.deadline_evidence):
            evidence.append(_evidence(opportunity.deadline_evidence, "application_deadline"))
            if today > opportunity.application_deadline:
                reasons.append("The application deadline has passed.")
                definite_mismatch = True
        else:
            reasons.append("The application deadline has not been verified.")
            missing_information = True
    else:
        reasons.append("A verified application deadline is not available.")
        missing_information = True

    if _is_verified(opportunity.minimum_education):
        rule = opportunity.minimum_education
        evidence.append(_evidence(rule, "minimum_education"))
        required = str(rule.value)
        if profile.education is None:
            reasons.append("Add your highest qualification to assess education requirements.")
            missing_information = True
        elif required not in EDUCATION_RANK or profile.education not in EDUCATION_RANK:
            reasons.append("The education requirement needs manual review.")
            missing_information = True
        elif EDUCATION_RANK[profile.education] < EDUCATION_RANK[required]:
            reasons.append(f"The notice requires at least {required}.")
            definite_mismatch = True
    else:
        reasons.append("Verified education criteria are not available.")
        missing_information = True

    if _is_verified(opportunity.categories):
        rule = opportunity.categories
        evidence.append(_evidence(rule, "categories"))
        accepted = {str(item).upper() for item in rule.value}
        if profile.category is None:
            reasons.append("Add your reservation category to assess category requirements.")
            missing_information = True
        elif profile.category not in accepted:
            reasons.append("Your category is not listed among the accepted categories.")
            definite_mismatch = True
    else:
        reasons.append("Verified category criteria are not available.")
        missing_information = True

    max_age_rule = opportunity.maximum_age_by_category
    min_age_rule = opportunity.minimum_age
    if _is_verified(min_age_rule):
        rule = min_age_rule
        evidence.append(_evidence(rule, "minimum_age"))
        if isinstance(rule.value, dict):
            minimum_age = rule.value.get("minimum_age")
            reference_value = rule.value.get("age_as_of")
        else:
            minimum_age = rule.value
            reference_value = None
        reference_date = date.fromisoformat(reference_value) if reference_value else None
        candidate_age = _age_on_reference(profile, reference_date)
        if candidate_age is None or minimum_age is None:
            reasons.append("Age and its reference date are needed to assess the minimum age accurately.")
            missing_information = True
        elif candidate_age < int(minimum_age):
            reasons.append(f"The minimum age is {minimum_age} on the notice's reference date.")
            definite_mismatch = True
    else:
        reasons.append("Verified minimum-age criteria are not available.")
        missing_information = True

    if _is_verified(max_age_rule):
        reference_value = max_age_rule.value.get("age_as_of") if isinstance(max_age_rule.value, dict) else None
        reference_date = date.fromisoformat(reference_value) if reference_value else None
        candidate_age = _age_on_reference(profile, reference_date)
        evidence.append(_evidence(max_age_rule, "maximum_age_by_category"))
        if candidate_age is None or profile.category is None:
            reasons.append("Age and its reference date are needed to assess the age limit accurately.")
            missing_information = True
        else:
            category_limits = max_age_rule.value.get("maximum_age", {})
            maximum_age = category_limits.get(profile.category)
            if maximum_age is None:
                reasons.append("The maximum age for your category is not verified.")
                missing_information = True
            elif candidate_age > int(maximum_age):
                reasons.append(f"The age limit for {profile.category} is {maximum_age} on the notice's reference date.")
                definite_mismatch = True
    else:
        reasons.append("Verified age limits and category relaxations are not available.")
        missing_information = True

    if _is_verified(opportunity.accepted_disciplines):
        rule = opportunity.accepted_disciplines
        evidence.append(_evidence(rule, "accepted_disciplines"))
        accepted = {str(item).casefold() for item in rule.value}
        if profile.discipline is None:
            reasons.append("Add your discipline to assess subject-specific requirements.")
            missing_information = True
        elif accepted and "any" not in accepted and profile.discipline.casefold() not in accepted:
            reasons.append("Your discipline is not listed among the accepted disciplines.")
            definite_mismatch = True
    else:
        reasons.append("Verified discipline criteria are not available.")
        missing_information = True

    if _is_verified(opportunity.eligible_states):
        rule = opportunity.eligible_states
        evidence.append(_evidence(rule, "eligible_states"))
        accepted_states = {str(item).casefold() for item in rule.value}
        if profile.state is None:
            reasons.append("Add your state to assess state-specific eligibility.")
            missing_information = True
        elif accepted_states and "all india" not in accepted_states and profile.state.casefold() not in accepted_states:
            reasons.append("This opportunity is restricted to other states.")
            definite_mismatch = True
    else:
        reasons.append("Verified state criteria are not available.")
        missing_information = True

    status: Literal["eligible", "not_eligible", "needs_review"]
    if definite_mismatch:
        status = "not_eligible"
    elif missing_information:
        status = "needs_review"
    else:
        status = "eligible"

    return MatchResult(
        opportunity_id=opportunity.opportunity_id,
        title=opportunity.title,
        organisation=opportunity.organisation,
        status=status,
        application_status=current_status,
        reasons=reasons or ["All reviewed criteria match the supplied profile."],
        evidence=[item for item in evidence if item is not None],
        deadline=opportunity.application_deadline,
        application_url=opportunity.application_url,
        official_notice_url=opportunity.official_notice_url,
    )
