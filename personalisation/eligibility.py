"""Evaluate reviewed rule predicates using deterministic four-state results."""

import calendar
from datetime import date, timedelta

PASS, FAIL, UNKNOWN, NOT_APPLICABLE = "PASS", "FAIL", "UNKNOWN", "NOT_APPLICABLE"


def result(name, status, explanation, *, requirement=None, user_value=None, evidence=(),
           missing=(), exceptions=(), warnings=()):
    """Return a serializable check with reasons, scope and exact supporting evidence."""
    return {"requirement_name": name, "status": status, "explanation": explanation,
            "requirement": requirement, "user_value": user_value, "evidence": list(evidence),
            "missing_information": list(missing), "exceptions": list(exceptions), "warnings": list(warnings)}


def fold(value):
    """Compare explicit labels case-insensitively without inferring equivalence."""
    return " ".join(value.casefold().split()) if isinstance(value, str) else ""


def calculate_age(birth, reference):
    """Count completed birthdays. A leap-day birthday reaches the next age March 1 in a common year."""
    if birth > reference:
        raise ValueError("Birth falls after the reference date")
    return reference.year - birth.year - ((reference.month, reference.day) < (birth.month, birth.day))


def check_age_requirement(rule, profile):
    """Use source DOB bounds first and suppress a failure when an exception could cure it."""
    birth = profile.get("date_of_birth")
    if not birth:
        return UNKNOWN, "Date of birth is needed.", ["date_of_birth"]
    born = date.fromisoformat(birth)
    dob_from, dob_through = rule.get("dob_from"), rule.get("dob_through")
    as_of = rule.get("as_of")
    if dob_from or dob_through:
        lower = date.fromisoformat(dob_from) if dob_from else None
        upper = date.fromisoformat(dob_through) if dob_through else None
        outside_lower = bool(lower and (born < lower or (born == lower and rule.get("dob_from_exclusive"))))
        outside_upper = bool(upper and (born > upper or (born == upper and rule.get("dob_through_exclusive"))))
        if outside_upper:
            return FAIL, "Date of birth falls after the reviewed boundary.", []
        if outside_lower:
            if rule.get("unresolved_relaxation"):
                return UNKNOWN, "Date of birth exceeds the ordinary limit and relaxation is unresolved.", ["age exceptions"]
            return FAIL, "Date of birth falls before the reviewed boundary.", []
        if (lower or rule.get("unlimited_maximum")) and (upper or rule.get("unlimited_minimum")):
            return PASS, "Date of birth is within the published boundaries.", []
        return UNKNOWN, "The published date-of-birth boundary is met. The other bound is unresolved.", ["other age bound"]
    if not as_of or not any(key in rule for key in ("minimum", "maximum", "unlimited_maximum")):
        return UNKNOWN, "A reviewed age bound and reference date are required.", ["reviewed age bounds or reference date"]
    try:
        age = calculate_age(born, date.fromisoformat(as_of))
    except ValueError:
        return FAIL, "Birth date follows the reviewed age reference date.", []
    if "minimum" in rule and (age < rule["minimum"] or (rule.get("minimum_exclusive") and age == rule["minimum"])):
        return FAIL, f"Age {age} on {as_of} is below the reviewed minimum.", []
    maximum = rule.get("maximum")
    if maximum is not None and (age > maximum or (rule.get("exclusive") and age == maximum)):
        if rule.get("unresolved_relaxation"):
            return UNKNOWN, f"Age {age} exceeds the ordinary limit and relaxation requires review.", ["age exceptions"]
        return FAIL, f"Age {age} on {as_of} exceeds the reviewed limit.", []
    if maximum is None and not rule.get("unlimited_maximum"):
        return UNKNOWN, "The available age information does not establish the maximum.", ["maximum age"]
    return PASS, f"Age {age} on {as_of} meets the checked bounds.", []


def check_category_conditions(rule, profile):
    """Require the issuer's category and any explicit certification or eligibility flags."""
    category = profile.get("category") or {}
    if not category or category.get("jurisdiction") != rule.get("jurisdiction"):
        return UNKNOWN, "The issuer-specific category is unavailable.", ["category and issuing jurisdiction"]
    if category.get("label") not in rule.get("labels", []):
        return FAIL, "The supplied issuer category is outside this provision.", []
    if rule.get("certified") and category.get("certified") is not True:
        return UNKNOWN, "The provision requires certification evidence.", ["category certification"]
    if any(profile.get(key) is None for key in rule.get("flags", {})):
        return UNKNOWN, "Additional conditions apply to this provision.", list(rule["flags"])
    if any(profile.get(key) != value for key, value in rule.get("flags", {}).items()):
        return FAIL, "A required condition for this provision is not met.", []
    return PASS, "The supplied category and certification meet the checked provision.", []


