"""Test Stages 7–9 with the existing SSC snapshot, temporary SQLite and mocked model JSON.

The local Ollama smoke test is a separate actual run. This suite uses no network
and verifies evidence, validation, transaction rollback and immutable replay.
"""

import csv  # Find the original snapshot listing IDs from the reviewed attachment keys.
import json  # Read the independent reference and simulate structured model output.
import sqlite3  # Assert rejected references and create an unrelated database.
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from database.query_recruitment import query
from database.recruitment_store import connect
from pipeline.collect import run_collection
from pipeline.evaluate_extraction import evaluate
from pipeline.extract_recruitment import deterministic_claims, extract_manifests, parse_model_claims
from pipeline.ingest_recruitment import ingest
from pipeline.process_documents import process_manifests
from pipeline.ssc_snapshot import DATA_ROOT
from pipeline.validate_recruitment import local_date, validate_assertion, validate_drafts

FIXTURE = DATA_ROOT.parent / "exploration" / "ssc_reference_fixtures.json"
PAGE = {"pdf_page": 1, "printed_page": None, "text": "Applications are invited for Clerk.",
        "warnings": ["layout_or_table_review_original_pdf"]}


class ExtractionAndValidationTests(unittest.TestCase):
    """Check deterministic fields and model envelope/evidence behavior."""

    def test_deterministic_date_and_amendment_scope(self):
        """Read explicit dates and ignore supplementary results even when they quote soliciting language."""
        page = {**PAGE, "text": "F. No. HQ-A1/2/2025-Z: Notice\nDates for submission of online applications "
                              "09-06-2025 to 04-07-2025\nLast date and time for receipt of online applications "
                              "04-07-2025 (23:00 hours)"}
        doc = {"classification": {"category": "original_recruitment_notification", "route": "new_recruitment_review"}}
        results = {row["field"]: row for row in deterministic_claims(doc, [page])}
        claim = validate_assertion(results["application_closes"], [page])
        self.assertEqual(claim["normalized_value"], "2025-07-04T23:00")
        self.assertEqual(local_date("04-07-2025"), "2025-07-04")
        self.assertTrue(claim["citation_match"])
        doc["classification"]["category"] = "result"
        doc["classification"]["route"] = "supplementary_review"
        self.assertEqual(deterministic_claims(doc, [page]), [])

    def test_mock_model_parses_realistic_claim_and_rejects_hallucinated_quote(self):
        """Parse mocked model JSON, admit no verified status, and drop ungrounded or out-of-context text."""
        candidate = {"field": "title", "post": "Clerk", "value": "Clerk", "ambiguous": False,
                     "pdf_page": 1, "excerpt": PAGE["text"]}
        claims, rejected = parse_model_claims(
            json.dumps({"claims": [candidate, dict(candidate, excerpt="Invented quote"), dict(candidate, pdf_page=2)]}),
            [PAGE], [PAGE], "mock-model"
        )
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["status"], "unverified")
        self.assertEqual(len(rejected), 2)
        with self.assertRaises(ValueError):
            parse_model_claims('{"claims": {}}', [PAGE], [PAGE], "mock-model")

    def test_missing_dates_and_invalid_evidence(self):
        """Leave unknown values null and reject impossible dates and invalid physical pages."""
        claim = {"field": "application_closes", "method": "mock", "status": "missing",
                 "pdf_page": 1, "post": None, "value": None, "excerpt": PAGE["text"]}
        self.assertIsNone(validate_assertion(claim, [PAGE])["normalized_value"])
        self.assertEqual(validate_assertion(dict(claim, status="ambiguous"), [PAGE])["status"], "ambiguous")
        for wrong in (dict(claim, pdf_page=2), dict(claim, status="verified"), dict(claim, status="unverified", value="31-02-2025")):
            with self.assertRaises(ValueError):
                validate_assertion(wrong, [PAGE])


