"""Evaluate independent extraction drafts against all 53 Stage 2 assertions.

Input is a Stage 7 bundle and the reference fixture, used only here for
comparison. Output records each outcome and field-level counts as JSON.
"""

import argparse  # Read paths for independent predictions and references.
import json
from collections import Counter, defaultdict  # Aggregate outcomes without implying corpus-wide accuracy.
from pathlib import Path

from .validate_recruitment import normal_value, normalized_quote, validate_drafts

DETERMINISTIC_TARGETS = {
    "notice_reference", "stated_upload_date", "application_opens", "application_closes",
    "fee_payment_closes", "general_correction_window", "application_portal", "standard_fee",
    "qualification_cutoff", "recruiting_organisation", "deadline_rule",
}


def reference_rows(fixture):
    """Yield expected assertions with their reviewed notice and optional exact post name."""
    for key, assertions in fixture["shared_facts"].items():
        for fact in assertions:
            yield key, None, fact
    for post in fixture["posts"]:
        title = next(fact["value"] for fact in post["facts"] if fact["field"] == "title")
        for fact in post["facts"]:
            yield post["notice"], title, fact
    for relation in fixture["amendment_relationships"]:
        yield "cgl", None, relation.get("evidence", relation.get("related_fact"))


def value_matches(expected, actual):
    """Compare typed values exactly and string values after conservative presentation normalization."""
    if isinstance(expected, str) and isinstance(actual, str):
        return normalized_quote(expected) == normalized_quote(actual)
    return expected == actual


def evaluate(bundle, fixture):
    """Report exact values, missing coverage and citation checks for this bounded sample."""
    accepted, rejected = validate_drafts(bundle)
    source_rows = {row["document"]["attachment_id"]: row for row in bundle["documents"]}
    outcomes = []
    by_field = defaultdict(Counter)
    for notice, title, fact in reference_rows(fixture):
        attachment = fixture["documents"][fact["evidence"]["document"]]["attachment_id"]
        wanted = normalized_quote(title) if title else None
        candidates = [row["claim"] for row in accepted
                      if row["document"]["attachment_id"] == attachment and row["claim"]["field"] == fact["field"]
                      and (normalized_quote(row["claim"]["post"]) if row["claim"]["post"] else None) == wanted]
        unsupported = [row for row in rejected if row["document"] == attachment
                       and row["claim"].get("field") == fact["field"]
                       and normalized_quote(row["claim"].get("post") or "") == (wanted or "")]
        field_targeted = (
            attachment in source_rows and title is None and fact["field"] in DETERMINISTIC_TARGETS
            and source_rows[attachment]["document"]["classification"]["route"] == "new_recruitment_review"
        )
        expected = normal_value(fact["field"], fact["value"])
        if fact["status"] in {"ambiguous", "extracted_unverified"}:
            outcome = "ambiguous" if candidates else "unsupported" if unsupported else "not_attempted"
        elif unsupported and not candidates:
            outcome = "unsupported"
        elif not candidates:
            outcome = "missing" if field_targeted else "not_attempted"
        elif any(claim["status"] == "ambiguous" for claim in candidates):
            outcome = "ambiguous"
        elif fact["status"] == "missing":
            outcome = "missing" if all(claim["normalized_value"] is None for claim in candidates) else "incorrect"
        elif all(claim["status"] == "unverified" and value_matches(expected, claim["normalized_value"])
                 for claim in candidates):
            outcome = "correct"
        else:
            outcome = "incorrect"
        by_field[fact["field"]][outcome] += 1
        outcomes.append({
            "notification": notice, "post": title, "field": fact["field"], "attachment": attachment,
            "fixture_status": fact["status"], "fixture_value": expected, "outcome": outcome,
            "expected_page": fact["evidence"]["pdf_page"],
            "predictions": [{"value": claim["normalized_value"], "method": claim["method"],
                             "pdf_page": claim["pdf_page"], "citation_match": claim["citation_match"]}
                            for claim in candidates],
        })
    counts = Counter(row["outcome"] for row in outcomes)
    totals = {key: counts[key] for key in ("correct", "incorrect", "missing", "ambiguous", "unsupported", "not_attempted")}
    posts = {(row["document"]["attachment_id"], normalized_quote(row["claim"]["post"]))
             for row in accepted if row["claim"]["field"] == "title"}
    return {
        "reference_assertions": len(outcomes), "documents_processed": len(source_rows),
        "draft_posts_identified": len(posts),
        "assertions_attempted": len(outcomes) - counts["not_attempted"],
        "outcomes": totals, "field_outcomes": by_field,
        "drafts_requiring_review": len(accepted), "rejected_drafts": len(rejected),
        "draft_citation_matches": sum(row["claim"]["citation_match"] for row in accepted),
        "matched_fixture_values_on_expected_page": sum(
            row["outcome"] == "correct" and any(p["pdf_page"] == row["expected_page"] for p in row["predictions"])
            for row in outcomes
        ),
        "assertion_results": outcomes,
    }



