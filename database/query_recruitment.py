"""Read the Stage 9 recruitment database through simple parameterized queries.

Inputs are a database path, one report, and optional scope/time filters.
Outputs are JSON rows. The existing Stage 3 SQL handles inheritance and
historical resolution. This module does not write recruitment data.
"""

import argparse  # Expose a few direct reports suitable for learning and inspection.
import json
from contextlib import closing
from pathlib import Path

from .recruitment_store import connect, utc_timestamp
from pipeline.collection_http import utc_now
from pipeline.source_registry import load_sources

HERE = Path(__file__).resolve().parent
DEFAULT_DATABASE = HERE.parent / "data" / "recruitment.sqlite3"


def query(db, report, *, source=None, government_type=None, notification=None, post=None, field=None, known_at=None, effective_at=None, strict=False):
    """Return the requested source, post, reviewed-value, evidence or historical report."""
    sources = load_sources()
    source_keys = sorted({key for key, row in sources.items()
                          if (source is None or source == key)
                          and (government_type is None or government_type == row["government_type"])})
    parameters = {
        "sources": json.dumps(source_keys) if source or government_type else None,
        "notice": notification, "post": post, "field": field, "notification_id": None,
        "known_at_utc": utc_timestamp(known_at) if known_at else utc_now(),
        "effective_at_utc": utc_timestamp(effective_at) if effective_at else utc_now(),
        "require_known_effective": int(strict),
    }
    if report == "eligibility":
        return eligibility_rows(db, source=source, government_type=government_type, notification=notification,
                                post=post, known_at=known_at, effective_at=effective_at, strict=strict)
    effective = (HERE / "facts_as_of.sql").read_text(encoding="utf-8")
    # Resolve a recruitment's source through its document lineage without multiplying fact rows.
    source_filter = """(:sources IS NULL OR EXISTS (
        SELECT 1 FROM recruitment_documents AS source_document
        JOIN source_attachments a ON a.attachment_id = source_document.attachment_id
        JOIN listing_observations o ON o.observation_id = a.observation_id
        JOIN source_listings l ON l.listing_id = o.listing_id
        JOIN recruitment_sources src ON src.source_id = l.source_id
        WHERE source_document.notification_id = n.notification_id
          AND source_key IN (SELECT value FROM json_each(:sources))
    ))"""
    if report == "organisations":
        sql = """SELECT source_key, publisher_name, listing_url FROM recruitment_sources
                 WHERE (:sources IS NULL OR source_key IN (SELECT value FROM json_each(:sources)))
                 ORDER BY source_key"""
    elif report == "notifications":
        # A verified original document supplies the official PDF and observed title.
        sql = f"""SELECT DISTINCT n.notification_key, o.observed_title, a.observed_url AS official_notification_url,
                        s.source_key, l.source_listing_key
                 FROM recruitment_notifications n JOIN recruitment_documents d USING(notification_id)
                 JOIN source_attachments a USING(attachment_id) JOIN listing_observations o USING(observation_id)
                  JOIN source_listings l ON l.listing_id = o.listing_id JOIN recruitment_sources s ON s.source_id = l.source_id
                 WHERE d.document_role = 'recruitment_notification' AND d.link_status = 'verified'
                   AND (:notice IS NULL OR n.notification_key = :notice)
                 AND {source_filter} ORDER BY n.notification_key"""
    elif report in {"posts", "facts", "status"}:
        if report == "status":
            parameters["require_known_effective"] = 1  # An unknown effective date cannot justify an open status.
            core = (HERE / "application_status.sql").read_text(encoding="utf-8")
            sql = f"""WITH effective AS ({effective}), status AS ({core})
                     SELECT n.notification_key, p.post_key, s.application_status FROM status s
                     JOIN recruitment_notifications n USING(notification_id)
                     JOIN advertised_posts p USING(post_id)
                     WHERE (:notice IS NULL OR n.notification_key = :notice)
                       AND (:post IS NULL OR p.post_key = :post)
                       AND {source_filter} ORDER BY n.notification_key, p.post_key"""
        else:
            if report == "posts":
                parameters["field"] = "title"
            sql = f"""WITH effective AS ({effective})
                     SELECT n.notification_key, p.post_key, e.field_code, e.scope_key,
                            e.availability, e.value_json, e.inherited, e.fact_id
                     FROM effective e JOIN recruitment_notifications n USING(notification_id)
                     LEFT JOIN advertised_posts p ON p.post_id = e.subject_post_id
                     WHERE (:notice IS NULL OR n.notification_key = :notice)
                       AND (:post IS NULL OR p.post_key = :post)
                       AND (:field IS NULL OR e.field_code = :field)
                       AND {source_filter}
                     ORDER BY n.notification_key, p.post_key NULLS FIRST, e.field_code, e.scope_key"""
    elif report in {"history", "review"}:
        # The original and amended facts retain separate selections, citations and source byte hashes.
        sql = f"""SELECT n.notification_key, p.post_key, f.field_code, f.scope_key, f.review_status,
                        f.extraction_method, f.raw_value, f.normalized_json, f.review_note, f.fact_id,
                        s.selected_at_utc, s.effective_at_utc,
                        a.observed_url, c.sha256, a.observed_local_path, e.pdf_page, e.printed_page, e.excerpt
                 FROM recruitment_facts f JOIN recruitment_notifications n USING(notification_id)
                 LEFT JOIN advertised_posts p ON p.post_id = f.post_id
                 LEFT JOIN fact_selections s ON s.fact_id = f.fact_id
                 JOIN fact_evidence e ON e.fact_id = f.fact_id
                 JOIN recruitment_documents d ON d.recruitment_document_id = e.recruitment_document_id
                 JOIN source_attachments a USING(attachment_id) JOIN document_contents c ON c.content_id = a.content_id
                 WHERE (:notice IS NULL OR n.notification_key = :notice)
                   AND (:post IS NULL OR p.post_key = :post)
                   AND (:field IS NULL OR f.field_code = :field)
                   AND {source_filter}
                   AND (:review_only = 0 OR f.review_status IN ('unverified','ambiguous','missing','contradicted','rejected'))
                 ORDER BY f.recorded_at_utc, f.fact_id"""
        parameters["review_only"] = int(report == "review")
    else:
        raise ValueError("Unknown recruitment query")
    rows = []
    for row in db.execute(sql, parameters):
        mapped = dict(row)
        if mapped.get("source_key") in sources:
            config = sources[mapped["source_key"]]
            mapped.update(government_type=config["government_type"], region=config["region"])
        for column in ("value_json", "normalized_json"):
            if column in mapped:
                payload = mapped.pop(column)
                mapped["value"] = json.loads(payload) if payload is not None else None
        rows.append(mapped)
    return rows