class PersistentRecruitmentTests(unittest.TestCase):
    """Reuse original sample inputs and isolate every SQLite file."""

    @classmethod
    def setUpClass(cls):
        """Materialize a small deterministic bundle directly from the preserved SSC bytes."""
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        root = Path(temporary.name)
        fixture = json.loads(FIXTURE.read_text())
        identifiers = {item["attachment_id"] for item in fixture["documents"].values()}
        with (DATA_ROOT / "ssc_pdf_catalogue.csv").open(encoding="utf-8-sig", newline="") as file:
            listing_ids = [row["notice_id"] for row in csv.DictReader(file) if row["attachment_id"] in identifiers]
        _, collection = run_collection("offline", root=root / "collection", listing_ids=listing_ids)
        _, processing = process_manifests([collection], output_root=root / "processing")
        cls.manifests = [processing]
        cls.bundle, _ = extract_manifests(cls.manifests, output_root=root / "extraction")
        cls.fixture = fixture

    def setUp(self):
        """Create a new database filesystem path per test."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "recruitment.sqlite3"

    def test_init_replay_and_sqlite_history(self):
        """Persist all eight reviewed posts, load twice, and query both CGL pay versions."""
        initial = ingest(self.path, self.manifests, self.bundle, FIXTURE)
        replay = ingest(self.path, self.manifests, self.bundle, FIXTURE)
        self.assertEqual(replay["row_counts"], initial["row_counts"])
        self.assertEqual(initial["row_counts"]["advertised_posts"], 8)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(len(query(db, "notifications")), 4)
            self.assertEqual(len(query(db, "posts")), 8)
            history = query(db, "history", post="cgl-section-head", field="pay_level")
            self.assertEqual([row["value"] for row in history], [7, 6])
            self.assertTrue(all(row["excerpt"] and row["sha256"] for row in history))
            self.assertEqual([row["effective_at_utc"] for row in history], [None, None])
            now = query(db, "facts", post="cgl-section-head", field="pay_level")
            before = query(db, "facts", post="cgl-section-head", field="pay_level", known_at=history[0]["selected_at_utc"])
            strict = query(db, "facts", post="cgl-section-head", field="pay_level", strict=True)
            self.assertEqual((now[0]["value"], before[0]["value"], strict[0]["value"]), (6, 7, None))
            self.assertEqual(strict[0]["availability"], "unknown")
            inherited = query(db, "facts", post="cgl-section-head", field="application_closes")
            self.assertEqual((inherited[0]["value"], inherited[0]["inherited"]), ("2025-07-04T23:00", 1))
            self.assertEqual(query(db, "facts", post="cgl-income-tax-inspector", field="post_code"), [])
            self.assertEqual(query(db, "review", post="cgl-income-tax-inspector", field="post_code")[0]["value"], "B15")
            self.assertTrue(all(row["application_status"] != "open" for row in query(db, "status")))
            self.assertTrue(db.execute("""SELECT 1 FROM recruitment_documents
                                         WHERE amends_document_id IS NOT NULL AND supersedes_document_id IS NOT NULL""").fetchone())
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO advertised_posts (notification_id,post_key) VALUES (?,?)", (99999, "bad"))

    def test_ingestion_rollback_preserves_empty_schema(self):
        """Fail partway through insertion and check the production tables stayed empty."""
        with patch("pipeline.ingest_recruitment.add_fact", side_effect=ValueError("forced write failure")):
            with self.assertRaisesRegex(ValueError, "forced write failure"):
                ingest(self.path, self.manifests, self.bundle, FIXTURE)
        with closing(connect(self.path)) as db:
            for table in ("recruitment_sources", "source_attachments", "advertised_posts", "recruitment_facts"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_refuse_existing_database_and_retargeted_draft(self):
        """Reject an unrelated database and reject a draft whose document key was changed."""
        with closing(sqlite3.connect(self.path)) as unrelated:
            unrelated.execute("CREATE TABLE legacy (id INTEGER PRIMARY KEY)")
        with self.assertRaisesRegex(ValueError, "existing non-recruitment database"):
            connect(self.path, initialize=True)
        bundle = json.loads(self.bundle.read_text())
        documents = {(r["document"]["attachment_id"], r["document"]["content_sha256"]): dict(r["document"])
                     for r in bundle["documents"]}
        bundle["documents"][0]["document"]["listing_id"] = "fabricated"
        with self.assertRaisesRegex(ValueError, "trusted processing observation"):
            validate_drafts(bundle, documents)

    def test_bad_post_association_and_reference_coverage(self):
        """Reject a post unsupported by its excerpt and compare all reference assertions."""
        bundle = json.loads(self.bundle.read_text())
        row = next(row for row in bundle["documents"] if row["claims"])
        sample = row["claims"][0]
        row["claims"].append(dict(sample, post="Imaginary post"))
        _, rejected = validate_drafts(bundle)
        self.assertTrue(any("Post is not explicitly supported" in row["reason"] for row in rejected))
        comparison = evaluate(json.loads(self.bundle.read_text()), self.fixture)
        self.assertEqual(len(comparison["assertion_results"]), 53)
        self.assertGreater(comparison["outcomes"]["correct"], 0)
        self.assertGreater(comparison["outcomes"]["not_attempted"], 0)
