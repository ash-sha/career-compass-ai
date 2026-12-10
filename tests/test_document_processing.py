"""Exercise Stage 6 page processing with preserved SSC PDFs and tiny local PDF fixtures.

Tests use temporary derived roots, existing OCR text and Poppler. A mocked OCR
call covers missing dependencies and verifies the configured attempt budget.
They never download documents or write to the historical corpus.
"""

import hashlib  # Assign correct collection hashes to local test files.
import json  # Write a Stage 5-shaped manifest and inspect derived page artifacts.
from pathlib import Path  # Create temporary raw and derived directories.
import tempfile  # Isolate every test from real collection outputs.
import unittest  # Run in the repository's standard discovery command.
from unittest.mock import patch  # Simulate unavailable Tesseract and assert cache behavior.

from pipeline.collect import run_collection
from pipeline.document_classification import classify_document
from pipeline.historical_text import historical_pages, read_ssc_history
from pipeline.pdf_pages import clean_text, extract_layout, image_pages, read_legacy_pages
from pipeline.process_documents import process_manifests
from pipeline.ssc_snapshot import DATA_ROOT

CGL = "mfuykg8zkyy39be2e7qhx"
RESULT = "m13utc3dr8gb6apu2oi3v"
OCR = "ukr1lb9mkn7gsgnc5mr9l"
CORR = "4w4ogm0nkxdjceobwcxbk"


