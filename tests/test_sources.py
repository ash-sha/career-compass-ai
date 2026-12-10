"""Check Stage 4 source configuration and observations without accessing the network.

Tests use the checked-in registry, temporary invalid configs, and preserved SSC
CSV rows. They run via unittest discovery and leave the original corpus intact.
"""

import copy  # Vary known good input in individual validation cases.
import csv  # Discover real listing IDs for the offline coverage check.
import json  # Write temporary registry entries for parser tests.
import tempfile  # Keep temporary registry files outside the project.
import unittest  # Use Python's standard automated test runner.
from pathlib import Path  # Build the temporary configuration path.

from pipeline.adapter_contract import validate_adapter_result
from pipeline.source_registry import enabled_sources, load_sources, validate_source, validate_url
from pipeline.ssc_snapshot import DATA_ROOT, collect_snapshot

JSA = "rqw42pmbo5wsg27s9ouvm"  # Two existing attachment IDs share one document.
RESULT = "5ufxf0ts6671mcxh451qs"  # A notice-board result, rather than an application invitation.


class RegistryTests(unittest.TestCase):
    """Exercise static source configuration and syntax checks."""

    def setUp(self):
        """Load fresh configuration so tests can safely mutate a candidate."""
        self.sources = load_sources()

    def test_ssc_registered_for_manual_offline_use(self):
        """SSC keeps its existing offline catalogue mode."""
        self.assertEqual([source["source_key"] for source in enabled_sources(self.sources)], ["ssc", "tnpsc"])
        ssc = self.sources["ssc"]
        self.assertEqual(ssc["source_type"], "offline_snapshot")
        self.assertEqual(ssc["adapter_key"], "ssc_snapshot")
        self.assertIsNone(ssc["collection_interval_hours"])

    def test_tnpsc_registered_for_manual_collection(self):
        """TNPSC can run manually and has no unattended interval."""
        candidate = self.sources["tnpsc"]
        self.assertTrue(candidate["enabled"])
        self.assertEqual(candidate["region"], "Tamil Nadu")
        self.assertEqual(candidate["source_type"], "html_listing")
        self.assertIsNone(candidate["collection_interval_hours"])
        self.assertEqual(candidate["verification_status"], "official_urls_verified")

    def test_duplicate_source_keys_rejected(self):
        """The loader rejects a duplicate key even when both records validate."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sources.json"
            path.write_text(json.dumps([self.sources["ssc"], self.sources["ssc"]]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate source_key: ssc"):
                load_sources(path)

    def test_required_field_and_runtime_fields(self):
        """Missing static fields and misplaced operational state get distinct errors."""
        source = self.sources["ssc"]
        del source["publisher_name"]
        with self.assertRaisesRegex(ValueError, "missing fields.*publisher_name"):
            validate_source(source)
        source = self.sources["tnpsc"]
        source["last_success"] = "2026-12-09"
        with self.assertRaisesRegex(ValueError, "unknown fields.*last_success"):
            validate_source(source)

    def test_invalid_source_values(self):
        """Bad enum values, date, zone, schedule and Boolean are rejected."""
        for key, value in (
            ("source_type", "ftp"), ("timezone", "Indian/Not-a-Zone"),
            ("collection_interval_hours", 13), ("collection_interval_hours", 24.0),
            ("enabled", "false"), ("verified_on", "2026-02-30"),
            ("source_key", "SSC"), ("country_code", "india"), ("government_type", []),
        ):
            with self.subTest(key=key, value=value):
                source = dict(self.sources["ssc"], **{key: value})
                with self.assertRaisesRegex(ValueError, key):
                    validate_source(source)

    def test_url_validation_checks_syntax_only(self):
        """Reject malformed locations while allowing encoded paths."""
        for url in (
            "/notice-board", "ftp://example.org/notices", "http://user@example.org",
            "https://example.org:bad/", "https://example.org/raw space",
            "https://example.org/%Q0", "https://./", "https://bad|host/",
            "https://example.org/\nanything",
        ):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "listing_url"):
                validate_url(url, "listing_url")
        validate_url("https://example.org/notice%20one.pdf", "listing_url")

    def test_optional_config_fields_can_be_absent(self):
        """An unverified source can omit department, region, notes, and verification date."""
        source = self.sources["ssc"]
        for key in ("department_name", "region", "notes", "verified_on"):
            del source[key]
        source["verification_status"] = "unverified"
        validate_source(source)


class AdapterTests(unittest.TestCase):
    """Check the generic result contract and the real SSC catalogue mapping."""

    def setUp(self):
        """Prepare one generic valid result with missing optional metadata."""
        self.sources = load_sources()
        self.result = {
            "source_key": "tnpsc", "status": "succeeded", "errors": [],
            "listings": [{
                "title": "Illustrative contract test",
                "collected_at": "2026-12-09T12:00:00+05:30",
                "documents": [{"document_url": "https://example.org/sample.pdf"}],
            }],
        }

    def test_missing_optional_values_are_not_fabricated(self):
        """A contract result can omit optional IDs, publication and application metadata."""
        before = copy.deepcopy(self.result)
        validate_adapter_result(self.result, self.sources)
        self.assertEqual(before, self.result)
        self.assertNotIn("listing_id", self.result["listings"][0])

    def test_source_reference_and_status(self):
        """Require a known source and consistent collection outcomes."""
        for result, field in (
            (dict(self.result, source_key="unknown"), "unknown source_key"),
            (dict(self.result, status="partial"), "must report a collection error"),
            (dict(self.result, status="succeeded", errors=[{"message": "timeout"}]), "cannot include"),
            (dict(self.result, status="failed", errors=[{"message": "timeout"}]), "use partial"),
        ):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                validate_adapter_result(result, self.sources)
        partial = dict(self.result, status="partial", errors=[{"code": "timeout", "message": "Fetch timed out"}])
        validate_adapter_result(partial, self.sources)
        failed = dict(partial, status="failed", listings=[])
        validate_adapter_result(failed, self.sources)

    def test_listing_and_document_validation(self):
        """Reject missing time offsets, invalid publication, and unusable attachment references."""
        for field, value in (
            ("collected_at", "2026-12-09T12:00:00"), ("publication_date", "2026-02-30"),
            ("application_urls", ["not-an-absolute-url"]), ("documents", [{}]),
            ("documents", [{"attachment_id": "attachment", "content_sha256": "invalid"}]),
        ):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                result = copy.deepcopy(self.result)
                result["listings"][0][field] = value
                validate_adapter_result(result, self.sources)

    def test_duplicate_observation_ids(self):
        """Reject collisions within each scope while allowing unrelated documents to share content."""
        listing = self.result["listings"][0]
        listing["listing_id"] = "repeated"
        self.result["listings"].append(dict(listing))
        with self.assertRaisesRegex(ValueError, "listing_id is repeated"):
            validate_adapter_result(self.result, self.sources)
        self.result["listings"].pop()
        listing["documents"] = [{"attachment_id": "same"}, {"attachment_id": "same"}]
        with self.assertRaisesRegex(ValueError, "attachment_id is repeated"):
            validate_adapter_result(self.result, self.sources)

    def test_ssc_mapping_keeps_identifiers_and_content_lineage(self):
        """Map the real JSA and result rows while preserving source observations."""
        result = collect_snapshot(self.sources, [JSA, RESULT])
        self.assertEqual(result["status"], "succeeded")
        jsa, result_notice = result["listings"]
        self.assertEqual([jsa["listing_id"], result_notice["listing_id"]], [JSA, RESULT])
        first, second = jsa["documents"]
        self.assertEqual(first["attachment_id"], "awiwmnd7c49rw0n6km20l")
        self.assertEqual(second["attachment_id"], "nhe6zuknm8j7zcrhucprm")
        for field in ("local_path", "canonical_text_path", "content_sha256"):
            self.assertIsNotNone(first[field])
            self.assertEqual(first[field], second[field])
        self.assertEqual(first["media_type"], "application/pdf")
        raw = result_notice["metadata"]["notice_row"]
        self.assertEqual(raw["document_type_rule_based"], "result")
        self.assertIn("source_api", raw)
        self.assertIsNone(result_notice["listing_url"])
        self.assertIsNone(result_notice["publication_date"])
        self.assertEqual(result_notice["application_urls"], [])

    def test_all_existing_rows_map_without_count_changes(self):
        """Read the whole existing catalogue locally and preserve the identity counts."""
        with (DATA_ROOT / "ssc_notice_catalogue.csv").open(encoding="utf-8-sig", newline="") as file:
            keys = [row["notice_id"] for row in csv.DictReader(file)]
        result = collect_snapshot(self.sources, keys)
        documents = [document for listing in result["listings"] for document in listing["documents"]]
        self.assertEqual(len(result["listings"]), 716)
        self.assertEqual(len(documents), 717)
        self.assertEqual(len({document["local_path"] for document in documents}), 716)
        self.assertEqual(len({document["canonical_text_path"] for document in documents}), 716)
        self.assertEqual(len({document["content_sha256"] for document in documents}), 710)

    def test_legacy_pdf_url_preserves_raw_observation(self):
        """Use a valid contract URL without rewriting the literal catalogue value."""
        listing = collect_snapshot(self.sources, ["mfuykg8zkyy39be2e7qhx"])["listings"][0]
        document = listing["documents"][0]
        raw_url = document["metadata"]["attachment_row"]["pdf_url"]
        self.assertIn(" ", raw_url)
        self.assertEqual(document["document_url"], raw_url.replace(" ", "%20"))

    def test_disabled_and_unknown_snapshot_requests(self):
        """Never dispatch a disabled snapshot or silently substitute another listing ID."""
        with self.assertRaisesRegex(ValueError, "listing IDs not found"):
            collect_snapshot(self.sources, ["nonexistent-notice"])
        with self.assertRaisesRegex(ValueError, "distinct SSC listing IDs"):
            collect_snapshot(self.sources, [JSA, JSA])
        self.sources["ssc"]["enabled"] = False
        with self.assertRaisesRegex(ValueError, "disabled"):
            collect_snapshot(self.sources, [JSA])
