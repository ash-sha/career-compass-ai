"""Test Stage 5 collection with fake HTTP responses and the preserved SSC snapshot.

Mock transport tests never access the network. Real offline tests use the
existing catalogues and PDFs. Every test writes into a temporary directory.
"""

import hashlib  # Compare stored bytes and manifest fingerprints.
import io  # Give fake responses a stream and context manager.
import json  # Build API responses with the observed SSC envelope shape.
import tempfile  # Isolate blobs and manifests per test.
import unittest  # Run the tests with standard Python.
from email.message import Message  # Mirror urllib response header behavior.
from pathlib import Path
from unittest.mock import patch  # Replace transport and clocks at test boundaries.
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from pipeline.collect import run_collection
from pipeline.collection_http import CollectionError, live_opener, read_with_retry
from pipeline.document_download import download_document
from pipeline.source_registry import load_sources
from pipeline.ssc_live import discover_ssc

PDF = b"%PDF-1.4\n1 0 obj\n<< >>\nendobj\n%%EOF\n"
CHANGED_PDF = b"%PDF-1.4\n1 0 obj\n<< /Version /New >>\nendobj\n%%EOF\n"
URL = "https://ssc.gov.in/api/attachment/uploads/sample.pdf"
JSA = "rqw42pmbo5wsg27s9ouvm"
RESULT = "5ufxf0ts6671mcxh451qs"


class Response(io.BytesIO):
    """Small buffered response with urllib-style status and headers."""

    def __init__(self, body=b"", *, code=200, media_type="application/pdf", headers=None):
        """Supply body, status and headers to an injected transport."""
        super().__init__(body)
        self.code = code
        self.headers = Message()
        self.headers["Content-Type"] = media_type
        for name, value in (headers or {}).items():
            self.headers[name] = value


def http_error(code, retry_after=None):
    """Return an HTTPError that behaves like urllib's exception and response."""
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError(URL, code, "mock status", headers, io.BytesIO())


def scripted_opener(*responses):
    """Serve responses in order and record requests and timeouts."""
    remaining = iter(responses)
    requests = []

    def open_mock(request, timeout):
        """Record a request and return or raise the next scripted result."""
        requests.append((request, timeout))
        answer = next(remaining)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return open_mock, requests


def notice(identifier, *paths):
    """Make a representative notice record with optional attachment paths."""
    return {
        "id": identifier, "headline": "Example result on the public notice board",
        "createdAt": "2026-12-04T11:59:34.503Z", "redirectUrl": "",
        "attachments": [
            {"id": f"attachment-{index}", "fileName": "../source-name.pdf",
             "type": "application/pdf", "path": path}
            for index, path in enumerate(paths, start=1)
        ],
    }


def api_page(listings, next_page=0):
    """Use the actual response envelope fields and JSON content type."""
    body = json.dumps({"statusCode": "200", "data": listings, "paginate": {"nextPage": next_page}}).encode()
    return Response(body, media_type="application/json")


