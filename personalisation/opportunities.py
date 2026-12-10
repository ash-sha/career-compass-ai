"""Read reviewed effective SQLite facts and adapt supported rules to profile checks."""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from database.pg_access import PostgresCatalog
from database.query_recruitment import DEFAULT_DATABASE, query
from database.recruitment_store import APPLICATION_ID, SCHEMA_VERSION, utc_timestamp
from pipeline.collection_http import utc_now
from pipeline.source_registry import load_sources
from .eligibility import (
    UNKNOWN, evaluate_requirement_group, overall_assessment, result,
)


# These exact reviewed phrases map only to explicit routes. Unrecognized wording stays unresolved.
CIVIL_DEGREE = {"level": "undergraduate", "specialisation": "Civil Engineering"}
MECHANICAL_DEGREE = {"level": "undergraduate", "specialisation": "Mechanical Engineering"}
TNPSC_ROUTES = {
    "Bachelor Degree in Civil Engineering": CIVIL_DEGREE,
    "Civil Engineering degree from a UGC-recognized university or institution": {
        **CIVIL_DEGREE, "institution_recognised": True,
    },
    "Mechanical Engineering degree from a UGC-recognized university or institution": {
        **MECHANICAL_DEGREE, "institution_recognised": True,
    },
    "B.E. or B.Tech. in Mechanical Engineering from a recognized university or institute": [
        {**MECHANICAL_DEGREE, "degree_type": degree, "institution_recognised": True}
        for degree in ("B.E.", "B.Tech.")
    ],
    "B.E. in Civil": {**CIVIL_DEGREE, "degree_type": "B.E.", "institution_recognised": True},
    "B.Tech in Civil Engineering": {**CIVIL_DEGREE, "degree_type": "B.Tech.", "institution_recognised": True},
    "B.Sc. with Geology as main subject from a UGC-recognized university": {
        "level": "undergraduate", "degree_type": "B.Sc.", "specialisation": "Geology",
        "subjects": ["Geology"], "institution_recognised": True,
    },
}
OTHER_SCOPES = {
    "reservation": ("reservation_category", "age_concession"),
    "language": ("language_requirement",),
    "nationality": ("nationality_requirement",),
    "domicile": ("domicile_requirement",),
    "physical_medical": ("physical_test", "medical_requirement"),
    "professional_registration": ("professional_registration",),
    "other_mandatory": ("eligibility_condition",),
}


def connect_read_only(path):
    """Open only the approved recruitment store and avoid creating side databases."""
    if isinstance(path, PostgresCatalog):
        return path.open()
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    if (db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
            or db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION):
        db.close()
        raise ValueError("Unsupported recruitment database")
    return db


def list_reviewed_jobs(database=DEFAULT_DATABASE, *, at=None, known_at=None):
    """Build stable reviewed post records and use the existing strict application-status view."""
    instant = utc_timestamp(at) if at else utc_now()
    knowledge = utc_timestamp(known_at) if known_at else instant
    clock = {"known_at": knowledge, "effective_at": instant}
    with closing(connect_read_only(database)) as db:
        db.execute("BEGIN")
        notices = {row["notification_key"]: row for row in query(db, "notifications")}
        facts = query(db, "facts", **clock)
        statuses = {(row["notification_key"], row["post_key"]): row["application_status"]
                    for row in query(db, "status", **clock)}
        citations = {}
        for row in query(db, "history"):
            if row["review_status"] not in {"verified", "not_applicable"} or not row["selected_at_utc"]:
                continue
            citations.setdefault(row["fact_id"], {})[(row["observed_url"], row["pdf_page"], row["excerpt"])] = {
                "criterion": row["field_code"], "source_url": row["observed_url"], "page": row["pdf_page"],
                "quote": row["excerpt"], "sha256": row["sha256"],
                "reviewed_at": row["selected_at_utc"], "effective_at": row["effective_at_utc"],
            }

    by_post = {}
    for row in facts:
        if row["post_key"] is None or row["notification_key"] not in notices:
            continue
        identity = (row["notification_key"], row["post_key"])
        slots = by_post.setdefault(identity, {})
        evidence = [citation for citation in citations.get(row["fact_id"], {}).values()
                    if citation["reviewed_at"] <= knowledge]
        slots[(row["field_code"], row["scope_key"])] = {**row, "evidence": evidence}
    sources = load_sources()
    jobs = []
    for (notice_key, post_key), slots in sorted(by_post.items()):
        title = slot_value(slots, "title")
        if not isinstance(title, str):
            continue
        notice = notices[notice_key]
        publisher = sources[notice["source_key"]]
        jobs.append({
            "job_id": json.dumps([notice_key, post_key], separators=(",", ":")),
            "notification_key": notice_key, "source_listing_key": notice["source_listing_key"], "post_key": post_key,
            "source_key": notice["source_key"], "title": title, "organisation": publisher["publisher_name"],
            "government_type": publisher["government_type"], "state": publisher["region"],
            "department": slot_value(slots, "department"), "location": slot_value(slots, "location"),
            "job_category": slot_value(slots, "job_category"), "role_type": slot_value(slots, "role_type"),
            "employment_type": slot_value(slots, "employment_type"), "salary": slot_value(slots, "salary"),
            "application_status": statuses.get((notice_key, post_key), "unknown"),
            "deadline": slot_value(slots, "application_closes"),
            "deadline_utc": slot_value(slots, "application_closes_utc"),
            "application_timezone": publisher["timezone"], "application_url": slot_value(slots, "application_portal"),
            "official_notice_url": notice["official_notification_url"], "fact_slots": slots,
            "deadline_evidence": slot_evidence(slots, ("application_closes", "main"), ("application_closes_utc", "main")),
            "evaluated_at": instant,
        })
    return jobs


