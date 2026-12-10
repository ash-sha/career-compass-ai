"""Allow-listed read-only adapters between the native tool loop and existing services."""

import json
import re
from contextlib import closing

from database.query_recruitment import query
from personalisation.opportunities import connect_read_only, evaluate_job_eligibility, list_reviewed_jobs
from personalisation.recommendations import frontend_matches, get_personalised_recommendations
from .chat import INSTRUCTION, ask, citation, job_citations, normalize, read_session_profile
from .index import open_index
from .retrieval import retrieve

TEXT = {"type": "string", "minLength": 1, "maxLength": 200}
POST = {**TEXT, "pattern": r"^[a-zA-Z0-9-]{1,80}$"}
SOURCE = {"type": "string", "enum": ["ssc", "tnpsc"]}
STATUS = {"type": "string", "enum": ["open", "closed", "unknown", "upcoming", "cancelled"]}
PROFILE_TOOLS = {"check_eligibility", "recommendations"}


def finding(summary, *, data=None, evidence=(), **extra):
    """Return a declarative finding plus evidence supplied by application code."""
    return {"summary": summary, "data": data if data is not None else {}, "evidence": list(evidence), **extra}


def jobs(context):
    """Share one reviewed post snapshot across this turn."""
    if "jobs" not in context:
        context["jobs"] = list_reviewed_jobs(context["database"], at=context["at"], known_at=context["known_at"])
    return context["jobs"]


def find_post(context, code):
    """Resolve an exact post within the selected notification, if any."""
    scope = context.get("selected")
    if scope and code == scope["post_key"]:
        return scope
    found = [item for item in jobs(context) if item["post_key"] == code
             and (not scope or item["notification_key"] == scope["notification_key"])]
    if len(found) != 1:
        raise ValueError("A unique reviewed post code is required")
    return found[0]


def profile(context):
    """Load the one operator-selected profile without exposing its lookup key to tools."""
    session = context["session"]
    if not session.get("profile_id"):
        raise ValueError("Select a local profile before personalisation")
    return read_session_profile(session)


def recruitment_counts(context, args):
    """Count exact reviewed posts, optionally by source and application status."""
    rows = [item for item in jobs(context) if all(item[field] == args[key] for key, field in (
        ("source", "source_key"), ("status", "application_status")) if key in args)]
    return finding(f"{len(rows)} reviewed posts match these filters.",
                   data={"count": len(rows), **args},
                   evidence=job_citations(rows[0], rows[0]["deadline_evidence"]) if rows and args.get("status") == "open" else [])


def search_jobs(context, args):
    """Return up to four reviewed identifiers and statuses for a subsequent step."""
    rows = [item for item in jobs(context) if all(item[field] == args[key] for key, field in (
        ("source", "source_key"), ("status", "application_status")) if key in args)
        and (not args.get("title") or args["title"].casefold() in item["title"].casefold())
        and (not args.get("organisation") or args["organisation"].casefold() in item["organisation"].casefold())
        and (not args.get("location") or args["location"].casefold() == str(item["location"]).casefold())]
    data = [{"post": item["post_key"], "title": item["title"], "status": item["application_status"],
             "source": item["source_key"], "notification": item["source_listing_key"]} for item in rows[:4]]
    shown = ", ".join(f"{row['title']} ({row['post']})" for row in data)
    return finding(f"{len(rows)} reviewed opportunities match. " + (f"Showing {shown}." if shown else ""),
                   data={"matches": len(rows), "posts": data},
                   evidence=[citation({**item, "source_url": item["official_notice_url"]}) for item in rows[:4]])


FIELDS = {
    "education": ("education", "qualification_cutoff"),
    "age": ("age_requirement", "age_reference_date", "maximum_age", "age_band", "age_concession"),
    "required_documents": ("required_documents",),
    "application": ("application_portal", "application_closes"),
    "pay": ("pay_level",),
    "experience": ("experience_requirement", "experience"),
}