class CollectionTests(unittest.TestCase):
    """Cover bounded transport, discovery, atomic writes and manifest outcomes."""

    def setUp(self):
        """Create a temporary output directory for each scenario."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_retry_timeout_and_temporary_failure_then_success(self):
        """Timeout and 503 calls retry up to the explicit budget."""
        opener, requests = scripted_opener(TimeoutError("read timed out"), http_error(503, "2"), Response(PDF))
        delays = []
        content = read_with_retry(URL, lambda response: response.read(), opener=opener,
                                  retries=2, timeout=3, sleep=delays.append)
        self.assertEqual(content, PDF)
        self.assertEqual(delays, [1, 2])
        self.assertEqual([timeout for _, timeout in requests], [3, 3, 3])

    def test_permanent_rate_limit_and_retry_exhaustion(self):
        """404 and 429 stop immediately. Two 500 failures exhaust the default retry budget."""
        for responses, count, code in [
            ((http_error(404),), 1, "http_error"),
            ((http_error(429),), 1, "access_restricted"),
            ((http_error(503, "120"),), 1, "retry_later"),
            ((http_error(500), http_error(500)), 2, "http_error"),
        ]:
            with self.subTest(code=code, count=count):
                opener, requests = scripted_opener(*responses)
                with self.assertRaises(CollectionError) as error:
                    read_with_retry(URL, lambda response: response.read(), opener=opener, sleep=lambda _: None)
                self.assertEqual(error.exception.code, code)
                self.assertEqual(len(requests), count)

    def test_robots_filter_and_global_request_budget(self):
        """An external host and a robots-disallowed path never reach the underlying opener."""
        rules = Response(b"User-agent: *\nDisallow: /blocked\n", media_type="text/plain")
        open_mock, requests = scripted_opener(rules, Response(PDF))
        with patch("pipeline.collection_http.build_opener") as factory, patch("pipeline.collection_http.time.sleep"):
            factory.return_value.open.side_effect = open_mock
            opener = live_opener("ssc.gov.in", request_limit=2)
            for url, code in (("https://example.org/a.pdf", "outside_source"),
                              ("https://ssc.gov.in/blocked/a.pdf", "robots_denied")):
                with self.assertRaises(CollectionError) as error:
                    read_with_retry(url, lambda response: response.read(), opener=opener)
                self.assertEqual(error.exception.code, code)
            self.assertEqual(read_with_retry(URL, lambda response: response.read(), opener=opener), PDF)
            with self.assertRaisesRegex(CollectionError, "request limit"):
                read_with_retry(URL, lambda response: response.read(), opener=opener)
        self.assertEqual(len(requests), 2)

    def test_discovery_pagination_and_optional_fields(self):
        """Use the next-page pointer, keep source IDs, and leave API creation as metadata."""
        opener, requests = scripted_opener(api_page([notice("first", "uploads\\sample.pdf")], 2),
                                          api_page([notice("second")]))
        result = discover_ssc(load_sources(), opener=opener, max_listings=2, max_pages=2)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual([row["listing_id"] for row in result["listings"]], ["first", "second"])
        self.assertIsNone(result["listings"][0]["publication_date"])
        self.assertEqual(result["listings"][0]["documents"][0]["document_url"], URL)
        self.assertEqual(result["listings"][1]["documents"], [])
        self.assertEqual([parse_qs(urlsplit(r.full_url).query)["page"][0] for r, _ in requests], ["1", "2"])

    def test_discovery_keeps_good_rows_after_invalid_response(self):
        """Malformed attachments or a later bad API page do not erase earlier listings."""
        opener, _ = scripted_opener(api_page([notice("ok", "uploads/../bad.pdf", "uploads/sample.pdf")], 2),
                                    Response(b"<html>error</html>", media_type="text/html"))
        result = discover_ssc(load_sources(), opener=opener, max_listings=2, max_pages=2)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["listings"][0]["documents"]), 1)
        self.assertEqual([error["code"] for error in result["errors"]], ["invalid_attachment", "invalid_response"])

    def test_download_deduplication_and_safe_final_path(self):
        """Identical bytes from separate URLs share the same finished SHA-256 path."""
        opener, _ = scripted_opener(Response(PDF), Response(PDF))
        first = download_document(URL, self.root, opener=opener, max_bytes=1024)
        other = URL.replace("sample.pdf", "different-name.pdf")
        second = download_document(other, self.root, opener=opener, max_bytes=1024)
        path = Path(first["local_path"])
        self.assertEqual(path.name, hashlib.sha256(PDF).hexdigest() + ".pdf")
        self.assertEqual(path.read_bytes(), PDF)
        self.assertEqual(first["local_path"], second["local_path"])
        self.assertTrue(second["duplicate_content"])
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_bad_pdf_size_and_truncated_download_leave_no_files(self):
        """A false MIME header, excessive byte count or incomplete PDF never publishes a file."""
        for response, expected in [
            (Response(b"<html>error</html>"), "invalid_pdf"),
            (Response(PDF[:-6]), "invalid_pdf"),
            (Response(PDF, media_type="text/html"), "unsupported_format"),
            (Response(PDF, headers={"Content-Length": "10000"}), "size_limit"),
            (Response(PDF + b"x" * 2000), "size_limit"),
        ]:
            with self.subTest(expected=expected):
                opener, _ = scripted_opener(response)
                with self.assertRaises(CollectionError) as error:
                    download_document(URL, self.root, opener=opener, max_bytes=1024)
                self.assertEqual(error.exception.code, expected)
                self.assertEqual(list(self.root.iterdir()), [])

    def test_interrupted_download_retries_without_leaving_partial_files(self):
        """An incomplete transfer is retried once and cleaned up after the second failure."""
        opener, requests = scripted_opener(
            Response(PDF, headers={"Content-Length": str(len(PDF) + 5)}),
            Response(PDF, headers={"Content-Length": str(len(PDF) + 5)}),
        )
        with self.assertRaisesRegex(CollectionError, "Incomplete PDF transfer"):
            download_document(URL, self.root, opener=opener, max_bytes=1024)
        self.assertEqual(len(requests), 2)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_destination_is_not_overwritten(self):
        """Reject a symlink or mismatched existing hash filename."""
        destination = self.root / (hashlib.sha256(PDF).hexdigest() + ".pdf")
        original = self.root / "original.pdf"
        original.write_bytes(b"preserve")
        destination.symlink_to(original)
        opener, _ = scripted_opener(Response(PDF))
        with self.assertRaisesRegex(CollectionError, "Existing hash path"):
            download_document(URL, self.root, opener=opener, max_bytes=1024)
        self.assertEqual(original.read_bytes(), b"preserve")
        self.assertTrue(destination.is_symlink())

    def test_live_mode_bounds_unique_downloads_and_preserves_shared_urls(self):
        """A capped run keeps both observations of one URL and skips the other URL."""
        opener, requests = scripted_opener(api_page([
            notice("a", "uploads/sample.pdf"), notice("b", "uploads/sample.pdf", "uploads/extra.pdf")
        ], 2), Response(PDF))
        run, path = run_collection("live", root=self.root, opener=opener,
                                   max_listings=2, max_pages=1, max_documents=1)
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(len(requests), 2)
        self.assertEqual(run["summary"]["attachments_discovered"], 3)
        self.assertEqual(run["summary"]["documents_requested"], 1)
        self.assertEqual([row["status"] for row in run["documents"]], ["downloaded", "shared_url", "skipped"])
        self.assertEqual(json.loads(path.read_text())["run_id"], run["run_id"])

    def test_live_mode_retains_success_when_one_document_fails(self):
        """A 404 creates a partial manifest and the next attachment can still succeed."""
        opener, requests = scripted_opener(api_page([notice("a", "uploads/missing.pdf", "uploads/sample.pdf")]),
                                          http_error(404), Response(PDF))
        run, _ = run_collection("live", root=self.root, opener=opener, max_documents=2)
        self.assertEqual(run["status"], "partial")
        self.assertEqual(run["summary"]["failed_downloads"], 1)
        self.assertEqual(run["summary"]["downloaded_documents"], 1)
        self.assertEqual(len(requests), 3)

    def test_live_conditional_cache_and_change_keep_history(self):
        """A 304 reuses saved bytes, and later changed bytes retain both versions."""
        listing = notice("a", "uploads/sample.pdf")
        opener, _ = scripted_opener(api_page([listing]), Response(PDF, headers={"ETag": '"v1"'}))
        first, first_path = run_collection("live", root=self.root, opener=opener)
        opener, requests = scripted_opener(api_page([listing]), http_error(304))
        cached, _ = run_collection("live", root=self.root, opener=opener)
        self.assertEqual(requests[1][0].get_header("If-none-match"), '"v1"')
        self.assertEqual(cached["documents"][0]["status"], "not_modified")
        self.assertEqual(cached["summary"]["known_listings"], 1)
        self.assertEqual(cached["summary"]["known_attachments"], 1)
        opener, _ = scripted_opener(api_page([listing]), Response(CHANGED_PDF, headers={"ETag": '"v2"'}))
        changed, _ = run_collection("live", root=self.root, opener=opener)
        self.assertEqual(changed["summary"]["changed_documents"], 1)
        self.assertTrue(changed["documents"][0]["changed_content"])
        self.assertEqual(Path(first["documents"][0]["local_path"]).read_bytes(), PDF)
        self.assertEqual(Path(changed["documents"][0]["local_path"]).read_bytes(), CHANGED_PDF)
        self.assertTrue(first_path.is_file())

    def test_offline_replays_verified_original_references(self):
        """Check real offline bytes, overlapping content and repeated observations without a transport."""
        with patch("pipeline.collect.live_opener", side_effect=AssertionError("offline used network")):
            first, _ = run_collection("offline", root=self.root, listing_ids=[JSA, RESULT])
            again, _ = run_collection("offline", root=self.root, listing_ids=[JSA, RESULT])
        self.assertEqual(first["status"], "succeeded")
        self.assertEqual(first["summary"]["already_known_documents"], 3)
        self.assertEqual(first["summary"]["duplicate_contents"], 1)
        self.assertEqual(again["summary"]["known_attachments"], 3)
        self.assertEqual(again["summary"]["known_url_observations"], 3)
        self.assertFalse((self.root / "raw_blobs").exists())
        self.assertEqual(len(list((self.root / "runs").glob("*.json"))), 2)

    def test_invalid_offline_id_writes_failure_manifest(self):
        """A missing catalogue listing still produces a useful failed run."""
        run, path = run_collection("offline", root=self.root, listing_ids=["missing"])
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["errors"][0]["code"], "offline_catalogue_error")
        self.assertTrue(path.is_file())
