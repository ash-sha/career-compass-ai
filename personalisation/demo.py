"""Evaluate fictional profiles against manually specified real-post expectations."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

from database.query_recruitment import DEFAULT_DATABASE
from .eligibility import evaluate_requirement_group
from .opportunities import evaluate_job_eligibility, list_reviewed_jobs
from .profiles import get_user_profile, save_profile
from .recommendations import frontend_matches, get_personalised_recommendations

FIXTURE = Path(__file__).with_name("fixtures") / "demo.json"


def run_demo(database=DEFAULT_DATABASE):
    """Use a scratch profile database and leave every recruitment row untouched."""
    fixture = json.loads(FIXTURE.read_text())
    posts = [job for job in list_reviewed_jobs(database, at=fixture["at"])
             if job["source_listing_key"] == fixture["source_listing_key"] and job["post_key"] in fixture["posts"]]
    if {job["post_key"] for job in posts} != set(fixture["posts"]):
        raise ValueError("The expected real TNPSC reference posts were not found")
    expected_counts, assessment_counts, check_counts = Counter(), Counter(), Counter()
    outcomes, recommendations, synthetic, unsupported, additional_expected = [], {}, {}, 0, Counter()
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "demonstration-profiles.sqlite3"
        for example in fixture["profiles"]:
            payload = {**example["profile"], "qualifications": [fixture["qualifications"][key]
                                                                 for key in example["qualification_keys"]]}
            profile = save_profile(payload, path=path)
            profile = get_user_profile(profile["user_id"], path=path)
            for job in posts:
                assessment = evaluate_job_eligibility(job, profile)
                actual = assessment["eligibility_assessment"]
                code = job["post_key"]
                expected = next((key for key in ("potentially_eligible", "not_eligible")
                                 if code in example.get(key, [])), "insufficient_information")
                checks = {check["requirement_name"]: check for check in assessment["checks"]}
                for name in ("age", "education"):
                    if f"expected_{name}_status" in example:
                        matched = checks[name]["status"] == example[f"expected_{name}_status"]
                        additional_expected["correct" if matched else "incorrect"] += 1
                expected_counts["correct" if actual == expected else "incorrect"] += 1
                assessment_counts[actual] += 1
                check_counts.update(check["status"] for check in checks.values())
                unsupported += sum(check["status"] == "UNKNOWN" and not check["blocking"] for check in checks.values())
                outcomes.append({"profile": example["id"], "post_code": code, "expected": expected, "actual": actual,
                                 "checks": {name: check["status"] for name, check in checks.items()}})
            if "synthetic_experience_expected" in example:
                # Deliberately separate from the evidence-backed TNPSC eligibility results.
                status, _, _ = evaluate_requirement_group({"kind": "experience", "domain": "Geology",
                    "type": "employment", "years": 3, "as_of": "2026-07-01"}, profile)
                synthetic[example["id"]] = {"expected": example["synthetic_experience_expected"], "actual": status}
            report = get_personalised_recommendations(profile, database, at=fixture["at"])
            recommendations[example["id"]] = [{"post_code": card["post_key"], "status": card["status"],
                                                "preference_score": card["preference_score"]}
                                               for card in frontend_matches(report)]
    return {"at": fixture["at"], "fictional_profiles": len(fixture["profiles"]), "real_posts": len(posts),
            "individual_checks": sum(check_counts.values()), "check_statuses": dict(check_counts),
            "expected_overall_outcomes": {key: expected_counts[key] for key in ("correct", "incorrect")},
            "additional_expected_checks": dict(additional_expected),
            "unsupported_dimension_checks": unsupported,
            "assessments": {key: assessment_counts[key] for key in (
                "eligible", "potentially_eligible", "not_eligible", "insufficient_information")},
            "outcomes": outcomes, "active_recommendations": recommendations, "synthetic_experience": synthetic}


def main():
    """Write evaluation counts, outcomes and rankings as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recruitment", type=Path, default=DEFAULT_DATABASE)
    args = parser.parse_args()
    evaluation = run_demo(args.recruitment)
    print(json.dumps(evaluation, indent=2))
    return int(bool(evaluation["expected_overall_outcomes"]["incorrect"]
                    or evaluation["additional_expected_checks"].get("incorrect")
                    or any(row["expected"] != row["actual"] for row in evaluation["synthetic_experience"].values())))


if __name__ == "__main__":
    raise SystemExit(main())