def slot_value(slots, code, scope="main"):
    """Only available reviewed values with source evidence may drive a check."""
    row = slots.get((code, scope), {})
    return row.get("value") if row.get("availability") == "available" and row.get("evidence") else None


def slot_evidence(slots, *keys):
    """Retain evidence from each fact used to build a check."""
    return [evidence for key in keys for evidence in slots.get(key, {}).get("evidence", [])]


def education_rule(job, education):
    """Translate recognised reviewed predicates or exact state qualification phrases."""
    if isinstance(education, dict) and ("kind" in education or "operator" in education):
        return education
    if not isinstance(education, dict) or not education.get("routes") or job["source_key"] != "tnpsc":
        return {"kind": "unsupported_education"}
    cutoff = slot_value(job["fact_slots"], "qualification_cutoff")
    requirements = []
    for phrase in education["routes"]:
        mapped = TNPSC_ROUTES.get(phrase)
        if not mapped or not cutoff or education.get("certificate") or education.get("alternative_condition"):
            requirements.append({"kind": "unsupported_education"})
            continue
        for route in mapped if isinstance(mapped, list) else [mapped]:
            requirements.append({"kind": "education", "completed_by": cutoff,
                                 "unresolved_equivalence": True, **route})
    return {"operator": "OR", "requirements": requirements}


def make_check(name, rule, source_requirement, profile, evidence, *, blocking=True, exceptions=()):
    """Evaluate the supported part of a requirement and expose any unresolved applicability."""
    status, reason, missing = evaluate_requirement_group(rule, profile)
    warnings = []
    if any(citation.get("effective_at") is None for citation in evidence):
        warnings.append("The review selection has no recorded official effective instant.")
    if status == UNKNOWN and not evidence:
        warnings.append("Reviewed evidence for this requirement is unavailable.")
    relevant = {
        "age": profile.get("date_of_birth"),
        "education": [{key: row[key] for key in ("level", "name", "degree_type", "specialisation",
                         "completion_date", "percentage", "cgpa", "subjects", "certifications",
                         "institution_recognised", "status") if key in row} for row in profile.get("qualifications", [])],
        "experience": [{key: row[key] for key in ("domain", "start_date", "end_date", "type", "status") if key in row}
                       for row in profile.get("experience", [])],
        "reservation": profile.get("category"), "language": profile.get("languages"),
        "nationality": profile.get("nationality"), "domicile": profile.get("domicile"),
        "professional_registration": profile.get("registrations"),
    }
    return {**result(name, status, reason, requirement=source_requirement, user_value=relevant.get(name),
                     evidence=evidence, missing=missing, exceptions=exceptions, warnings=warnings),
            "blocking": blocking}


