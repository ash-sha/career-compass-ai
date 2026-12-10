"""Rank reviewed opportunities after eligibility and application-status checks."""

from datetime import datetime, timedelta

from database.query_recruitment import DEFAULT_DATABASE
from .eligibility import PASS, fold
from .opportunities import evaluate_job_eligibility, list_reviewed_jobs, slot_evidence

PREFERENCE_WEIGHTS = {
    "government_types": ("government_type", 3), "states": ("state", 3),
    "locations": ("location", 2), "departments": ("department", 2),
    "job_categories": ("job_category", 2), "role_types": ("role_type", 1),
    "employment_types": ("employment_type", 1),
}
FIT_WEIGHTS = {"education": 4, "experience": 2}
DEADLINE_WEIGHT = 1
SALARY_WEIGHT = 2


def rank_preference(job, assessment, preferences):
    """Explain each positive contribution. Unknown attributes earn no points."""
    factors = []

    def add(factor, weight, explanation):
        factors.append({"factor": factor, "points": weight, "explanation": explanation})

    for preference, (field, weight) in PREFERENCE_WEIGHTS.items():
        wanted = {fold(value) for value in preferences.get(preference, [])}
        if job.get(field) and fold(job[field]) in wanted:
            add(field, weight, f"Matches preferred {field.replace('_', ' ')}: {job[field]}.")
    for check in assessment["checks"]:
        name = check["requirement_name"]
        if name in FIT_WEIGHTS and check["status"] == PASS:
            add(name, FIT_WEIGHTS[name], check["explanation"])
    salary = job.get("salary")
    if isinstance(salary, dict) and salary.get("currency") == "INR" and salary.get("period") == "monthly":
        minimum = salary.get("minimum")
        maximum = salary.get("maximum", minimum)
        preference_low = preferences.get("minimum_salary")
        preference_high = preferences.get("maximum_salary")
        if (type(minimum) in {int, float} and type(maximum) in {int, float}
                and (preference_low is not None or preference_high is not None)
                and (preference_low is None or maximum >= preference_low)
                and (preference_high is None or minimum <= preference_high)):
            add("salary", SALARY_WEIGHT, "The reviewed monthly INR pay range overlaps your preference.")
    if job["application_status"] == "open" and job.get("deadline_utc"):
        remaining = datetime.fromisoformat(job["deadline_utc"]) - datetime.fromisoformat(job["evaluated_at"])
        if timedelta(0) < remaining <= timedelta(days=7):
            add("deadline", DEADLINE_WEIGHT, "The reviewed deadline is within the next seven days.")
    return {"preference_score": sum(factor["points"] for factor in factors), "ranking_factors": factors}


def opportunity_card(job, assessment, ranking):
    """Serialize a frontend-ready opportunity without SQLite or Python-only values."""
    summary = {key: value for key, value in job.items() if key != "fact_slots"}
    support = []
    seen = set()
    all_evidence = [evidence for check in assessment["checks"] for evidence in check["evidence"]]
    all_evidence.extend(job.get("deadline_evidence", []))
    all_evidence.extend(slot_evidence(job.get("fact_slots", {}), ("application_portal", "main"), ("title", "main")))
    for citation in all_evidence:
        key = (citation["criterion"], citation["sha256"], citation["page"], citation["quote"])
        if key not in seen:
            seen.add(key)
            support.append(citation)
    reviewed = max((item["reviewed_at"] for item in support), default=None)
    reasons = [f"{check['requirement_name'].replace('_', ' ').title()}: {check['explanation']}"
               for check in assessment["checks"] if check["blocking"]]
    reasons.extend(factor["explanation"] for factor in ranking["ranking_factors"])
    return {**summary, **assessment, **ranking, "opportunity_id": job["job_id"],
            "status": assessment["eligibility_assessment"], "reasons": reasons, "evidence": support,
            "last_reviewed_at": reviewed}


def recommendation_section(card):
    """Separate verified availability from the personal assessment."""
    status = card["application_status"]
    assessment = card["eligibility_assessment"]
    if status in {"closed", "cancelled"}:
        return "closed_or_historical"
    if status == "upcoming":
        return "upcoming"
    if status != "open":
        return "recruitment_verification_required"
    if assessment == "eligible":
        return "eligible_open"
    if assessment == "potentially_eligible":
        return "potentially_eligible_open"
    if assessment == "not_eligible":
        return "not_eligible"
    if card["missing_profile_information"]:
        return "additional_user_information_required"
    return "recruitment_verification_required"


def get_personalised_recommendations(profile, database=DEFAULT_DATABASE, *, at=None, known_at=None):
    """Evaluate, bucket and deterministically rank reviewed opportunities."""
    report = {key: [] for key in (
        "eligible_open", "potentially_eligible_open", "upcoming", "additional_user_information_required",
        "recruitment_verification_required", "closed_or_historical", "not_eligible",
    )}
    for job in list_reviewed_jobs(database, at=at, known_at=known_at):
        assessment = evaluate_job_eligibility(job, profile)
        ranking = rank_preference(job, assessment, profile.get("preferences", {}))
        card = opportunity_card(job, assessment, ranking)
        report[recommendation_section(card)].append(card)
    for cards in report.values():
        cards.sort(key=lambda card: (-card["preference_score"], card["deadline_utc"] or "9999", card["job_id"]))
    return report


def frontend_matches(report):
    """Return the existing match-card array shape for active opportunities."""
    return [*report["eligible_open"], *report["potentially_eligible_open"]]


def get_upcoming_deadlines(database=DEFAULT_DATABASE, *, at=None, known_at=None):
    """Return verified deadlines from reviewed open and upcoming notices."""
    rows = [{key: job[key] for key in ("job_id", "title", "application_status", "deadline",
                                      "deadline_utc", "application_timezone", "deadline_evidence")}
            for job in list_reviewed_jobs(database, at=at, known_at=known_at)
            if job["application_status"] in {"open", "upcoming"} and job["deadline_utc"]]
    return sorted(rows, key=lambda row: (row["deadline_utc"], row["job_id"]))


def get_requirement_evidence(card, requirement_name):
    """Return the evidence already attached to a deterministic check."""
    return next((check["evidence"] for check in card["checks"]
                 if check["requirement_name"] == requirement_name), [])


def explain_eligibility_result(card):
    """Give callers the assessment and the exact checks used to produce it."""
    return {key: card[key] for key in ("job_id", "eligibility_assessment", "checks",
                                      "missing_profile_information", "unresolved_requirements")}
