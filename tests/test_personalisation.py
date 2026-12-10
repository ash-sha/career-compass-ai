"""Validate private storage and synthetic rule edges against separately reviewed real fixtures."""

import json
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from personalisation.demo import run_demo
from personalisation.eligibility import (
    FAIL, NOT_APPLICABLE, PASS, UNKNOWN, calculate_age, evaluate_requirement_group, overall_assessment,
)
from personalisation.opportunities import evaluate_job_eligibility, list_open_jobs, list_reviewed_jobs
from personalisation.profiles import connect_profiles, delete_profile, get_user_profile, save_profile, validate_profile
from personalisation.recommendations import (
    frontend_matches, get_personalised_recommendations, get_requirement_evidence, get_upcoming_deadlines,
    rank_preference, recommendation_section,
)

WHEN_OPEN = "2026-12-09T18:00:00+05:30"


def outcome(rule, **profile):
    """Return just the status for synthetic predicate cases."""
    return evaluate_requirement_group(rule, profile)[0]


class LocalProfileTests(unittest.TestCase):
    def test_profile_crud_and_foreign_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "private.sqlite3"
            initial = save_profile({
                "qualifications": [{"level": "undergraduate"}, {"level": "diploma"}],
                "experience": [{"domain": "Civil Engineering"}, {"domain": "Planning"}],
                "preferences": {"government_types": ["state"]},
            }, path=path)
            key = initial["user_id"]
            self.assertEqual(initial, get_user_profile(key, path=path))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            updated = save_profile({"display_name": "Fictional Name"}, user_id=key, path=path)
            self.assertEqual(get_user_profile(key, path=path), updated)
            self.assertEqual(updated["qualifications"], [])
            self.assertTrue(delete_profile(key, path=path))
            self.assertFalse(delete_profile(key, path=path))
            with self.assertRaises(KeyError):
                get_user_profile(key, path=path)
            with closing(connect_profiles(path)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                for table in ("user_qualifications", "user_experiences", "user_preferences"):
                    self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_invalid_and_unnecessary_details(self):
        today = date(2026, 12, 9)
        invalid = [
            {"date_of_birth": "2026-12-10"}, {"date_of_birth": "04/01/2000"},
            {"qualifications": [{"level": "doctoral", "percentage": 100.1}]},
            {"qualifications": [{"level": "undergraduate", "completion_date": "2027-01-01"}]},
            {"qualifications": [{"level": "school"}, {"level": "school"}]},
            {"qualifications": [{"level": "school", "cgpa": 6}]},
            {"experience": [{"start_date": "2025-01-01", "end_date": "2024-01-01"}]},
            {"category": {"jurisdiction": "central", "label": "BCM"}},
            {"identity_document": "fictional"},
        ]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                validate_profile(payload, today=today)
        self.assertEqual(validate_profile({}, today=today)["qualifications"], [])


class DeterministicRulesTests(unittest.TestCase):
    def test_age_dates_boundaries_and_leap_year(self):
        rule = {"kind": "age", "minimum": 21, "maximum": 35, "as_of": "2026-07-01"}
        self.assertEqual(outcome(rule, date_of_birth="2005-07-01"), PASS)
        self.assertEqual(outcome(rule, date_of_birth="2005-07-02"), FAIL)
        self.assertEqual(outcome(rule, date_of_birth="1991-07-01"), PASS)
        self.assertEqual(outcome({**rule, "exclusive": True}, date_of_birth="1991-07-01"), FAIL)
        self.assertEqual(outcome({**rule, "as_of": None}, date_of_birth="2005-07-01"), UNKNOWN)
        self.assertEqual(outcome({"kind": "age", "minimum": 21, "as_of": "2026-07-01"},
                                 date_of_birth="2000-07-01"), UNKNOWN)
        self.assertEqual(outcome({"kind": "age", "minimum": 21, "unlimited_maximum": True, "as_of": "2026-07-01"},
                                 date_of_birth="1970-07-01"), PASS)
        self.assertEqual(calculate_age(date(2000, 2, 29), date(2025, 2, 28)), 24)
        self.assertEqual(calculate_age(date(2000, 2, 29), date(2025, 3, 1)), 25)
        window = {"kind": "age", "dob_from": "1995-07-02", "dob_through": "2005-07-01"}
        self.assertEqual(outcome(window, date_of_birth="1995-07-02"), PASS)
        self.assertEqual(outcome(window, date_of_birth="1995-07-01"), FAIL)
        self.assertEqual(outcome(window, date_of_birth="2005-07-02"), FAIL)

    def test_category_relaxation_certification_and_no_stacking(self):
        category = {"jurisdiction": "tamil_nadu", "labels": ["BCM"], "certified": True}
        alternative = {"condition": category, "age": {"maximum": 40}}
        rule = {"kind": "age", "as_of": "2026-07-01", "minimum": 21, "maximum": 35, "relaxations": [alternative]}
        profile = {"date_of_birth": "1988-06-01", "category": {"jurisdiction": "tamil_nadu",
                                                            "label": "BCM", "certified": True}}
        self.assertEqual(outcome(rule, **profile), PASS)
        self.assertEqual(outcome({**rule, "relaxations": [alternative, alternative]}, **profile), UNKNOWN)
        self.assertEqual(outcome(rule, date_of_birth=profile["date_of_birth"],
                                 category={"jurisdiction": "central", "label": "OBC"}), UNKNOWN)
        self.assertEqual(outcome(rule, date_of_birth=profile["date_of_birth"],
                                 category={"jurisdiction": "tamil_nadu", "label": "BCM"}), UNKNOWN)

    def test_education_subjects_marks_cutoff_and_boolean_groups(self):
        civil = {"kind": "education", "level": "undergraduate", "specialisation": "Civil Engineering",
                 "subjects": ["Surveying"], "minimum_percentage": 60, "completed_by": "2026-12-04"}
        certificate = {"kind": "education", "level": "professional", "certifications": ["C Certificate"]}
        qualified = {"level": "undergraduate", "specialisation": "Civil Engineering", "status": "completed",
                     "subjects": ["Surveying"], "percentage": 60, "completion_date": "2026-12-04"}
        profile = {"qualifications": [qualified], "qualifications_complete": True}
        self.assertEqual(outcome(civil, **profile), PASS)
        self.assertEqual(outcome({"operator": "OR", "requirements": [civil, certificate]}, **profile), PASS)
        self.assertEqual(outcome({"operator": "AND", "requirements": [civil, certificate]}, **profile), FAIL)
        professional = {"level": "professional", "status": "completed", "certifications": ["C Certificate"]}
        self.assertEqual(outcome({"operator": "AND", "requirements": [civil, certificate]},
                                 qualifications=[qualified, professional]), PASS)
        for key, invalid in (("percentage", 59.9), ("subjects", ["History"]), ("completion_date", "2026-12-05")):
            self.assertEqual(outcome(civil, qualifications=[{**qualified, key: invalid}],
                                     qualifications_complete=True), FAIL)
        missing_marks = {key: value for key, value in qualified.items() if key != "percentage"}
        self.assertEqual(outcome(civil, qualifications=[{**missing_marks, "cgpa": 9, "grading_scale": 10}]), UNKNOWN)
        it = {**qualified, "specialisation": "Information Technology"}
        self.assertEqual(outcome({**civil, "unresolved_equivalence": True}, qualifications=[it],
                                 qualifications_complete=True), UNKNOWN)
        self.assertEqual(outcome(civil, qualifications=[{**qualified, "level": "postgraduate"}],
                                 qualifications_complete=True), FAIL)

    def test_experience_overlap_completion_and_relevance(self):
        rule = {"kind": "experience", "domain": "Geology", "type": "employment", "years": 1,
                "as_of": "2025-12-31"}
        records = [
            {"domain": "Geology", "type": "employment", "start_date": "2025-01-01", "end_date": "2025-06-30"},
            {"domain": "Geology", "type": "employment", "start_date": "2025-02-01", "end_date": "2025-12-31"},
            {"domain": "History", "type": "employment", "start_date": "2024-01-01", "end_date": "2025-12-31"},
        ]
        self.assertEqual(outcome(rule, experience=records, experience_complete=True), PASS)
        self.assertEqual(outcome({**rule, "years": 2}, experience=records, experience_complete=True), FAIL)
        self.assertEqual(outcome(rule, experience=records[:1]), UNKNOWN)
        self.assertEqual(outcome(rule, experience=records[2:], experience_complete=True), FAIL)
        predicate = {**rule, "post_qualification": True, "qualification": {"level": "undergraduate"}}
        degree = {"level": "undergraduate", "status": "completed", "completion_date": "2025-03-01"}
        self.assertEqual(outcome(predicate, experience=records, qualifications=[degree], experience_complete=True), FAIL)
        self.assertEqual(outcome(predicate, experience=records), UNKNOWN)

    def test_overall_outcomes_and_sections(self):
        checks = lambda *statuses: [{"status": status, "blocking": True} for status in statuses]
        self.assertEqual(overall_assessment(checks(PASS, NOT_APPLICABLE), coverage_complete=True), "eligible")
        self.assertEqual(overall_assessment(checks(PASS, NOT_APPLICABLE)), "potentially_eligible")
        self.assertEqual(overall_assessment(checks(PASS, FAIL)), "not_eligible")
        self.assertEqual(overall_assessment(checks(PASS, UNKNOWN)), "insufficient_information")
        for status, expected in (("open", "eligible_open"), ("upcoming", "upcoming"), ("closed", "closed_or_historical"),
                                 ("unknown", "recruitment_verification_required"), ("cancelled", "closed_or_historical")):
            card = {"application_status": status, "eligibility_assessment": "eligible", "missing_profile_information": []}
            self.assertEqual(recommendation_section(card), expected)

    def test_preference_and_deadline_scoring_do_not_change_outcome(self):
        job = {"application_status": "open", "government_type": "state", "department": "Planning",
               "deadline_utc": "2026-12-10T10:00:00Z", "evaluated_at": "2026-12-09T10:00:00Z"}
        assessment = {"eligibility_assessment": "not_eligible", "checks": []}
        ranking = rank_preference(job, assessment, {"government_types": ["state"], "departments": ["Planning"]})
        self.assertEqual(ranking["preference_score"], 6)
        self.assertEqual(recommendation_section({**job, **assessment, **ranking}), "not_eligible")


class ReviewedRecruitmentTests(unittest.TestCase):
    def test_fictional_demo_and_actual_status_boundaries(self):
        evaluation = run_demo()
        self.assertEqual(evaluation["expected_overall_outcomes"], {"correct": 48, "incorrect": 0})
        self.assertEqual(evaluation["additional_expected_checks"].get("incorrect", 0), 0)
        self.assertEqual(evaluation["assessments"]["eligible"], 0)
        self.assertEqual(len(list_open_jobs(at=WHEN_OPEN)), 16)
        self.assertEqual(len(get_upcoming_deadlines(at=WHEN_OPEN)), 16)
        self.assertEqual(list_open_jobs(at="2027-01-07T00:00:00+05:30"), [])

    def test_recommendations_and_exact_page_evidence(self):
        profile = {"date_of_birth": "2005-07-01", "qualifications": [{
            "level": "undergraduate", "degree_type": "B.E.", "specialisation": "Civil Engineering", "status": "completed",
            "completion_date": "2025-07-01", "institution_recognised": True,
        }], "preferences": {"government_types": ["state"]}}
        report = get_personalised_recommendations(profile, at=WHEN_OPEN)
        self.assertEqual(report["eligible_open"], [])
        cards = frontend_matches(report)
        self.assertEqual({card["post_key"] for card in cards}, {"3270", "3273", "3859"})
        self.assertEqual({card["application_status"] for card in cards}, {"open"})
        self.assertTrue(all(card["status"] == "potentially_eligible" for card in cards))
        self.assertTrue(all(card["application_url"] == "https://www.tnpscexams.in" for card in cards))
        evidence = get_requirement_evidence(cards[0], "education")
        self.assertTrue(evidence[0]["source_url"].endswith(".pdf"))
        self.assertIn(6, {row["page"] for row in evidence})
        self.assertTrue(evidence[0]["quote"])
        self.assertEqual(json.loads(json.dumps(cards)), cards)
        expired = get_personalised_recommendations(profile, at="2027-01-07T00:00:00+05:30")
        self.assertEqual(frontend_matches(expired), [])
        self.assertEqual(len(expired["closed_or_historical"]), 16)
        unsupported = next(job for job in list_reviewed_jobs(at=WHEN_OPEN) if job["post_key"] == "3797")
        result = evaluate_job_eligibility(unsupported, profile)
        self.assertEqual(result["eligibility_assessment"], "insufficient_information")