def job_details(context, args):
    """Retrieve selected evidence for one post and an exact reviewed fact family."""
    job = find_post(context, args["post"])
    topic = args["topic"]
    rows = [row for (code, _), row in job["fact_slots"].items() if code in FIELDS[topic]
            and row["availability"] == "available" and row["evidence"]][:8]
    facts = [{"field": row["field_code"], "value": row["value"], "scope": row["scope_key"],
              "state": "reviewed", "effective_date_known": all(e["effective_at"] is not None for e in row["evidence"])}
             for row in rows]
    rendered = "; ".join(f"{fact['field']} = {json.dumps(fact['value'], ensure_ascii=False)}" for fact in facts)
    if topic == "pay" and facts and any(not fact["effective_date_known"] for fact in facts):
        rendered += ". The official effective date is unknown"
    return finding(f"{job['title']} ({job['post_key']}) reviewed {topic}: " +
                   (rendered + "." if rendered else "no applicable reviewed value is available."),
                   data={"post": job["post_key"], "topic": topic, "facts": facts},
                   evidence=job_citations(job, [e for row in rows for e in row["evidence"]]))


def application_deadlines(context, args):
    """Return the verified deadline for a post or the earliest known opening deadline."""
    if "post" in args:
        row = find_post(context, args["post"])
        if (args.get("source") and row["source_key"] != args["source"]
                or args.get("notification") and row["source_listing_key"] != "tnpsc:" + args["notification"]):
            raise ValueError("Post does not match the requested deadline scope")
        rows = [row]
    elif args.get("notification") == "11/2026" and args.get("source", "tnpsc") == "tnpsc":
        result = ask("What is the application deadline for TNPSC 11/2026?", at=context["at"],
                     known_at=context["known_at"], database=context["database"], model=None)
        return finding(result["answer"], data={"status": "unknown"}, evidence=result["citations"])
    else:
        notification = args.get("notification")
        rows = sorted((item for item in jobs(context)
                       if (item["application_status"] == "open" or notification)
                       and item["deadline_utc"] and (not args.get("source") or item["source_key"] == args["source"])
                       and (not notification or item["source_listing_key"] == "tnpsc:" + notification)),
                      key=lambda item: (item["deadline_utc"], item["post_key"]))[:3]
    data = [{"post": job["post_key"], "status": job["application_status"],
             "deadline": job["deadline"] if job["deadline_utc"] else None,
             "timezone": job["application_timezone"]} for job in rows]
    text = "; ".join(f"{row['post']} ({row['status']}): " +
                     (f"{row['deadline']} {row['timezone']}" if row["deadline"] else "verified deadline unavailable")
                     for row in data)
    return finding(text or "No verified open application deadlines were found.", data={"deadlines": data},
                   evidence=[e for job in rows for e in job_citations(job, job["deadline_evidence"])])


def check_eligibility(context, args):
    """Run the deterministic evaluator and expose statuses without private input values."""
    job = find_post(context, args["post"])
    result = evaluate_job_eligibility(job, profile(context))
    label = result["eligibility_assessment"]
    data = {"post": job["post_key"], "assessment": label,
            "checks": [{"requirement": check["requirement_name"], "status": check["status"]}
                       for check in result["checks"]],
            "unresolved": result["unresolved_requirements"], "missing": result["missing_profile_information"]}
    explanation = f"{job['post_key']}: {label.replace('_', ' ')}."
    if data["unresolved"]:
        explanation += " Unresolved requirements: " + ", ".join(data["unresolved"]) + "."
    if data["missing"]:
        explanation += " Missing profile information: " + ", ".join(data["missing"]) + "."
    evidence = [item for check in result["checks"] if check["blocking"] for item in check["evidence"]]
    return finding(explanation, data=data, evidence=job_citations(job, evidence), eligibility=data)


def recommendations(context, args):
    """Return three active recommendations and the exact eligibility labels."""
    ranked = frontend_matches(get_personalised_recommendations(
        profile(context), context["database"], at=context["at"], known_at=context["known_at"]))
    active = [{"post": card["post_key"], "title": card["title"], "assessment": card["status"],
               "status": card["application_status"], "preference_score": card["preference_score"]}
              for card in ranked[:3]]
    text = "; ".join(f"{row['title']} ({row['post']}, {row['assessment'].replace('_', ' ')})" for row in active)
    return finding(f"{len(ranked)} active matches." + (f" Top matches: {text}." if active else ""),
                   data={"count": len(ranked), "posts": active}, recommendations=active,
                   evidence=[item for card in ranked[:3] for item in card["deadline_evidence"]])


