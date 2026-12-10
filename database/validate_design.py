"""Exercise the Stage 3 proposal in memory and report actual fixture results.

Inputs are the Stage 2 JSON fixture and the preserved local catalogue report.
The demonstration inserts only sample rows and synthetic boundary cases.
It prints results and neither produces nor opens a recruitment database file.
"""

import json  # Parse fixture payloads and bind them as JSON in SQL.
import sqlite3  # Use SQLite's built-in in-memory mode and diagnostics.
import subprocess  # Run the existing read-only exploration script for lineage.
import sys  # Use the same Python interpreter for the exploration subprocess.
from collections import Counter  # Compare fixture status counts after the load.
from datetime import datetime, timezone  # Standardize ISO timestamps to one UTC format.
from pathlib import Path  # Resolve inputs relative to this file.

HERE = Path(__file__).resolve().parent  # SQL drafts and this walkthrough live together.
EXPLORATION = HERE.parent / "exploration"  # Reuse earlier evidence rather than re-extract PDFs.
BASE_REVIEW = "2026-12-09T09:00:00.000000Z"  # Synthetic review times for ordering only.
AMENDMENT_REVIEW = "2026-12-09T10:00:00.000000Z"
AFTER_REVIEW = "2026-12-09T11:00:00.000000Z"
ORIGINAL_NOTICES = ("cgl", "mts", "steno", "ocr")