def evaluate_job_eligibility(job, profile):
    """Assess supported reviewed dimensions while exposing remaining coverage gaps."""
    slots = job["fact_slots"]
    checks = []
    coverage_complete = slot_value(slots, "eligibility_coverage") == "complete"

    bands = [(code, scope) for code, scope in slots if code == "age_band" and slot_value(slots, code, scope)]
    age = slot_value(slots, "age_band")
    age_keys = bands if isinstance(age, dict) and len(bands) == 1 else []
    if age_keys:
        age = {"unresolved_relaxation": not coverage_complete, **age, "kind": "age"}
    elif job["source_key"] == "tnpsc":
        maximum = slot_value(slots, "maximum_age", "tnpsc_others")
        minimum = slot_value(slots, "age_requirement")
        match = re.fullmatch(r"The candidates should have completed the age of (\d+) years for all the posts\.",
                             minimum or "")
        as_of = slot_value(slots, "age_reference_date")
        age = {"kind": "age", "unresolved_relaxation": True}
        if match:
            age["minimum"] = int(match[1])
        if maximum:
            age.update(maximum)
        if as_of:
            age["as_of"] = as_of
        age_keys = [("age_requirement", "main"), ("age_reference_date", "main"), ("maximum_age", "tnpsc_others"),
                    ("maximum_age", "tnpsc_listed_communities"), ("age_concession", "tnpsc_others")]
    else:
        age = {"kind": "age"}
    checks.append(make_check("age", age, age, profile, slot_evidence(slots, *age_keys),
                             exceptions=["The ordinary bound is checked. Source-specific exceptions require review."]))

    education = slot_value(slots, "education")
    checks.append(make_check("education", education_rule(job, education), education, profile, slot_evidence(
        slots, ("education", "main"), ("qualification_cutoff", "main"))))

    experience = slot_value(slots, "experience_requirement") or slot_value(slots, "experience")
    if experience in ("preference_only", "no_mandatory_experience_in_qualification_row"):
        experience_rule = {"not_applicable": True}
    elif isinstance(experience, dict):
        experience_rule = {**experience, "kind": "experience", "domain": experience.get("domain") or experience.get("area")}
    else:
        experience_rule = {"kind": "experience"}
    checks.append(make_check("experience", experience_rule, experience, profile, slot_evidence(
        slots, ("experience", "main"), ("experience_requirement", "main"))))

    for name, codes in OTHER_SCOPES.items():
        keys = [key for key in slots if key[0] in codes]
        requirements = [slot_value(slots, *key) for key in keys if slot_value(slots, *key) is not None]
        evidence = slot_evidence(slots, *keys)
        rule = {"kind": "unsupported"}
        if (len(keys) == 1 and evidence
                and slots[keys[0]].get("availability") == "not_applicable"):
            rule = {"not_applicable": True}
        elif requirements and all(isinstance(item, dict) and ("kind" in item or "operator" in item)
                                  for item in requirements):
            rule = {"operator": "AND", "requirements": requirements}
        check = make_check(name, rule, requirements, profile, evidence, blocking=False)
        if rule.get("kind") == "unsupported":
            check["explanation"] = "This dimension needs reviewed applicability and complete rule coverage."
        checks.append(check)
    missing_profile = []
    if not profile.get("date_of_birth"):
        missing_profile.append("date_of_birth")
    if not profile.get("qualifications"):
        missing_profile.append("qualifications")
    elif checks[1]["status"] == UNKNOWN and education and any(
            not row.get("completion_date") or not row.get("status") or not row.get("specialisation")
            for row in profile["qualifications"]):
        missing_profile.append("qualification completion, status or specialisation")
    if checks[2]["status"] == UNKNOWN and isinstance(experience, dict) and not profile.get("experience_complete"):
        missing_profile.append("relevant experience records")
    # The real dataset currently has no reviewed declaration of complete mandatory coverage.
    if coverage_complete:
        for check in checks:
            check["blocking"] = True
    return {"eligibility_assessment": overall_assessment(checks, coverage_complete=coverage_complete), "checks": checks,
            "coverage_complete": coverage_complete,
            "missing_profile_information": missing_profile,
            "unresolved_requirements": [check["requirement_name"] for check in checks if check["status"] == UNKNOWN]}


def public_job(job):
    """Return a serializable job view while preserving the selected facts and evidence."""
    return {**{key: value for key, value in job.items() if key != "fact_slots"},
            "reviewed_facts": list(job["fact_slots"].values())}


def get_job_details(job_id, database=DEFAULT_DATABASE, *, include_rules=False, **clock):
    """Retrieve one reviewed opportunity by its stable notice/post identifier."""
    for job in list_reviewed_jobs(database, **clock):
        if job["job_id"] == job_id:
            return job if include_rules else public_job(job)
    raise KeyError("Unknown reviewed opportunity")


def list_open_jobs(database=DEFAULT_DATABASE, **clock):
    """Return reviewed posts with verified open status for the specified instant."""
    return [public_job(job) for job in list_reviewed_jobs(database, **clock) if job["application_status"] == "open"]