def eligibility_rows(db, **filters):
    """Describe reviewed input coverage for each post without assessing applicants."""
    records = query(db, "facts", **filters)
    grouped = {}
    for row in records:
        if row["post_key"] is not None:
            grouped.setdefault((row["notification_key"], row["post_key"]), []).append(row)
    results = []
    for (notice, post), rows in grouped.items():
        by_field = {}
        for row in rows:
            by_field.setdefault(row["field_code"], {})[row["scope_key"]] = row
        if by_field.get("title", {}).get("main", {}).get("availability") != "available":
            continue

        def observed(field, scope="main"):
            """Keep the status of an explicit reviewed field or report its absence."""
            return by_field.get(field, {}).get(scope, {}).get("availability", "unextracted_or_unreviewed")

        def value(field, scope="main"):
            """Return content only from an available reviewed selection."""
            entry = by_field.get(field, {}).get(scope, {})
            return entry["value"] if entry.get("availability") == "available" else None

        age_bounds = all(observed(code, scope) == "available" for code, scope in (
            ("age_reference_date", "main"), ("age_requirement", "main"), ("maximum_age", "tnpsc_others"),
            ("maximum_age", "tnpsc_listed_communities"),
        ))
        age_slots = by_field.get("age_band", {}).values()
        own_age_band = any(row["availability"] == "available" and isinstance(row["value"], dict)
                           and {"minimum", "maximum", "as_of"} <= row["value"].keys() for row in age_slots)
        education = observed("education")
        experience = value("experience_requirement") or observed("experience")
        reservation = ("partially_reviewed" if "reservation_category" in by_field or "age_concession" in by_field
                       else "unextracted_or_unreviewed")
        other = ("partially_reviewed" if {"eligibility_condition", "language_requirement", "physical_test"}
                 & by_field.keys() else "unextracted_or_unreviewed")
        results.append({"notification_key": notice, "post_key": post,
                        "age": "base_bounds_reviewed" if age_bounds or own_age_band else observed("maximum_age"),
                        "education": education, "experience": experience, "reservation": reservation,
                        "other_conditions": other,
                        "base_inputs_reviewed": age_bounds and education == "available" and experience in {
                            "preference_only", "no_mandatory_experience_in_qualification_row",
                        },
                        "reviewed_dimensions": {field: {scope: row["availability"] for scope, row in slots.items()}
                                                for field, slots in by_field.items()
                                                if field in {"age_reference_date", "age_band", "maximum_age",
                                                             "education", "experience", "experience_requirement",
                                                             "reservation_category", "age_concession",
                                                             "eligibility_condition", "language_requirement"}}})
    return results


def main():
    """Print one recruitment report as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", choices=["organisations", "notifications", "posts", "facts", "status", "history", "review", "eligibility"])
    parser.add_argument("--db", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--source")
    parser.add_argument("--government-type", choices=["central", "state"])
    parser.add_argument("--notice")
    parser.add_argument("--post")
    parser.add_argument("--field")
    parser.add_argument("--known-at")
    parser.add_argument("--effective-at")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    with closing(connect(args.db)) as db:
        rows = query(db, args.report, source=args.source, government_type=args.government_type, notification=args.notice, post=args.post, field=args.field,
                     known_at=args.known_at, effective_at=args.effective_at, strict=args.strict)
    print(json.dumps(rows, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