def tiny_pdf(path, heading="Examination schedule", scan=False, lines=None):
    """Write a valid two-page PDF, optionally with an image-only second page."""
    first = f"BT /F1 12 Tf 20 170 Td ({heading}) Tj 0 -140 Td (Page 42) Tj ET".encode()
    lines = lines or ["Schedule of Examinations is published for candidates to consult the official timetable."]
    for index, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        first += f"\nBT /F1 12 Tf 20 {130 - index * 20} Td ({escaped}) Tj ET".encode()
    second = b"q 30 0 0 30 20 20 cm BI /W 1 /H 1 /BPC 8 /CS /G ID \xff\nEI Q" if scan else (
        b"BT /F1 12 Tf 20 140 Td (The second physical page retains its own text without borrowing the footer.) Tj "
        b"0 -20 Td (This separate paragraph also remains on the second physical page.) Tj ET"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 650 200] /Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 650 200] /Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for stream in (first, second):
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    # A correct xref and trailer let Poppler reject damaged fixtures independently of the header.
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    pointer = len(output)
    output.extend(f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size {len(offsets) + 1} /Root 1 0 R >>\nstartxref\n{pointer}\n%%EOF\n".encode())
    path.write_bytes(output)


class ProcessingTests(unittest.TestCase):
    """Verify physical pages, evidence, fallback, and incremental output."""

    def setUp(self):
        """Allocate isolated collection and processing output directories."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data_root = self.root / "data"
        self.raw = self.data_root / "raw_pdfs"
        self.raw.mkdir(parents=True)
        self.output = self.root / "derived"

    def manifest(self, paths, bad_hash=False):
        """Write minimal collection observations for new local fixtures."""
        documents = []
        for index, path in enumerate(paths):
            documents.append({
                "source_key": "ssc", "listing_id": str(index), "attachment_id": str(index),
                "local_path": str(path), "media_type": "application/pdf", "status": "downloaded",
                "content_sha256": "0" * 64 if bad_hash else hashlib.sha256(path.read_bytes()).hexdigest(),
            })
        manifest = self.root / "fixture.json"
        manifest.write_text(json.dumps({"source_key": "ssc", "run_id": "test",
                                        "documents": documents, "listings": []}), encoding="utf-8")
        return manifest

    def process(self, manifest, **options):
        """Use the common processor with local paths and an isolated derived directory."""
        run, _ = process_manifests([manifest], output_root=self.output, data_root=self.data_root, **options)
        return run

    def test_cleaning_preserves_columns_and_symbols(self):
        """Remove controls and trailing padding without joining paragraphs or table cells."""
        original = "Pay    ₹500  \r\n\r\nFootnote\x00: ≥ 18\t"
        self.assertEqual(clean_text(original), "Pay    ₹500\n\nFootnote: ≥ 18")
        markers = "=" * 70
        self.assertEqual(read_legacy_pages(f"{markers}\nPAGE 1\n{markers}", 1)[0]["raw_text"], "")

    def test_fresh_pdf_pages_and_printed_label(self):
        """Read a digital PDF with a nonmatching printed page label and no canonical input."""
        pdf = self.raw / "digital.pdf"
        tiny_pdf(pdf)
        manifest = self.manifest([pdf])
        result = self.process(manifest)["documents"][0]
        self.assertEqual((result["status"], result["page_count"]), ("complete", 2))
        self.assertEqual(result["processing_mode"], "fresh_derivative")
        pages = json.loads(Path(result["page_artifact_path"]).read_text())
        self.assertEqual([p["pdf_page"] for p in pages], [1, 2])
        self.assertEqual(pages[0]["printed_page"], "42")
        self.assertIsNone(pages[1]["printed_page"])
        self.assertIn("second physical page", pages[1]["raw_embedded_text"])
        self.assertNotIn("second physical page", pages[0]["text"])
        self.assertEqual(result["classification"]["category"], "examination_schedule")

    def test_historical_canonical_ocr_and_classifications(self):
        """Use original SSC observations and successfully reuse existing page-aware artifacts."""
        _, manifest = run_collection("offline", root=self.root / "collection", listing_ids=[CGL, RESULT, CORR, OCR])
        run, _ = process_manifests([manifest], output_root=self.output)
        self.assertEqual(run["summary"], {"complete": 4, "partial": 0, "failed": 0})
        self.assertEqual([row["page_count"] for row in run["documents"]], [113, 11, 2, 9])
        self.assertEqual([row["processing_mode"] for row in run["documents"]], ["historical_canonical_reused"] * 4)
        self.assertEqual([row["classification"]["category"] for row in run["documents"]],
                         ["original_recruitment_notification", "result", "corrigendum_or_amendment",
                          "original_recruitment_notification"])
        self.assertEqual(run["documents"][-1]["page_methods"], {"ocr": 9})
        self.assertEqual(run["ocr_pages_attempted"], 0)

    def test_missing_historical_canonical_does_not_block_other_inputs(self):
        """Retain validated embedded pages when the historical canonical path is unavailable."""
        _, manifest = run_collection("offline", root=self.root / "collection", listing_ids=[CGL])
        document = json.loads(manifest.read_text())["documents"][0]
        history = read_ssc_history(DATA_ROOT)
        history["canonical_document"][document["attachment_id"]][0]["canonical_text_path"] = (
            "data/canonical_text/ssc/not-present.txt"
        )
        document["canonical_text_path"] = None
        path = (DATA_ROOT.parent / document["local_path"]).resolve()
        candidate = historical_pages(DATA_ROOT, history, document, path, document["content_sha256"], 113)
        self.assertIsNone(candidate["canonical"])
        self.assertEqual(len(candidate["embedded"]), 113)
        self.assertIn("historical_canonical_not_reused", candidate["warnings"])

    def test_image_only_page_without_ocr_and_missing_dependency(self):
        """Mark an image-only page as partial and record a failed bounded OCR attempt."""
        pdf = self.raw / "scanned.pdf"
        tiny_pdf(pdf, scan=True)
        self.assertEqual(image_pages(pdf), {2})
        manifest = self.manifest([pdf])
        first = self.process(manifest)
        page = json.loads(Path(first["documents"][0]["page_artifact_path"]).read_text())[1]
        self.assertEqual(page["embedded_quality"], "image_only")
        self.assertEqual(page["text"], "")
        self.assertEqual(first["status"], "partial")
        with patch("pipeline.process_documents.ocr_page", side_effect=ValueError("Missing local command: tesseract")):
            attempted = self.process(manifest, ocr_budget=1)
        self.assertEqual(attempted["ocr_pages_attempted"], 1)
        self.assertEqual(attempted["status"], "partial")
        self.assertIn("Missing local command: tesseract", attempted["documents"][0]["errors"][0]["message"])

    def test_invalid_pdf_and_hash_mismatch_preserve_success(self):
        """Reject a tampered hash and a truncated PDF without erasing a good result."""
        good, broken = self.raw / "good.pdf", self.raw / "broken.pdf"
        tiny_pdf(good)
        broken.write_bytes(b"%PDF-1.4\ntruncated")
        result = self.process(self.manifest([good, broken]))
        self.assertEqual(result["summary"], {"complete": 1, "partial": 0, "failed": 1})
        self.assertIn("pdfinfo failed", result["documents"][1]["errors"][0]["message"])
        mismatch = self.process(self.manifest([good], bad_hash=True))
        self.assertEqual(mismatch["status"], "failed")
        self.assertIn("SHA-256 does not match", mismatch["documents"][0]["errors"][0]["message"])

    def test_cache_and_changed_document(self):
        """Reuse a complete content artifact, then create a new version when bytes change."""
        pdf = self.raw / "repeat.pdf"
        tiny_pdf(pdf)
        manifest = self.manifest([pdf])
        first = self.process(manifest)["documents"][0]
        with patch("pipeline.process_documents.extract_layout", side_effect=AssertionError("cache extracted again")):
            repeated = self.process(manifest)["documents"][0]
        self.assertEqual(repeated["processing_mode"], "artifact_reused")
        self.assertEqual(first["canonical_text_path"], repeated["canonical_text_path"])
        tiny_pdf(pdf, heading="New examination schedule")
        changed = self.process(self.manifest([pdf]))["documents"][0]
        self.assertNotEqual(changed["content_sha256"], first["content_sha256"])
        self.assertNotEqual(changed["canonical_text_path"], first["canonical_text_path"])
        self.assertTrue(Path(first["canonical_text_path"]).exists())
        self.assertEqual(len(extract_layout(pdf, 2)[0]), 2)

    def test_conflict_and_unknown_do_not_follow_title(self):
        """Document evidence takes precedence over inconsistent or insufficient metadata."""
        page = {"pdf_page": 1, "printed_page": None,
                "text": "CORRIGENDUM\nSubject: - Declaration of Result of Combined Graduate Level Examination"}
        result = classify_document([page], "Recruitment to Selection Posts")
        self.assertEqual(result["category"], "corrigendum_or_amendment")
        self.assertEqual(result["route"], "supplementary_review")
        self.assertIn("listing_document_conflict", result["warnings"])
        unknown = classify_document([dict(page, text="Office memorandum")], "Recruitment notification")
        self.assertEqual(unknown["category"], "unknown")
        self.assertEqual(unknown["route"], "manual_review")
