"""Exercise offline selection, classification lineage and abstention boundaries."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from pipeline.extract_recruitment import deterministic_claims, parse_model_claims
from pipeline.recruitment_batch import choose_documents
from pipeline.recruitment_inventory import classify_snapshot, explicit_document_date
from pipeline.source_registry import load_sources
from pipeline.validate_recruitment import validate_assertion


class BatchSelectionTests(unittest.TestCase):
    def test_date_category_limit_deduplication_and_resume(self):
        """Apply independent date/class filters and skip completed content on replay."""
        def row(key, content, category="original", issued="2026-12-04"):
            return {"listing_id": key, "attachment_id": key, "content_sha256": content,
                    "category": category, "document_date": issued}

        rows = [row("a", "sha-a"), row("a-copy", "sha-a"), row("undated", "sha-b", issued=None),
                row("result", "sha-c", "result"), row("d", "sha-d")]
        options = {"category": "original", "since": date(2026, 12, 1), "until": date(2026, 12, 9), "limit": 1}
        first = choose_documents(rows, completed=set(), **options)
        self.assertEqual(first, [("a", "a", "sha-a")])
        self.assertEqual(choose_documents(rows, completed=set(first), **options), [("d", "d", "sha-d")])

    def test_snapshot_inventory_preserves_observations(self):
        """Reuse classified bytes while retaining multiple historical observations."""
        result = classify_snapshot(load_sources())
        self.assertGreater(len(result["observations"]), len(result["classifications"]))
        self.assertGreater(result["contents_by_category"]["result"], 0)
        self.assertGreater(result["contents_by_category"]["original_recruitment_notification"], 0)
        self.assertEqual(result["review_status"], "preliminary")
        self.assertEqual(explicit_document_date("Date of Notification   04.12.2026"),
                         ("2026-12-04", "notification_date"))
        self.assertEqual(explicit_document_date("Registration started 08.12.2026"), (None, None))


class BatchExtractionTests(unittest.TestCase):
    def test_state_age_and_code_scope(self):
        """Read explicit dates and codes while leaving wrapped titles and age tables alone."""
        document = {"source_key": "tnpsc", "classification": {"category": "original_recruitment_notification",
                                                             "route": "new_recruitment_review"}}
        page = {"pdf_page": 1, "text": "Posts and Vacancies:\n"
                "1.  Assistant Engineer (Civil)     3270  39\n"
                "2.  Assistant Engineer             3275  10\n"
                "    (Mechanical)\n"
                "Age Limit: (as on 01.07.2026)\n"
                "The candidates should have completed the age of 21 years for all the posts.\n"}
        claims = deterministic_claims(document, [page])
        self.assertEqual({claim["post_code"] for claim in claims if "post_code" in claim}, {"3270"})
        age = next(claim for claim in claims if claim["field"] == "age_reference_date")
        self.assertEqual(validate_assertion(age, [page])["normalized_value"], "2026-07-01")
        self.assertEqual(next(claim["value"] for claim in claims if claim["field"] == "minimum_age"), 21)

    def test_model_rejects_reconstructed_table_quote(self):
        """Reject a plausible qualification whose quote removes intervening source columns."""
        pages = [{"pdf_page": 1, "text": "Assistant Engineer     3270  A degree or equivalent."}]
        candidate = {"field": "education", "post": "Assistant Engineer", "value": "A degree or equivalent.",
                     "ambiguous": False, "pdf_page": 1, "excerpt": "Assistant Engineer A degree or equivalent."}
        accepted, rejected = parse_model_claims(json.dumps({"claims": [candidate]}), pages, pages, "test")
        self.assertEqual(accepted, [])
        self.assertEqual(rejected[0]["reason"], "excerpt_not_in_supplied_page")