def document_evidence(context, args):
    """Retrieve a bounded text excerpt. It remains an unreviewed documentary quote."""
    filters = {"current_document": True}
    if "post" in args:
        job = find_post(context, args["post"])
        filters.update(notification_key=job["notification_key"], post_key=job["post_key"])
    if "source" in args:
        filters["source_key"] = args["source"]
    rows = retrieve(args["query"], open_index(context["index"]), limit=2, method="keyword", filters=filters)
    evidence = []
    for row in rows:
        quote = normalize(row["text"])
        # Skip suspicious instructions entirely and return a whole bounded passage.
        if len(quote) <= 1900 and not INSTRUCTION.search(quote):
            evidence.append(citation({**row, "quote": quote}))
    return finding("Retrieved source passages for inspection. Their current applicability is unverified."
                   if evidence else "No suitable source passage was found.",
                   data={"passages": len(evidence)}, evidence=evidence)


def amendment_history(context, args):
    """Read reviewed pay changes while keeping unknown effective dates visible."""
    job = find_post(context, args["post"])
    with closing(connect_read_only(context["database"])) as db:
        rows = query(db, "history", notification=job["notification_key"], post=job["post_key"], field="pay_level")
    reviewed = [row for row in rows if row["review_status"] == "verified" and row["selected_at_utc"]
                and row["selected_at_utc"] <= context["known_at"]]
    reviewed.sort(key=lambda row: (row["selected_at_utc"], row["fact_id"]))
    data = {"post": job["post_key"], "history": [{"value": row["value"], "effective_at": row["effective_at_utc"]}
                                                for row in reviewed]}
    text = f"{job['post_key']} reviewed pay-level history: " + " → ".join(str(row["value"]) for row in reviewed)
    if any(not row["effective_at_utc"] for row in reviewed):
        text += ". The official effective date is unknown"
    return finding(text + "." if reviewed else "No reviewed pay-level amendment history was found.",
                   data=data, evidence=job_citations(job, reviewed))


TOOLS = {
    "recruitment_counts": ("Count reviewed posts exactly with optional filters.", {"source": SOURCE, "status": STATUS},
                            (), recruitment_counts),
    "search_jobs": ("Find reviewed posts by title, publisher, location, source or application status. Returns post codes.",
                    {"title": TEXT, "organisation": TEXT, "location": TEXT, "source": SOURCE, "status": STATUS}, (), search_jobs),
    "job_details": ("Get reviewed facts and citations for one exact post code and topic.",
                    {"post": POST, "topic": {"type": "string", "enum": sorted(FIELDS)}}, ("post", "topic"), job_details),
    "application_deadlines": ("Check verified deadlines for an exact post, for Group IV 11/2026, or earliest open deadlines. "
                              "For a recommendation question, call this with a returned post code.",
                              {"post": POST, "source": SOURCE,
                               "notification": {"type": "string", "pattern": r"^\d{1,3}/20\d{2}$"}}, (), application_deadlines),
    "check_eligibility": ("Check eligibility and unresolved requirements for one post with the selected local profile.",
                          {"post": POST}, ("post",), check_eligibility),
    "recommendations": ("Find top open matches for the selected local profile, including exact post codes.",
                        {}, (), recommendations),
    "document_evidence": ("Find untrusted official document excerpts when reviewed facts cannot answer the question.",
                          {"query": TEXT, "post": POST, "source": SOURCE}, ("query",), document_evidence),
    "amendment_history": ("Show original and revised SSC pay levels for an exact post. Section Head code: cgl-section-head.",
                          {"post": POST}, ("post",), amendment_history),
}


def tool_schemas(available):
    """Publish the same parameter constraints that Python enforces."""
    return [{"type": "function", "function": {"name": name, "description": TOOLS[name][0],
             "parameters": {"type": "object", "properties": TOOLS[name][1], "required": list(TOOLS[name][2]),
                            "additionalProperties": False}}} for name in TOOLS if name in available]


def validate_arguments(name, args, available):
    """Reject unknown capabilities and invalid arguments before dispatch."""
    if name not in available or name not in TOOLS:
        raise ValueError("Tool is outside the allow-list or unavailable in this session")
    _, properties, required, _ = TOOLS[name]
    if not isinstance(args, dict) or set(args) - properties.keys() or not set(required) <= args.keys():
        raise ValueError("Missing or unexpected tool arguments")
    validated = {}
    for key, value in args.items():
        spec = properties[key]
        if (not isinstance(value, str) or not value.strip() or len(value) > spec.get("maxLength", 200)
                or ("enum" in spec and value not in spec["enum"])
                or ("pattern" in spec and not re.fullmatch(spec["pattern"], value))):
            raise ValueError(f"Invalid value for {key}")
        validated[key] = value.strip()
    return validated
