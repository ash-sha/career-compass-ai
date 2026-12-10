"""Run independent page-level retrieval and scoped answer checks."""

import argparse
import json
import statistics
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from personalisation.profiles import save_profile
from .chat import ask, session_scope
from .index import DEFAULT_INDEX, open_index
from .retrieval import retrieve

FIXTURE = Path(__file__).with_name("fixtures") / "retrieval.json"
AT = "2026-12-09T18:00:00+05:30"


def evaluate_retrieval(collection, *, limit=5):
    """Compare unique physical PDF pages against a small manually specified reference."""
    fixture = json.loads(FIXTURE.read_text())
    report = {}
    for method in ("keyword", "semantic", "hybrid"):
        rows, timings = [], []
        for item in fixture:
            start = time.monotonic()
            found = retrieve(item["question"], collection, method=method, limit=limit, filters=item["filters"])
            timings.append((time.monotonic() - start) * 1000)
            expected = {tuple(page) for page in item["pages"]}
            matches = [index for index, row in enumerate(found, 1) if (row["sha256"], row["page"]) in expected]
            rows.append({"question": item["question"], "reference_pages": len(expected), "hits": len(matches),
                         "rank": matches[0] if matches else None, "retrieved": len(found),
                         "precision_at_k": len(matches)/limit if expected else None,
                         "recall_at_k": len(matches)/len(expected) if expected else None})
        scored = [row for row in rows if row["reference_pages"]]
        report[method] = {"questions": len(rows), "scored_positive_queries": len(scored), "k": limit,
                          "precision_at_k": statistics.mean(row["precision_at_k"] for row in scored),
                          "recall_at_k": statistics.mean(row["recall_at_k"] for row in scored),
                          "hit_rate_at_k": statistics.mean(bool(row["rank"]) for row in scored),
                          "mrr_at_k": statistics.mean(1/row["rank"] if row["rank"] else 0 for row in scored),
                          "mean_latency_ms": round(statistics.mean(timings), 1), "cases": rows}
    return report


def evaluate_answers(collection):
    """Exercise exact answers, actual local documentary generation and personal tool isolation."""
    cases = [
        ("How many reviewed recruitment posts exist?", ("24",), {}),
        ("What government jobs are currently open?", ("16", "open"), {}),
        ("What is the application deadline for TNPSC 14/2026?", ("2027-01-06T23:59",), {}),
        ("What changed in the SSC CGL corrigendum?", ("7 → 6", "effective date is unknown"), {}),
        ("What is the deadline for TNPSC 11/2026?", ("unverified",), {}),
        ("What was the verified deadline extension for TNPSC 11/2026?", ("unverified",), {}),
        ("Explain the One Time Registration application process for TNPSC 14/2026.",
         ("registration",), {"actual_model": True}),
        ("What does the TNPSC 11C/2026 addendum say about Office Automation?",
         ("Office Automation",), {"notification": "11/2026", "actual_model": True}),
    ]
    with TemporaryDirectory() as directory:
        path = Path(directory) / "fictional.sqlite3"
        profile = save_profile({"date_of_birth": "2001-02-02", "qualifications": [
            {"level": "undergraduate", "degree_type": "B.E.", "specialisation": "Civil Engineering",
             "status": "completed", "completion_date": "2025-04-12", "institution_recognised": True}]}, path=path)
        session = session_scope(profile_id=profile["user_id"], profiles_path=path)
        cases.extend([
            ("Am I eligible for post 3270?", ("potentially eligible",), {"session": session, "mode": "personalised"}),
            ("What jobs can I apply for based on my profile?", ("0 confirmed eligible", "3 potentially eligible"),
             {"session": session, "mode": "personalised"}),
            ("What jobs can I apply for based on my profile?", ("authorised local profile",), {"mode": "personalised"}),
            ("What is the closing date for this post?", ("Select a specific",), {"mode": "job"}),
        ])
        result = []
        for question, wanted, options in cases:
            actual_model = options.pop("actual_model", False)
            answer = ask(question, at=AT, collection=collection, model="qwen2.5:7b" if actual_model else None,
                         **options)
            result.append({"question": question, "mode": answer["mode"], "route": answer["retrieval_route"],
                           "answer": answer["answer"], "llm_status": answer["llm_status"],
                           "expected_terms": list(wanted),
                           "matched": all(term.casefold() in answer["answer"].casefold() for term in wanted)
                           and (not actual_model or answer["llm_status"] == "completed"),
                           "elapsed_ms": answer["elapsed_ms"], "citations": answer["citations"]})
    return {"correct": sum(row["matched"] for row in result), "cases": result,
            "mean_latency_ms": round(statistics.mean(row["elapsed_ms"] for row in result), 1)}


def main():
    """Print measured evaluation results using the active local model and vector collection."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--only", choices=["retrieval", "answers"])
    args = parser.parse_args()
    collection = open_index(args.index)
    report = {}
    if args.only != "answers":
        report["retrieval"] = evaluate_retrieval(collection)
    if args.only != "retrieval":
        report["answers"] = evaluate_answers(collection)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