def utc_text(value):
    """Normalize a supplied observation timestamp without changing its instant."""
    timestamp = datetime.fromisoformat(value)
    return timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def load_sample_documents(db, fixture, report):
    """Create stable notice/post references and load only the selected source observations."""
    source_id = db.execute(
        "INSERT INTO recruitment_sources (source_key, publisher_name) VALUES (?, ?)",
        ("ssc", "Staff Selection Commission"),
    ).lastrowid
    first_observation, last_observation = report["inventory"]["retrieval_time_range_utc"]
    run_id = db.execute(
        """INSERT INTO collection_runs (source_id, run_key, started_at_utc, finished_at_utc, outcome)
           VALUES (?, ?, ?, ?, ?)""",
        (source_id, "stage-2-snapshot", utc_text(first_observation), utc_text(last_observation), "succeeded"),
    ).lastrowid
    notices = {}  # Map each baseline fixture key to a stable notification ID.
    for key in ORIGINAL_NOTICES:
        notices[key] = db.execute(
            "INSERT INTO recruitment_notifications (notification_key) VALUES (?)", (key,)
        ).lastrowid
    posts = {}  # An internal post ID travels with its parent notice for scope checks.
    for post in fixture["posts"]:
        posts[post["key"]] = db.execute(
            "INSERT INTO advertised_posts (notification_id, post_key) VALUES (?, ?)",
            (notices[post["notice"]], post["key"]),
        ).lastrowid

    # A result or vacancy attachment has a documented target; the B15 fact link remains unverified.
    targets = {"prev": "cgl", "corr": "cgl", "vacancy": "cgl", "result": "steno", "collision": "cgl"}
    documents = {}
    for key, doc in fixture["documents"].items():
        meta = report["sample_lineage"][key]  # Many source fields come directly from Stage 2.
        listing_id = db.execute(
            "INSERT INTO source_listings (source_id, source_listing_key) VALUES (?, ?)",
            (source_id, meta["notice_id"]),
        ).lastrowid
        observation_id = db.execute(
            """INSERT INTO listing_observations
               (source_id, listing_id, run_id, observed_at_utc, observed_url, observed_title, raw_metadata_json)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (source_id, listing_id, run_id, utc_text(meta["retrieved_at"]), meta["listing_url"],
             meta["listing_title"], json.dumps({"listing_created_at": meta["listing_created_at"]})),
        ).lastrowid
        pdf = HERE.parent / meta["pdf_path"]
        content_id = db.execute(
            """INSERT INTO document_contents (sha256, storage_path, byte_size, media_type, page_count)
               VALUES (?, ?, ?, ?, ?)""",
            (meta["sha256"], meta["pdf_path"], pdf.stat().st_size, "application/pdf", meta["physical_pages"]),
        ).lastrowid
        attachment_id = db.execute(
            """INSERT INTO source_attachments
               (observation_id, source_attachment_key, content_id, observed_url, observed_filename,
                observed_local_path)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (observation_id, doc["attachment_id"], content_id, meta["observed_pdf_url"],
             meta["original_filename"], meta["pdf_path"]),
        ).lastrowid
        # Amend only the baseline named in the original pages. Record explicit supersession separately.
        target_document = documents.get("cgl") if key in {"prev", "corr"} else None
        superseded = documents.get("prev") if key == "corr" else None
        link_note = {
            "prev": "PDF pp. 1–2: §1 cites 09.06.2025; §2 instead says 05.06.2025.",
            "corr": "PDF pp. 1–2: cites 09.06.2025; §2 supersedes 25.06.2025.",
        }.get(key)
        issue_date = {"prev": "2025-06-25", "corr": "2025-06-26"}.get(key)
        documents[key] = db.execute(
            """INSERT INTO recruitment_documents
               (notification_id, attachment_id, document_role, link_status, issued_on,
                amends_document_id, supersedes_document_id, link_note)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (notices[targets.get(key, key)], attachment_id, doc["observed_type"], "verified",
             issue_date, target_document, superseded, link_note),
        ).lastrowid
    return notices, posts, documents


def add_assertion(db, notice_id, post_id, document_id, key, fact, slot, recorded):
    """Insert one fixture assertion and its page evidence, leaving selection explicit."""
    # Stage 2 calls this association extracted_unverified. Keep that exact label in the note.
    status = "unverified" if fact["status"] == "extracted_unverified" else fact["status"]
    note = fact.get("note", "")
    if status != fact["status"]:
        note = f'{fact["status"]}: {note}'
    value = None if fact["value"] is None else json.dumps(fact["value"], ensure_ascii=False)
    fact_id = db.execute(
        """INSERT INTO recruitment_facts
           (notification_id, post_id, recruitment_document_id, assertion_key, field_code, scope_key,
            normalized_json, extraction_method, review_status, recorded_at_utc, review_note)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (notice_id, post_id, document_id, key, fact["field"], slot, value, "manual", status, recorded, note),
    ).lastrowid
    evidence = fact["evidence"]  # Keep physical and printed page identifiers separate.
    db.execute(
        """INSERT INTO fact_evidence
           (notification_id, fact_id, recruitment_document_id, evidence_key, pdf_page, printed_page,
            excerpt)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (notice_id, fact_id, document_id, "fixture", evidence["pdf_page"], evidence["printed_page"],
         evidence["excerpt"]),
    )
    return fact_id


def select_fact(db, fact_id, key, review_time, effective_time=None):
    """Record a sample review selection without inferring the issuer's effective date."""
    db.execute(
        """INSERT INTO fact_selections
           (fact_id, selection_key, selected_at_utc, effective_at_utc, decision_note)
           VALUES (?, ?, ?, ?, ?)""",
        (fact_id, key, review_time, effective_time, "Stage 3 in-memory walkthrough"),
    )


def load_assertions(db, fixture, notices, posts, documents):
    """Walk every notice, post and amendment assertion from the Stage 2 reference data."""
    candidates = []  # Each candidate carries the notice scope, optional post, and assertion.
    for notice, facts in fixture["shared_facts"].items():
        candidates.extend((notice, None, fact) for fact in facts)
    for post in fixture["posts"]:
        candidates.extend((post["notice"], posts[post["key"]], fact) for fact in post["facts"])
    for relation in fixture["amendment_relationships"]:
        candidates.append(("cgl", None, relation.get("evidence", relation.get("related_fact"))))

    unverified_id = None
    for ordinal, (notice, post_id, fact) in enumerate(candidates, start=1):
        document_key = fact["evidence"]["document"]
        review_time = AMENDMENT_REVIEW if document_key == "corr" else BASE_REVIEW
        # A department exception is a separate requirement, not a replacement for the general band.
        slot = "department_exception_pending" if fact["field"] == "age_band" and fact["status"] == "ambiguous" else "main"
        key = f"stage2-assertion-{ordinal}"  # Stable for this frozen fixture and walkthrough.
        fact_id = add_assertion(db, notices[notice], post_id, documents[document_key], key, fact, slot, review_time)
        if fact["status"] == "extracted_unverified":
            unverified_id = fact_id
        else:
            select_fact(db, fact_id, key, review_time)
    return unverified_id


def resolve(db, known_at, strict=0, effective_at=AFTER_REVIEW):
    """Run the same proposed resolution query for current and historical read examples."""
    sql = (HERE / "facts_as_of.sql").read_text()
    parameters = {
        "notification_id": None,
        "known_at_utc": known_at,
        "effective_at_utc": effective_at,
        "require_known_effective": strict,
    }
    return db.execute(sql, parameters).fetchall()


def find_slot(rows, post_id, field, slot="main"):
    """Look up a single resolved slot so tests can compare it to the source fixture."""
    return next(
        row for row in rows
        if row["subject_post_id"] == post_id and row["field_code"] == field and row["scope_key"] == slot
    )


def rejects(db, sql, parameters):
    """Verify that an attempted invalid or duplicate write fails a database constraint."""
    try:
        db.execute(sql, parameters)
    except sqlite3.IntegrityError:
        return
    raise AssertionError("Expected a failed integrity check")


def check_application_status(db, notices, posts, docs):
    """Exercise open, closed and cancellation boundaries with explicitly synthetic facts."""
    # Embed the read model SQL without interpolating any input values.
    status_sql = (
        "WITH effective AS (" + (HERE / "facts_as_of.sql").read_text()
        + ")\n" + (HERE / "application_status.sql").read_text()
    )
    original_statuses = db.execute(status_sql, {
        "notification_id": None, "known_at_utc": AFTER_REVIEW,
        "effective_at_utc": AFTER_REVIEW, "require_known_effective": 1,
    }).fetchall()
    assert len(original_statuses) == 8
    assert all(row["application_status"] != "open" for row in original_statuses)
    notice = notices["cgl"]
    # These application times have validated UTC instants for the test only.
    # The historical fixture timestamps remain stored verbatim with timezone uncertainty.
    fields = {
        "recruitment_state": "active",
        "application_opens_utc": "2025-06-09T00:00:00.000000Z",
        "application_closes_utc": "2025-07-04T17:30:00.000000Z",
    }
    publication = "2025-06-08T00:00:00.000000Z"
    starts = "2025-06-09T00:00:00.000000Z"
    for name, value in fields.items():
        assertion = {
            "field": name, "value": value, "status": "verified", "evidence": {
                "pdf_page": 1, "printed_page": "1", "excerpt": "Synthetic status boundary test"
            },
        }
        fact_id = add_assertion(db, notice, None, docs["cgl"], f"test-{name}", assertion, "main", BASE_REVIEW)
        select_fact(db, fact_id, f"test-{name}", BASE_REVIEW, publication)

    for instant, expected in [
        ("2025-06-01T00:00:00.000000Z", "unknown"),
        (publication, "upcoming"),
        (starts, "open"),
        ("2025-07-04T17:30:00.000000Z", "closed"),
        (AFTER_REVIEW, "closed"),
    ]:
        rows = db.execute(status_sql, {
            "notification_id": notice, "known_at_utc": AFTER_REVIEW,
            "effective_at_utc": instant, "require_known_effective": 1,
        }).fetchall()
        assert {row["application_status"] for row in rows} == {expected}

    # Cancellation blocks a post-level active state, but only after the event takes effect.
    cancel = {"field": "recruitment_state", "value": "cancelled", "status": "verified",
              "evidence": {"pdf_page": 1, "printed_page": None, "excerpt": "Synthetic cancellation"}}
    fact_id = add_assertion(db, notice, None, docs["cgl"], "test-cancel", cancel, "main", AMENDMENT_REVIEW)
    select_fact(db, fact_id, "test-cancel", AMENDMENT_REVIEW, "2025-06-12T00:00:00.000000Z")
    post_active = {"field": "recruitment_state", "value": "active", "status": "verified",
                   "evidence": {"pdf_page": 1, "printed_page": None, "excerpt": "Synthetic scoped active state"}}
    fact_id = add_assertion(db, notice, posts["cgl-section-head"], docs["cgl"], "test-active",
                            post_active, "main", AMENDMENT_REVIEW)
    select_fact(db, fact_id, "test-active", AMENDMENT_REVIEW, starts)
    for instant, expected in [(starts, "open"), ("2025-06-12T00:00:00.000000Z", "cancelled")]:
        rows = db.execute(status_sql, {
            "notification_id": notice, "known_at_utc": AFTER_REVIEW,
            "effective_at_utc": instant, "require_known_effective": 1,
        }).fetchall()
        assert {row["application_status"] for row in rows} == {expected}

    # Explicitly unresolved post overrides prevent a fallback to a notice-level value.
    unknown_deadline = {
        "field": "application_closes_utc", "value": None, "status": "ambiguous",
        "evidence": {"pdf_page": 1, "printed_page": None, "excerpt": "Synthetic conflicting deadline"},
    }
    fact_id = add_assertion(db, notice, posts["cgl-section-head"], docs["cgl"], "test-unknown",
                            unknown_deadline, "main", AMENDMENT_REVIEW)
    select_fact(db, fact_id, "test-unknown", AMENDMENT_REVIEW, starts)
    row = find_slot(resolve(db, AFTER_REVIEW, strict=1, effective_at=starts),
                    posts["cgl-section-head"], "application_closes_utc")
    assert row["availability"] == "ambiguous" and row["inherited"] == 0 and row["value_json"] is None


def main():
    """Validate fixture preservation, fact resolution, and representative constraints."""
    fixture = json.loads((EXPLORATION / "ssc_reference_fixtures.json").read_text())
    report = json.loads(subprocess.check_output(
        [sys.executable, str(EXPLORATION / "explore_ssc_data.py")], text=True
    ))
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row  # Access query columns by their names.
        db.executescript((HERE / "proposed_schema.sql").read_text())
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        notices, posts, documents = load_sample_documents(db, fixture, report)
        unverified_id = load_assertions(db, fixture, notices, posts, documents)
        assert db.execute("SELECT count(*) FROM fact_evidence").fetchone()[0] == 53
        counts = Counter(row["review_status"] for row in db.execute("SELECT review_status FROM recruitment_facts"))
        assert counts == {"verified": 49, "missing": 2, "ambiguous": 1, "unverified": 1}
        assert len(posts) == 8 and len(documents) == 9

        before = resolve(db, BASE_REVIEW)
        after = resolve(db, AFTER_REVIEW)
        section_head = posts["cgl-section-head"]
        assert json.loads(find_slot(before, section_head, "pay_level")["value_json"]) == 7
        assert json.loads(find_slot(after, section_head, "pay_level")["value_json"]) == 6
        assert find_slot(resolve(db, AFTER_REVIEW, strict=1), section_head, "pay_level")["availability"] == "unknown"
        assert find_slot(after, section_head, "application_closes")["inherited"] == 1
        investigator = posts["cgl-statistical-investigator-ii"]
        assert isinstance(json.loads(find_slot(before, investigator, "education")["value_json"]), str)
        assert "Computer Engineering" in json.loads(
            find_slot(after, investigator, "education")["value_json"]
        )["one_of"]
        inspector = posts["cgl-income-tax-inspector"]
        assert json.loads(find_slot(before, inspector, "post_group")["value_json"]) == "C"
        assert json.loads(find_slot(after, inspector, "post_group")["value_json"]) == "B"
        assert find_slot(after, posts["mts"], "vacancies")["availability"] == "missing"
        assert find_slot(after, posts["mts"], "age_band", "department_exception_pending")["availability"] == "ambiguous"
        assert not any(row["fact_id"] == unverified_id for row in after)

        # The constraint checks exercise cross-notice scope, duplicate keys and evidence integrity.
        rejects(db, "INSERT INTO advertised_posts (notification_id, post_key) VALUES (?, ?)",
                (notices["mts"], "mts"))
        rejects(db, "INSERT INTO advertised_posts (notification_id, post_key) VALUES (?, ?)",
                (99999, "missing-parent"))
        rejects(db, "INSERT INTO fact_selections (fact_id, selection_key, selected_at_utc, decision_note)"
                    " VALUES (?, ?, ?, ?)", (unverified_id, "bad", AFTER_REVIEW, "Unverified B15"))
        fact_row = db.execute("SELECT * FROM recruitment_facts WHERE fact_id = ?", (unverified_id,)).fetchone()
        rejects(db, """INSERT INTO fact_evidence
                       (notification_id, fact_id, recruitment_document_id, evidence_key, pdf_page, excerpt)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                (fact_row["notification_id"], unverified_id, fact_row["recruitment_document_id"],
                 "too-far", 9999, "Out of bounds"))
        rejects(db, """INSERT INTO fact_evidence
                       (notification_id, fact_id, recruitment_document_id, evidence_key, pdf_page, excerpt)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                (fact_row["notification_id"], unverified_id, documents["steno"], "wrong-notice", 1,
                 "Wrong recruitment scope"))

        # Use the real JSA observations to test many attachment IDs pointing to one blob.
        jsa_path, jsa_rows = next(iter(report["shared_local_paths"].items()))
        assert len(jsa_rows) == 2
        source_id = db.execute("SELECT source_id FROM recruitment_sources").fetchone()[0]
        run_id = db.execute("SELECT run_id FROM collection_runs").fetchone()[0]
        listing = jsa_rows[0]
        listing_id = db.execute(
            "INSERT INTO source_listings (source_id, source_listing_key) VALUES (?, ?)",
            (source_id, listing["notice_id"]),
        ).lastrowid
        observation_id = db.execute(
            """INSERT INTO listing_observations
               (source_id, listing_id, run_id, observed_at_utc, observed_title) VALUES (?, ?, ?, ?, ?)""",
            (source_id, listing_id, run_id, utc_text(listing["retrieved_at_utc"]), listing["headline"]),
        ).lastrowid
        content_id = db.execute(
            "INSERT INTO document_contents (sha256, storage_path, byte_size) VALUES (?, ?, ?)",
            (listing["pdf_sha256"], jsa_path, int(listing["actual_file_size_bytes"])),
        ).lastrowid
        for attachment in jsa_rows:
            db.execute("""INSERT INTO source_attachments
                          (observation_id, source_attachment_key, content_id, observed_url)
                          VALUES (?, ?, ?, ?)""",
                       (observation_id, attachment["attachment_id"], content_id, attachment["pdf_url"]))
        assert db.execute("SELECT count(*) FROM source_attachments WHERE content_id = ?",
                          (content_id,)).fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM document_contents WHERE sha256 = ?",
                          (listing["pdf_sha256"],)).fetchone()[0] == 1

        # Retain the two contradictory listing headlines for the CGL result corrigendum.
        collision_hash = report["sample_lineage"]["collision"]["sha256"]
        collision_content_id = db.execute("SELECT content_id FROM document_contents WHERE sha256 = ?",
                                          (collision_hash,)).fetchone()[0]
        for file_observations in report["byte_duplicate_groups"][collision_hash]:
            candidate = file_observations[0]
            if candidate["notice_id"] == report["sample_lineage"]["collision"]["notice_id"]:
                continue
            listing_id = db.execute(
                "INSERT INTO source_listings (source_id, source_listing_key) VALUES (?, ?)",
                (source_id, candidate["notice_id"]),
            ).lastrowid
            observation_id = db.execute(
                """INSERT INTO listing_observations
                   (source_id, listing_id, run_id, observed_at_utc, observed_title)
                   VALUES (?, ?, ?, ?, ?)""",
                (source_id, listing_id, run_id, utc_text(candidate["retrieved_at_utc"]), candidate["headline"]),
            ).lastrowid
            # These observations share bytes. They receive no recruitment-document association.
            db.execute("""INSERT INTO source_attachments
                          (observation_id, source_attachment_key, content_id, observed_url)
                          VALUES (?, ?, ?, ?)""",
                       (observation_id, candidate["attachment_id"], collision_content_id, candidate["pdf_url"]))
        assert db.execute("SELECT count(*) FROM source_attachments WHERE content_id = ?",
                          (collision_content_id,)).fetchone()[0] == 3
        assert db.execute("""SELECT count(*) FROM recruitment_documents AS d
                             JOIN source_attachments AS a USING (attachment_id)
                             WHERE a.content_id = ?""", (collision_content_id,)).fetchone()[0] == 1
        check_application_status(db, notices, posts, documents)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        print(f"Loaded {len(posts)} posts and {len(documents)} documents with 53 evidence rows: {dict(counts)}.")
        print("Passed historical CGL pay 7 → 6, inherited deadline, unknown effective date, and B15 exclusion.")
        print("Passed duplicate content reuse, rejected writes, open/closed/cancelled boundaries, and SQLite integrity.")


if __name__ == "__main__":
    main()  # Only run the in-memory walkthrough when invoked directly.