def qualification_status(rule, qualification):
    """Compare one record with one explicitly admissible route."""
    for key in ("level", "degree_type", "specialisation", "name"):
        if key not in rule:
            continue
        if not qualification.get(key):
            return UNKNOWN
        if fold(qualification[key]) != fold(rule[key]):
            if key in {"degree_type", "specialisation", "name"} and rule.get("unresolved_equivalence"):
                return UNKNOWN
            return FAIL
    if qualification.get("status") != "completed":
        return FAIL if qualification.get("status") == "in_progress" else UNKNOWN
    if rule.get("institution_recognised"):
        if qualification.get("institution_recognised") is not True:
            return UNKNOWN if qualification.get("institution_recognised") is None else FAIL
    for key in ("subjects", "certifications"):
        if key in rule:
            if key not in qualification:
                return UNKNOWN
            supplied = {fold(item) for item in qualification[key]}
            if not {fold(item) for item in rule[key]} <= supplied:
                return FAIL
    if "minimum_percentage" in rule:
        if "percentage" not in qualification:
            return UNKNOWN
        if qualification["percentage"] < rule["minimum_percentage"]:
            return FAIL
    if rule.get("completed_by"):
        if not qualification.get("completion_date"):
            return UNKNOWN
        if qualification["completion_date"] > rule["completed_by"]:
            return FAIL
    return PASS


def check_qualification_requirement(rule, profile):
    """A matching record suffices. An incomplete profile cannot establish absence."""
    qualifications = profile.get("qualifications", [])
    statuses = [qualification_status(rule, item) for item in qualifications]
    if PASS in statuses:
        return PASS, "A supplied qualification matches this reviewed route.", []
    if UNKNOWN in statuses or not profile.get("qualifications_complete"):
        return UNKNOWN, "The supplied education does not resolve this route.", ["qualification details or equivalence"]
    return FAIL, "No supplied completed qualification matches this mandatory route.", []


def merged_days(intervals):
    """Count days in the union of half-open intervals."""
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return sum((end - start).days for start, end in merged)


def check_experience_requirement(rule, profile):
    """Count only relevant work completed by the reviewed cutoff, once per day."""
    cutoff = rule.get("as_of")
    if not cutoff:
        return UNKNOWN, "The applicable experience cutoff is unresolved.", ["experience reference date"]
    cutoff_day = date.fromisoformat(cutoff)
    end_boundary = cutoff_day + timedelta(days=1)
    qualification_day = None
    if rule.get("post_qualification"):
        matching = [item["completion_date"] for item in profile.get("qualifications", [])
                    if item.get("completion_date") and rule.get("qualification")
                    and qualification_status(rule["qualification"], item) == PASS]
        if not matching:
            return UNKNOWN, "The required qualifying completion date is unavailable.", ["qualifying completion date"]
        qualification_day = date.fromisoformat(min(matching))
    intervals, uncertain = [], False
    for record in profile.get("experience", []):
        compare = [key for key in ("domain", "type") if rule.get(key)]
        if any(record.get(key) and fold(record[key]) != fold(rule[key]) for key in compare):
            continue
        if any(not record.get(key) for key in compare) or not record.get("start_date"):
            uncertain = True
            continue
        if not record.get("end_date") and record.get("status") != "ongoing":
            uncertain = True
            continue
        start = date.fromisoformat(record["start_date"])
        if qualification_day:
            start = max(start, qualification_day + timedelta(days=1))
        end = min(end_boundary, date.fromisoformat(record["end_date"]) + timedelta(days=1)
                  if record.get("end_date") else end_boundary)
        if start < end:
            intervals.append((start, end))
    if "minimum_days" in rule:
        required = rule["minimum_days"]
    elif "years" in rule:
        year = end_boundary.year - rule["years"]
        start = end_boundary.replace(year=year, day=min(end_boundary.day, calendar.monthrange(year, end_boundary.month)[1]))
        required = (end_boundary - start).days
    else:
        return UNKNOWN, "A reviewed duration is required.", ["experience duration"]
    days = merged_days(intervals)
    if days >= required:
        return PASS, f"{days} qualifying days meet the reviewed duration.", []
    if uncertain or not profile.get("experience_complete"):
        return UNKNOWN, f"{days} qualifying days confirmed. The remaining experience is unresolved.", ["relevant dated work"]
    return FAIL, f"{days} qualifying days fall short of the reviewed duration.", []


