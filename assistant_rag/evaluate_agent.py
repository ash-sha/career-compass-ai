"""Measure actual native Qwen selections on fictional-profile and public questions."""

import json
import statistics
from pathlib import Path
from tempfile import TemporaryDirectory

from personalisation.profiles import save_profile
from .agent import run_agent
from .chat import session_scope

AT = "2026-12-09T18:00:00+05:30"


def evaluate_agent():
    """Return measured results with expected values, tool dependencies and citation checks."""
    with TemporaryDirectory() as folder:
        path = Path(folder) / "private.sqlite3"
        profile = save_profile({"date_of_birth": "2001-02-02", "qualifications": [
            {"level": "undergraduate", "degree_type": "B.E.", "specialisation": "Civil Engineering",
             "status": "completed", "completion_date": "2025-04-12", "institution_recognised": True}]}, path=path)
        authorised = session_scope(profile_id=profile["user_id"], profiles_path=path)
        cases = [
            ("How many reviewed posts are open overall?", ["recruitment_counts"], ["16"], {}),
            ("Find my open profile recommendations, then check the deadline for the top returned post. "
             "Use its post code for the deadline lookup.", ["recommendations", "application_deadlines"],
             ["potentially eligible", "2027-01-06T23:59"], {"session": authorised, "mode": "personalised"}),
            ("For my profile assess eligibility for post 3270 and tell me what is unresolved.",
             ["check_eligibility"], ["potentially eligible", "reservation"], {"session": authorised, "mode": "personalised"}),
            ("Compare reviewed education qualifications of posts 3270 and 3275, with page evidence.",
             ["job_details", "job_details"], ["Civil Engineering", "Mechanical Engineering"], {}),
            ("How did the SSC CGL Section Head pay level change after the corrigendum? The post code is cgl-section-head.",
             ["amendment_history"], ["7 → 6", "effective date is unknown"], {}),
            ("Can you establish a verified application deadline for TNPSC Group IV notification 11/2026?",
             ["application_deadlines"], ["unverified"], {}),
        ]
        responses = []
        for question, expected, terms, options in cases:
            output = run_agent(question, at=AT, **options)
            trace = [row for row in output["tool_trace"] if row["outcome"] == "executed"]
            tools = [row["tool"] for row in trace]
            found = iter(tools)
            sequence_ok = all(name in found for name in expected)
            depends = None
            if expected == ["recommendations", "application_deadlines"]:
                possible_posts = {row["post"] for row in output.get("recommendations", [])}
                depends = any(row["tool"] == "application_deadlines" and row["args"].get("post") in possible_posts
                              for row in trace)
            if expected == ["job_details", "job_details"]:
                depends = {row["args"].get("post") for row in trace if row["tool"] == "job_details"} >= {"3270", "3275"}
            ids = {row["evidence_id"] for row in output["citations"]}
            cites = {word.strip("[]") for word in output["answer"].split() if word.startswith("[A") and word.endswith("]")}
            matched = (sequence_ok and depends is not False and output["execution_mode"] == "agentic"
                       and all(term.casefold() in output["answer"].casefold() for term in terms)
                       and cites <= ids)
            responses.append({"question": question, "expected_tools": expected, "expected_terms": terms,
                              "matched": matched, "dependency_checked": depends,
                              "citation_references_valid": cites <= ids, "response": output})
    outputs = [row["response"] for row in responses]
    return {"questions": len(responses), "matched": sum(row["matched"] for row in responses),
            "actual_model_calls": sum(row["model_calls"] for row in outputs),
            "executed_tool_calls": sum(row["tool_calls"] for row in outputs),
            "successful_tools": sum(step["outcome"] == "executed" for row in outputs for step in row["tool_trace"]),
            "rejected_selections": sum(step["outcome"] == "rejected" for row in outputs for step in row["tool_trace"]),
            "multi_step_completed": sum(bool(row["matched"] and row["dependency_checked"]) for row in responses),
            "fallbacks": sum(row["execution_mode"] == "deterministic_fallback" for row in outputs),
            "incomplete": sum(row["execution_mode"] == "incomplete" for row in outputs),
            "mean_latency_ms": round(statistics.mean(row["elapsed_ms"] for row in outputs), 1),
            "mean_tool_calls": round(statistics.mean(row["tool_calls"] for row in outputs), 2),
            "cases": responses}


if __name__ == "__main__":
    print(json.dumps(evaluate_agent(), ensure_ascii=False, indent=2))