TNPSC_TARGETS = {
    "notice_reference", "application_opens", "application_closes", "recruiting_organisation", "notice_title",
    "advertisement_number", "notification_date", "application_portal", "title", "post_code", "age_reference_date",
    "minimum_age",
}


def evaluate_tnpsc(bundle, reference):
    """Compare value, post code and physical page on a separate bounded TNPSC reference set."""
    accepted, rejected = validate_drafts(bundle)
    rows, fields = [], defaultdict(Counter)
    for entry in reference["originals"]:
        for claim in entry["claims"]:
            field, post = claim["field"], claim.get("post_code")
            expected = normal_value(field, claim["value"])
            actual = [row["claim"] for row in accepted
                      if row["document"]["attachment_id"] == entry["attachment_id"]
                      and row["claim"]["field"] == field and row["claim"].get("post_code") == post]
            candidate_values = [item["normalized_value"] for item in actual]
            matching_values = [item for item in actual if value_matches(expected, item["normalized_value"])
                               or (field == "notice_reference" and expected.replace(" ", "") ==
                                   item["normalized_value"].replace(" ", ""))]
            if matching_values and len(matching_values) == len(candidate_values):
                outcome = "correct"
            elif candidate_values:
                outcome = "ambiguous" if any(item["status"] == "ambiguous" for item in actual) else "incorrect"
            else:
                unsupported = any(row["document"] == entry["attachment_id"] and
                                  row["claim"].get("field") == field and row["claim"].get("post_code") == post
                                  for row in rejected)
                outcome = "unsupported" if unsupported else "missing" if field in TNPSC_TARGETS else "not_attempted"
            page_match = any(item["pdf_page"] == claim["pdf_page"] for item in matching_values)
            fields[field][outcome] += 1
            rows.append({"field": field, "post_code": post, "outcome": outcome, "expected_page": claim["pdf_page"],
                         "matching_value_on_expected_page": page_match, "candidate_count": len(actual)})
    totals = Counter(row["outcome"] for row in rows)
    return {"reference_assertions": len(rows), "assertions_attempted": len(rows) - totals["not_attempted"],
            "outcomes": dict(totals), "draft_citation_matches": len(accepted), "rejected_drafts": len(rejected),
            "matched_fixture_values_on_expected_page": sum(row["matching_value_on_expected_page"] for row in rows),
            "field_outcomes": fields, "assertion_results": rows}


def main():
    """Evaluate a draft bundle and write all individual comparison outcomes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drafts", type=Path)
    parser.add_argument("reviewed", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source", choices=["ssc", "tnpsc"], default="ssc")
    args = parser.parse_args()
    evaluator = evaluate if args.source == "ssc" else evaluate_tnpsc
    result = evaluator(json.loads(args.drafts.read_text(encoding="utf-8")),
                      json.loads(args.reviewed.read_text(encoding="utf-8")))
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, ensure_ascii=False)
    print(json.dumps({key: value for key, value in result.items()
                      if key not in {"assertion_results", "field_outcomes"}}, indent=2))


if __name__ == "__main__":
    main()