def evaluate_age_with_relaxations(rule, profile):
    """Apply at most one reviewed alternative and defer unresolved or overlapping exceptions."""
    ordinary = check_age_requirement(rule, profile)
    alternatives = rule.get("relaxations", [])
    if not alternatives or ordinary[0] == PASS:
        return ordinary
    # The ordinary rule's explicit minimum is unchanged unless a complete reviewed alternative says otherwise.
    allowed, unresolved = [], False
    for alternative in alternatives:
        status, _, _ = check_category_conditions(alternative["condition"], profile)
        if status == PASS:
            allowed.append(alternative["age"])
        elif status == UNKNOWN:
            unresolved = True
    if len(allowed) > 1:
        return UNKNOWN, "Multiple reviewed relaxations may apply and precedence is unresolved.", ["relaxation precedence"]
    if len(allowed) == 1:
        relaxed = check_age_requirement({**rule, **allowed[0]}, profile)
        if relaxed[0] == PASS or not unresolved:
            return relaxed
    if unresolved:
        return UNKNOWN, "A reviewed relaxation may apply but supporting information is missing.", ["relaxation evidence"]
    return ordinary


def check_profile_value(rule, profile):
    """Compare exact reviewed nationality, domicile, language or registration labels."""
    field = rule.get("field")
    if field not in {"nationality", "domicile", "languages", "registrations"} or not rule.get("accepted"):
        return UNKNOWN, "The reviewed labels cannot be applied.", ["supported recruitment rule"]
    supplied = profile.get(field)
    if not supplied:
        return UNKNOWN, "The profile does not contain the required information.", [field]
    provided = supplied if isinstance(supplied, list) else [supplied]
    acceptable = {fold(item) for item in rule["accepted"]}
    if any(fold(item) in acceptable for item in provided):
        return PASS, "The supplied value matches an explicitly accepted label.", []
    if isinstance(supplied, list):
        return UNKNOWN, "No supplied value matches. The profile may omit applicable evidence.", [field]
    return FAIL, "The supplied value differs from the reviewed mandatory condition.", []


PREDICATES = {
    "age": evaluate_age_with_relaxations, "education": check_qualification_requirement,
    "experience": check_experience_requirement, "category": check_category_conditions,
    "profile_value": check_profile_value,
}


def evaluate_requirement_group(rule, profile):
    """Evaluate a small typed predicate or AND/OR group without substituting unknown data."""
    if rule.get("not_applicable") is True:
        return NOT_APPLICABLE, "The reviewed rule does not apply.", []
    mode = rule.get("operator")
    if mode in {"AND", "OR"}:
        children = [evaluate_requirement_group(child, profile) for child in rule.get("requirements", [])]
        statuses = {status for status, _, _ in children} - {NOT_APPLICABLE}
        missing = sorted({item for _, _, items in children for item in items})
        if not children:
            return UNKNOWN, f"{mode} group has no established requirements.", ["reviewed requirements"]
        if mode == "OR" and PASS in statuses:
            return PASS, "At least one reviewed alternative passes.", []
        if mode == "AND" and FAIL in statuses:
            return FAIL, "A mandatory component fails.", []
        if UNKNOWN in statuses:
            return UNKNOWN, f"{mode} group has unresolved requirements.", missing
        if not statuses:
            return NOT_APPLICABLE, "No applicable component remains.", []
        return (PASS, "All mandatory components pass.", []) if mode == "AND" else (
            FAIL, "No applicable alternative passes.", [])
    predicate = PREDICATES.get(rule.get("kind"))
    if predicate:
        return predicate(rule, profile)
    return UNKNOWN, "The reviewed condition has no supported executable predicate.", ["supported recruitment rule"]


def overall_assessment(checks, *, coverage_complete=False):
    """Aggregate mandatory results. A possible exception must already leave its check unknown."""
    if any(check["status"] == FAIL for check in checks):
        return "not_eligible"
    if coverage_complete and checks and all(check["status"] in {PASS, NOT_APPLICABLE} for check in checks):
        return "eligible"
    if any(check["status"] == PASS for check in checks) and not any(
        check.get("blocking", True) and check["status"] == UNKNOWN for check in checks
    ):
        return "potentially_eligible"
    return "insufficient_information"
