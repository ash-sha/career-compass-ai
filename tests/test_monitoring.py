"""Controlled-clock tests for opt-in dispatch, vacancy events, retries and daily rollups."""

import json
import unittest
from datetime import datetime, timedelta, timezone

from career_watchlist import fetch, monitoring, notifications, reference, semantic, store
from database.recruitment_store import encode
from pipeline.scheduling import source_lock
from tests import test_watchlist as workflow
from tests.watchlist_demo import CARDS, fixture_fetch


class MonitorTest(unittest.TestCase):
    """Keep fixtures and schedules isolated from the owner's data and from the network."""

    def setUp(self):
        self.work = workflow.WatchlistWorkflow()
        self.work.setUp()
        self.addCleanup(self.work.doCleanups)
        self.clock = datetime(2030, 1, 3, 12, tzinfo=timezone.utc)
        self.path = self.work.path

    def time(self):
        """Provide the same coherent UTC clock to each controlled run."""
        return self.clock.isoformat()

    def schedule(self, **changes):
        """Opt in to the test source and bind the active revision."""
        return monitoring.configure(self.path, "employer", "1", monitoring.Schedule(
            **{"active": True, "confirm_terms": True, **changes}))

    def tick(self, loader=None):
        """Run one actual scheduler tick over saved HTML fixture responses."""
        return monitoring.run_tick(self.path, clock=self.time, fetcher=loader or self.loader,
            embedding=lambda db, key: {"embedded": 0, "reused": len(store.vacancy_rows(db, key))})

    def loader(self, url):
        """Render the current fixture revision without network requests."""
        self.work.calls.append(url)
        if url in self.work.overrides:
            content = self.work.overrides[url]
            if content is None:
                raise fetch.CollectionFailure("HTTP 503 temporary failure.")
            return fetch.Page(url, 200, "text/html", content)
        return fixture_fetch(url)

    def plan(self):
        """Inspect the employer branch of the shared plan."""
        with store.connect(self.path) as db:
            return next(row for row in monitoring.plan(db, self.path, self.time())
                        if row["kind"] == "employer")

    def test_default_unapproved_and_shared_execution(self):
        path = self.work.configured()
        self.assertEqual(self.plan()["reason"], "manual_only")
        with self.assertRaisesRegex(ValueError, "Approve"):
            self.schedule()
        for action in ("run/preview", "state/approve", "state/enable"):
            self.work.request("POST", path + "/" + action)
        first, _ = self.work.list_with_employer("Research")
        self.work.list_with_employer("AI")
        self.schedule()
        self.assertTrue(self.plan()["due"])
        before = len(self.work.calls)
        result = self.tick()
        self.assertEqual(len(self.work.calls) - before, 1)
        self.assertEqual(result["runs"][0]["counts"]["new"], 2)
        self.assertEqual(len(result["embedding_runs"]), 2)
        self.assertEqual(self.tick()["runs"], [])
        with store.connect(self.path) as db:
            self.assertEqual(len(store.vacancy_rows(db, first)), 2)
            self.assertIn("new_opportunity", {row["kind"] for row in notifications.inbox(db, first)["items"]})

    def test_busy_restart_failed_backoff_and_partial_preserve(self):
        self.work.enabled()
        self.work.list_with_employer("AI")
        self.schedule(retry_hours=2, max_failures=2)
        with source_lock(monitoring.worker_lock(self.path)):
            self.assertEqual(self.tick()["status"], "busy")
        with service_lock(self.path):
            self.assertFalse(self.plan()["due"])
        self.work.overrides[CARDS] = None
        self.assertEqual(self.tick()["runs"][0]["status"], "failed")
        self.assertEqual(self.plan()["reason"], "not_due")
        self.assertIn("14:00", self.plan()["next_eligible_at_utc"])
        self.clock += timedelta(hours=2)
        self.assertEqual(self.tick()["runs"][0]["status"], "failed")
        self.assertEqual(self.plan()["reason"], "failure_limit")
        with store.connect(self.path) as db:
            db.execute("DELETE FROM monitor_attempts")
            db.execute("INSERT INTO monitor_attempts VALUES(NULL,'employer','1',?,NULL,'running','{}')", (self.time(),))
        self.assertEqual(self.tick()["runs"], [])
        with store.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT status FROM monitor_attempts").fetchone()[0], "interrupted")

    def test_partial_needs_acknowledgement_and_pauses(self):
        self.work.overrides[CARDS] = fixture_fetch(CARDS).text + '<a rel="next" href="/next">Next</a>'
        path = self.work.enabled()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.schedule()
        self.schedule(allow_partial=True)
        self.assertEqual(self.tick()["runs"][0]["status"], "partial")
        self.assertEqual(self.plan()["reason"], "not_due")
        self.clock += timedelta(hours=24)
        self.work.request("POST", path + "/state/pause")
        self.assertEqual(self.plan()["reason"], "paused_or_review")
        self.work.request("POST", path + "/state/enable")
        self.assertTrue(self.plan()["due"])
        self.work.overrides[CARDS] = "<p>Unexpected site change.</p>"
        self.assertEqual(self.tick()["runs"][0]["status"], "failed")
        self.assertEqual(self.plan()["reason"], "paused_or_review")
        with store.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vacancies WHERE status IN ('open','unknown')").fetchone()[0], 2)

    def test_change_notifications_deadlines_read_and_digest(self):
        source = self.work.configured()
        self.work.request("PUT", source + "/config", {**workflow.CONFIG, "fields": {**workflow.CONFIG["fields"], "closed": ".status"}})
        for action in ("run/preview", "state/approve", "state/enable"):
            self.work.request("POST", source + "/" + action)
        key, _ = self.work.list_with_employer("Careers")
        self.work.request("PUT", f"/lists/{key}", {"name": "Careers", "preferences": {"titles": ["KTP Associate", "Data Scientist"]}})
        self.work.request("PUT", f"/lists/{key}/monitor-preferences",
                          {"minimum_score": 10, "timezone": "Europe/London", "digest_time": "00:00"})
        self.schedule()
        self.work.overrides[CARDS] = fixture_fetch(CARDS).text.replace("2027-03-10", "2030-01-10")
        self.tick()
        report = self.work.request("GET", f"/lists/{key}/monitoring")
        self.assertTrue(report["digest"])
        self.assertIn("reminder", [row["kind"] for row in report["items"]])
        before = len(report["items"])
        self.tick()
        self.assertEqual(len(self.work.request("GET", f"/lists/{key}/monitoring")["items"]), before)
        self.work.request("PUT", f"/lists/{key}/notifications/all")
        self.assertEqual(self.work.request("GET", f"/lists/{key}/monitoring")["unread"], 0)
        self.clock += timedelta(hours=24)
        self.work.overrides[CARDS] = self.work.overrides[CARDS].replace("2030-01-10", "2030-01-06").replace(
            "<h2>KTP Associate</h2>", "<h2>KTP Associate</h2><span class='status'>Applications closed</span>").replace(
            "health research data", "changed clinical research data")
        update = self.tick()
        self.assertEqual(update["runs"][0]["counts"]["changed"], 2)
        items = self.work.request("GET", f"/lists/{key}/monitoring")["items"]
        self.assertTrue({"description", "closed", "deadline"} <= {row["kind"] for row in items})
        self.assertFalse(any(row["active"] and row["kind"] == "reminder" for row in items))
        with store.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM career_digests").fetchone()[0], 2)

    def test_preference_change_refreshes_only_watchlist_vector(self):
        """A preference-only edit reruns matching without a website request."""
        self.work.enabled()
        key, _ = self.work.list_with_employer("Research")
        self.schedule()
        vectors = [1.0] + [0.0] * 767
        def embed(db, watchlist):
            prefs = json.loads(store.watchlist(db, watchlist)["preferences"])
            return semantic.refresh(db, watchlist, prefs, store.vacancy_rows(db, watchlist),
                                    embed=lambda texts: [vectors for _ in texts], identity=lambda _: "fixture-model")
        first = monitoring.run_tick(self.path, clock=self.time, fetcher=self.loader, embedding=embed)
        self.assertEqual(first["embedding_runs"][0]["embedded"], 3)
        count = len(self.work.calls)
        self.work.request("PUT", f"/lists/{key}", {"name": "Research", "preferences": {"titles": ["Data Scientist"]},
                          "interest_description": "Health data"})
        second = monitoring.run_tick(self.path, clock=self.time, fetcher=self.loader, embedding=embed)
        self.assertEqual(second["runs"], [])
        self.assertEqual((second["embedding_runs"][0]["embedded"], second["embedding_runs"][0]["reused"]), (1, 2))
        self.assertEqual(len(self.work.calls), count)

    def test_recent_unchanged_details_are_skipped(self):
        """Scheduled scans retain details on unchanged listings and avoid repeat requests."""
        self.work.overrides[CARDS] = fixture_fetch(CARDS).text.replace(
            "Apply Python and SQL to health research data.", "Listing short text.")
        self.work.overrides["https://careers.example.org/jobs/17"] = "<main>Detailed responsibilities.</main>"
        path = self.work.configured()
        revision = {**workflow.CONFIG, "max_details": 1, "detail_fields": {"description": "main"}}
        self.work.request("PUT", path + "/config", revision)
        self.work.request("POST", path + "/run/preview")
        self.work.request("POST", path + "/state/approve")
        self.work.request("POST", path + "/state/enable")
        key, _ = self.work.list_with_employer("Data")
        self.schedule()
        first = self.tick()
        self.assertEqual(first["runs"][0]["details"], 1)
        requests_before = self.work.calls.count("https://careers.example.org/jobs/17")
        self.clock += timedelta(hours=24)
        second = self.tick()
        self.assertEqual(second["runs"][0]["details"], 0)
        self.assertEqual(second["runs"][0]["counts"]["known"], 2)
        self.assertEqual(self.work.calls.count("https://careers.example.org/jobs/17"), requests_before)
        with store.connect(self.path) as db:
            self.assertIn("Detailed responsibilities.", [item.get("description") for item in store.vacancy_rows(db, key)])

    def test_reference_refresh_is_atomic(self):
        """One malformed official page must preserve every existing snapshot."""
        core = '<main><div class="govspeak">{}</div></main>'
        entries = "<ul>" + "".join(f"<li>Organisation {n}</li>" for n in range(11)) + "</ul>"
        contents = {"hosts": '<h2 id="approved-research-organisations">Host</h2>' + entries,
                    "funders": '<h2 id="endorsed-funders">Funder</h2>' + entries,
                    "guidance": '<h2 id="eligibility">Eligibility</h2><p>' + "Official guidance. " * 20 + "</p>"}
        def retrieve(url, broken=False):
            kind = next(key for key,value in reference.SOURCES.items() if value == url)
            html = f'<link rel="canonical" href="{url}">' + core.format(contents[kind])
            return fetch.Page(url, 200, "text/html", "Unavailable" if broken and kind == "guidance" else html)
        self.assertEqual(len(monitoring.refresh_reference(self.path, retrieve)), 3)
        with self.assertRaises(ValueError):
            monitoring.refresh_reference(self.path, lambda url: retrieve(url, broken=True))
        with store.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM official_reference_versions").fetchone()[0], 3)

    def test_local_calendar_uses_known_source_timezone(self):
        instant = "2030-01-03T20:00:00Z"
        base = {"deadline": "2030-01-04", "status": "unknown"}
        self.assertEqual(notifications.close_date({**base, "employer_country": "GB"}, instant), 1)
        self.assertEqual(notifications.close_date({**base, "employer_country": "IN"}, instant), 0)
        self.assertIsNone(notifications.close_date({**base, "employer_country": "US"}, instant))


def service_lock(path):
    """Exercise the same source lock the production fetcher uses."""
    from career_watchlist.service import lock_path
    return source_lock(lock_path(path, "1"))
