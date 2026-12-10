"""Saved-fixture coverage for source approval, evidence, private matching and network policy."""

import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from career_watchlist import adapter, fetch, service, store
from local_app.api import create_app
from tests.watchlist_demo import CARDS, FAILED, TABLE, UNSUPPORTED, fixture_fetch

CONFIG = {"rows": ".job-card", "title": "h2", "detail": "a[href]", "fields": {
    "identifier": ".identity", "location": ".location", "country": ".country", "work_mode": ".mode",
    "employment_type": ".contract", "description": ".description", "required_skills": ".skills",
    "required_qualifications": ".required", "preferred_qualifications": ".preferred", "experience": ".experience",
    "sponsorship": ".sponsorship", "deadline": ".deadline", "application": ".apply", "empty": ".empty"
}}


class WatchlistWorkflow(unittest.TestCase):
    """Run the local HTTP workflow with an injectable saved-page transport."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        directory = Path(self.temp.name)
        self.path = directory / "watchlist.sqlite3"
        self.overrides = {}
        self.calls = []

        def load(url):
            self.calls.append(url)
            if url in self.overrides:
                page = self.overrides[url]
                if page is None:
                    raise fetch.CollectionFailure("Fixture source unreachable.")
                return fetch.Page(url, 200, "text/html", page)
            return fixture_fetch(url)

        self.client = TestClient(create_app(profiles=directory / "profile.sqlite3", watchlist_path=self.path,
                                           watchlist_fetch=load, watchlist_fixture=True, model_enabled=False),
                                 base_url="http://localhost")

    def request(self, method, path="", body=None, status=200):
        options = {"json": body if body is not None else {}} if method != "GET" else {}
        response = self.client.request(method, "/api/watchlist" + path, **options)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def employer(self, url=CARDS, **changes):
        return {"name": "Example Research Lab", "kind": "research", "country": "GB",
                "homepage": "https://example.org", "career_url": url, **changes}

    def register(self, url=CARDS, **changes):
        data = self.request("POST", "/employers", self.employer(url, **changes))
        return data["source_id"]

    def configured(self):
        source = self.register()
        path = f"/sources/{source}"
        self.request("POST", path + "/inspect", {"confirmed": True})
        self.request("PUT", path + "/config", CONFIG)
        return path

    def enabled(self):
        path = self.configured()
        self.request("POST", path + "/run/preview")
        self.request("POST", path + "/state/approve")
        self.request("POST", path + "/state/enable")
        return path

    def list_with_employer(self, name):
        key = self.request("PUT", "/lists/0", {"name": name, "preferences": {
            "titles": ["Data Scientist"], "skills": ["Python"], "locations": ["London"]}})["id"]
        employer = self.request("GET")["organisations"][0]["id"]
        self.request("PUT", f"/lists/{key}/employers/{employer}", {"subscribed": True})
        return key, employer

    def test_registration_reuses_organisation_and_rejects_duplicates(self):
        self.register()
        self.register(TABLE)
        self.request("POST", "/employers", self.employer(), status=422)
        self.request("POST", "/employers", self.employer(FAILED, kind="company"), status=422)
        workspace = self.request("GET")
        self.assertEqual(len(workspace["organisations"]), 1)
        self.assertEqual(len(workspace["sources"]), 2)
        self.assertEqual(self.calls, [])

    def test_import_both_formats_and_atomic_rollback(self):
        body = {"format": "json", "text": json.dumps([self.employer(), self.employer()])}
        self.request("POST", "/import", body, 422)
        self.assertEqual(self.request("GET")["sources"], [])
        body["text"] = json.dumps([self.employer()])
        self.assertEqual(len(self.request("POST", "/import", body)["registered"]), 1)
        csv = "name,kind,country,homepage,career_url,interval_hours\nExample Research Lab,research,GB,https://example.org,"
        self.request("POST", "/import", {"format": "csv", "text": csv + TABLE + ",48\n"})
        self.assertEqual(len(self.request("GET")["sources"]), 2)

    def test_inspection_and_validation(self):
        path = f"/sources/{self.register()}"
        self.request("POST", path + "/inspect", status=422)
        self.request("POST", path + "/state/approve", status=422)
        result = self.request("POST", path + "/inspect", {"confirmed": True})
        self.assertEqual(result["inspection"]["category"], "supported")
        self.assertEqual(result["inspection"]["suggestion"]["rows"], ".job-card")
        self.request("PUT", path + "/config", {**CONFIG, "rows": "["}, 422)
        self.request("PUT", path + "/config", {**CONFIG, "fields": {"unknown": "body"}}, 422)
        self.request("PUT", path + "/config", CONFIG)
        self.request("POST", path + "/run/collection", status=422)
        preview = self.request("POST", path + "/run/preview")
        self.assertEqual(len(preview["vacancies"]), 2)
        self.assertEqual(preview["vacancies"][0]["external_id"], "DATA-17")
        self.assertIsNone(preview["vacancies"][0].get("deadline"))
        self.assertEqual(self.request("GET")["sources"][0]["state"], "tested")

    def test_unsupported_and_failure_are_explicit(self):
        for url, expected in [(UNSUPPORTED, "unsupported"), (FAILED, "temporary_failure")]:
            path = f"/sources/{self.register(url)}"
            status = self.request("POST", path + "/inspect", {"confirmed": True})
            self.assertEqual(status["inspection"]["category"], expected)
            self.assertEqual(status["vacancies"], [])
        table = adapter.inspect(fixture_fetch(TABLE))
        self.assertEqual(table["suggestion"]["rows"], "table tbody tr")
        config = adapter.Selectors.model_validate({**table["suggestion"], "fields": {"location": ".location"}})
        table_result = adapter.collect(fixture_fetch(TABLE), config)
        self.assertEqual(table_result["vacancies"][0]["location"], "Edinburgh")

    def test_collection_matching_history_and_shared_watchlists(self):
        path = self.enabled()
        first, employer = self.list_with_employer("Research")
        second, _ = self.list_with_employer("AI")
        government = self.client.get("/api/analytics").json()
        original = self.request("POST", path + "/run/collection")
        self.assertEqual(original["counts"]["new"], 2)
        self.assertEqual(self.request("POST", path + "/run/collection")["counts"]["known"], 2)
        calls_after_collection = len(self.calls)
        for key in (first, second):
            rows = self.request("GET", f"/lists/{key}/results")["vacancies"]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["title"], "Data Scientist")
            self.assertIn("Exact target title", rows[0]["reasons"])
            self.assertIn("not available", rows[0]["sponsorship"])
        self.assertEqual(len(self.calls), calls_after_collection)
        self.request("PUT", f"/lists/{first}/employers/{employer}", {"subscribed": False})
        self.assertEqual(self.request("GET", f"/lists/{first}/results")["vacancies"], [])
        self.overrides[CARDS] = fixture_fetch(CARDS).text.replace("health research data", "public health data")
        self.assertEqual(self.request("POST", path + "/run/collection")["counts"]["changed"], 1)
        self.assertEqual(self.client.get("/api/analytics").json()["reviewed_posts"], government["reviewed_posts"])
        with store.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vacancies").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vacancy_observations").fetchone()[0], 3)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_bad_scans_keep_history_and_evidenced_empty_removes_only_after_two(self):
        path = self.enabled()
        self.request("POST", path + "/run/collection")
        self.overrides[CARDS] = None
        self.assertEqual(self.request("POST", path + "/run/collection")["status"], "failed")
        self.overrides[CARDS] = fixture_fetch(CARDS).text.replace('</body>', '<a rel="next" href="/more">Next</a></body>')
        self.assertEqual(self.request("POST", path + "/run/collection")["status"], "partial")
        self.overrides[CARDS] = '<p class="empty">No vacancies</p>'
        self.assertEqual(self.request("POST", path + "/run/collection")["counts"]["removed"], 0)
        self.assertEqual(self.request("POST", path + "/run/collection")["counts"]["removed"], 2)
        self.overrides[CARDS] = "<p>Changed site</p>"
        self.assertEqual(self.request("POST", path + "/run/collection")["category"], "unknown_structure")
        self.assertEqual(self.request("GET")["sources"][0]["state"], "needs_review")

    def test_direct_closure_is_evidence_and_preserves_the_vacancy(self):
        path = self.configured()
        config = {**CONFIG, "fields": {**CONFIG["fields"], "closed": ".status"}}
        self.request("PUT", path + "/config", config)
        self.request("POST", path + "/run/preview")
        self.request("POST", path + "/state/approve")
        self.request("POST", path + "/state/enable")
        self.request("POST", path + "/run/collection")
        self.overrides[CARDS] = fixture_fetch(CARDS).text.replace(
            '<h2>Data Scientist</h2>', '<h2>Data Scientist</h2><span class="status">Applications closed</span>')
        result = self.request("POST", path + "/run/collection")
        self.assertEqual(result["counts"]["changed"], 1)
        self.assertEqual(result["vacancies"][0]["status"], "closed")
        self.assertIn("closure", result["vacancies"][0]["evidence"]["fields"])

    def test_allow_pause_and_protect_approval_history(self):
        path = self.enabled()
        self.request("POST", path + "/state/pause")
        self.request("POST", path + "/run/collection", status=422)
        self.request("POST", path + "/state/enable")
        self.request("PUT", path + "/config", {**CONFIG, "rows": "article"})
        self.request("POST", path + "/state/enable", status=422)
        with store.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(approved_at) FROM source_configs").fetchone()[0], 1)

    def test_manual_collection_respects_shared_live_interval(self):
        self.enabled()
        first = service.execute(self.path, 1, "collection", fetcher=fixture_fetch,
                                clock=lambda: "2030-01-01T00:00:00Z")
        self.assertEqual(first["counts"]["new"], 2)
        with self.assertRaisesRegex(ValueError, "next eligible"):
            service.execute(self.path, 1, "collection", fetcher=fixture_fetch,
                            clock=lambda: "2030-01-01T00:00:10Z")

    def test_dashboard_route_and_local_origin(self):
        self.assertIn("Career Watchlist", self.client.get("/").text)
        self.assertIn("Employers and sources", self.client.get("/watchlist").text)
        self.assertIn("career_url", self.client.get("/watchlist-employers.csv").text)
        response = self.client.post("/api/watchlist/employers", json=self.employer(), headers={"Origin": "https://example.org"})
        self.assertEqual(response.status_code, 403)


class CollectionPolicy(unittest.TestCase):
    """Check limits and rejected destinations without sending any real employer HTTP."""

    def test_invalid_and_private_urls(self):
        for url in ("http://example.org", "https://localhost", "https://127.0.0.1", "https://169.254.169.254",
                    "https://10.0.0.1", "https://[::1]", "https://user@example.org", "https://example.org:8443"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                fetch.https_url(url)

    def test_private_resolution_and_redirect_are_rejected(self):
        private = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 443))
        with patch.object(fetch.socket, "getaddrinfo", return_value=[private]):
            with self.assertRaisesRegex(fetch.CollectionFailure, "unsafe"):
                fetch.resolve_public("example.org", fetch.monotonic() + 1)
        for target in ["https://127.0.0.1", "https://other.example.org", "http://example.org"]:
            def send(url, _deadline):
                return fetch.Page(url, 302, "text/html", ""), target
            with self.assertRaisesRegex(fetch.CollectionFailure, "blocked"):
                fetch.follow("https://example.org", "example.org", fetch.monotonic() + 1, send=send)

    def test_robot_policy_blocks_collection(self):
        robots = fetch.Page("https://example.org/robots.txt", 200, "text/plain",
                            "User-agent: *\nDisallow: /careers")
        with patch.object(fetch, "follow", wraps=fetch.follow) as follow, patch.object(
                fetch, "request") as request:
            follow.side_effect = lambda url, origin, deadline, send=None: (
                robots if send is None else send(url, deadline)[0])
            with self.assertRaisesRegex(fetch.CollectionFailure, "robots policy disallows"):
                fetch.fetch_page("https://example.org/careers")
            request.assert_not_called()

    def test_limits_duplicates_and_prevent_false_empty(self):
        card = '<article class="job-card"><h2>Role</h2><a href="/jobs/{n}">View</a></article>'
        data = "".join(card.format(n=number) for number in range(42))
        config = adapter.Selectors.model_validate(CONFIG)
        result = adapter.collect(fetch.Page(CARDS, 200, "text/html", data), config)
        self.assertEqual((result["status"], len(result["vacancies"])), ("partial", 40))
        duplicate = adapter.collect(fetch.Page(CARDS, 200, "text/html", card.format(n=1) * 3), config)
        self.assertEqual(len(duplicate["vacancies"]), 1)
        with self.assertRaises(fetch.CollectionFailure):
            adapter.collect(fetch.Page(CARDS, 200, "text/html", "<p>nothing loaded</p>"), config)
