"""Exercise Stage 10 scheduling and incremental collection without the internet.

Fake clocks and mocked HTTP make runs reproducible. Temporary PDF fixtures,
manifests and SQLite files exercise the actual pipeline rather than stubbed ETL.
"""

import json
import subprocess  # Spawn a second process to test a kernel-owned lock.
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from database.query_recruitment import query
from database.recruitment_store import connect
from pipeline.collection_http import CollectionError
from pipeline.draft_ingestion import pending_observations
from pipeline.run_pipeline import execute_source, plan, tick
from pipeline.scheduling import lock_held, source_lock, source_state
from pipeline.source_registry import load_sources, validate_source
from test_collection import Response, api_page, http_error, notice, scripted_opener
from test_document_processing import tiny_pdf

NOW = "2026-12-09T07:00:00.000000Z"


def run_row(status, start, end=None, *, mode="live", collection_status=None):
    """Build an operational summary matching the scheduler's recorded fields."""
    return {"source_key": "ssc", "mode": mode, "status": status, "started_at_utc": start,
            "finished_at_utc": end, "collection_status": collection_status,
            "collection_finished_at_utc": end, "errors": []}


class ScheduleTests(unittest.TestCase):
    """Check interval reasoning, timezones, and cross-process recovery with fixed clocks."""

    def setUp(self):
        """Create isolated registry state and pipeline directories."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "state"
        self.sources = load_sources()

    def test_intervals_and_never_run(self):
        """Manual is excluded and a first run becomes due once a live interval is configured."""
        ssc = self.sources["ssc"]
        self.assertEqual(source_state(ssc, [], NOW)["reason"], "manual_only")
        last = run_row("succeeded", NOW, "2026-12-09T07:10:00Z", collection_status="succeeded")
        for interval, day in [(24, 10), (48, 11), (72, 12)]:
            source = dict(ssc, collection_interval_hours=interval)
            self.assertTrue(source_state(source, [], NOW)["due"])
            early = source_state(source, [last], f"2026-12-{day}T07:09:59Z")
            self.assertFalse(early["due"])
            self.assertTrue(source_state(source, [last], f"2026-12-{day}T07:10:00Z")["due"])
        self.assertEqual(source_state(self.sources["tnpsc"], [], NOW)["reason"], "manual_only")

    def test_timezone_preference_and_retry(self):
        """Interpret preferred time locally and back off failures without moving the last success."""
        source = dict(self.sources["ssc"], collection_interval_hours=24, preferred_local_time="13:00")
        validate_source(source)
        self.assertEqual(source_state(source, [], NOW)["next_eligible_at_utc"], "2026-12-09T07:30:00+00:00")
        other = dict(source, timezone="America/New_York")
        self.assertEqual(source_state(other, [], NOW)["next_eligible_at_utc"], "2026-12-09T18:00:00+00:00")
        good = run_row("succeeded", "2026-12-08T07:30:00Z", "2026-12-08T07:31:00Z", collection_status="succeeded")
        bad = run_row("failed", "2026-12-09T07:31:00Z", "2026-12-09T07:32:00Z", collection_status="failed")
        state = source_state(source, [good, bad], "2026-12-09T08:00:00Z")
        self.assertEqual(state["last_success_at_utc"], good["finished_at_utc"])
        self.assertEqual(state["last_successful_collection_at_utc"], good["finished_at_utc"])
        self.assertEqual(state["next_eligible_at_utc"], "2026-12-09T08:32:00+00:00")
        self.assertEqual(state["recent_failures"], 1)
        self.assertTrue(source_state(source, [good, bad], "2026-12-09T08:32:00Z")["due"])
        with self.assertRaisesRegex(ValueError, "preferred_local_time"):
            validate_source(dict(source, preferred_local_time="24:00"))

    def test_dry_run_and_scheduler_dispatch(self):
        """Read-only planning creates no state, and a tick dispatches only due sources."""
        ssc = self.sources["ssc"]
        ssc["collection_interval_hours"] = 48
        planned = plan(self.sources, self.root, NOW)
        self.assertEqual(planned["due_sources"], ["ssc"])
        self.assertFalse(planned["writes"])
        self.assertFalse(self.root.exists())
        with patch("pipeline.run_pipeline.execute_source", return_value={"status": "succeeded"}) as execute:
            result = tick(self.sources, self.root, self.root / "test.sqlite", clock=lambda: NOW)
        self.assertEqual(result["sources_executed"], 1)
        self.assertEqual(result["sources_skipped"], 1)
        self.assertTrue(execute.call_args.kwargs["scheduled"])

    def test_process_exit_releases_source_lock_and_marks_interruption(self):
        """An independent lock owner blocks manual execution, and death permits a later run."""
        lock = self.root / "locks" / "ssc.lock"
        child = subprocess.Popen(
            [sys.executable, "-c",
             "import sys,time; from pipeline.scheduling import source_lock; "
             "lock=source_lock(sys.argv[1]); print(lock.__enter__(),flush=True); time.sleep(60)", str(lock)],
            stdout=subprocess.PIPE, text=True,
        )
        try:
            self.assertEqual(child.stdout.readline().strip(), "True")
            self.assertTrue(lock_held(lock))
            blocked = execute_source(self.sources["ssc"], mode="offline", root=self.root, listing_ids=["anything"])
            self.assertEqual(blocked["reason"], "overlap")
        finally:
            child.kill()
            child.wait(timeout=10)
            child.stdout.close()
        self.assertFalse(lock_held(lock))
        self.assertTrue(lock.exists())
        with source_lock(lock) as acquired:
            self.assertTrue(acquired)
        interrupted = source_state(self.sources["ssc"],
                                   [run_row("running", "2026-12-09T06:00:00Z")], NOW)
        self.assertEqual(interrupted["status"], "interrupted")


class PipelineTests(unittest.TestCase):
    """Run real processing and SQLite with offline fixtures and controlled HTTP responses."""

    def setUp(self):
        """Isolate artifacts and database from the user's Stage 9 workspace."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.data = self.folder / "data"
        self.root = self.data / "pipeline"
        self.db = self.data / "recruitment.sqlite3"
        self.source = load_sources()["ssc"]

    def pdf(self, title, original=False):
        """Generate a small valid PDF with or without safe notice-level candidates."""
        path = self.folder / "test.pdf"
        lines = [
            "The board will hold an examination for recruitment to the post of Clerk.",
            "Dates for submission of online applications 01-12-2026 to 31-12-2026",
            "Last date and time for receipt of online applications 31-12-2026 (23:00)",
        ] if original else None
        tiny_pdf(path, heading=title, lines=lines)
        return path.read_bytes()

    def execute(self, mode, **options):
        """Run the real orchestrator with controlled local output paths."""
        return execute_source(self.source, mode=mode, root=self.root, database=self.db,
                              data_root=self.data, **options)

    def live(self, body, **options):
        """Mock a one-page public board and response body using real PDF bytes."""
        opener, _ = scripted_opener(api_page([notice("listing-a", "uploads/sample.pdf")]), Response(body))
        return self.execute("live", opener=opener, **options)

    def test_offline_replay_reuses_artifacts_and_does_not_select_drafts(self):
        """Replay a local collection manifest twice and observe zero duplicate facts or selections."""
        first = self.live(self.pdf("Notice", original=True))
        self.assertEqual(first["status"], "succeeded")
        self.assertGreater(first["counts"]["draft_assertions_created"], 0)
        with patch("pipeline.run_pipeline.run_collection", side_effect=AssertionError("offline replay requested HTTP")):
            second = self.execute("offline", collection_manifest=first["stages"]["collection"])
            third = self.execute("offline", collection_manifest=first["stages"]["collection"])
        for run in (second, third):
            self.assertEqual(run["status"], "succeeded")
            self.assertEqual(run["counts"]["processing_reuses"], 1)
            self.assertEqual(run["counts"]["extraction_reuses"], 1)
            self.assertEqual(run["counts"]["draft_assertions_created"], 0)
            self.assertEqual(run["database_writes"]["collection_runs"], 0)
        with closing(connect(self.db)) as db:
            self.assertEqual(len(query(db, "notifications")), 0)
            self.assertGreater(len(query(db, "review")), 0)
            self.assertEqual(db.execute("SELECT count(*) FROM fact_selections").fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_changed_document_preserves_both_blobs_and_excludes_unlinked_amendment(self):
        """Changed bytes become a new PDF and an unverified amendment is queued."""
        baseline = self.live(self.pdf("Notice", original=True))
        self.assertEqual(baseline["status"], "succeeded")
        before = baseline["counts"]["draft_assertions_created"]
        revised = self.live(self.pdf("Corrigendum supersedes corrigendum. Pay Level-6"))
        self.assertEqual(revised["status"], "succeeded")
        self.assertEqual(revised["counts"]["changed_documents"], 1)
        self.assertEqual(revised["counts"]["new_document_contents"], 1)
        self.assertEqual(revised["counts"]["draft_assertions_created"], 0)
        with closing(connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM document_contents").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM recruitment_notifications").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM recruitment_facts").fetchone()[0], before)
            self.assertGreater(len(pending_observations(db, 5)), 0)
            self.assertEqual(db.execute("SELECT count(*) FROM fact_selections").fetchone()[0], 0)

    def test_partial_collection_and_failed_attempt_are_registered(self):
        """Keep a good attachment despite a 404 and track a later transport setup failure."""
        opener, _ = scripted_opener(
            api_page([notice("ok", "uploads/missing.pdf", "uploads/sample.pdf")]),
            http_error(404), Response(self.pdf("Notice", original=True)),
        )
        partial = self.execute("live", opener=opener, limits={"max_documents": 2})
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["counts"]["failed_downloads"], 1)
        self.assertEqual(partial["counts"]["documents_complete"], 1)
        with patch("pipeline.collect.live_opener", side_effect=CollectionError("tls", "Unverified certificate")):
            failed = self.execute("live")
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["errors"][0]["stage"], "collection")
        with closing(connect(self.db)) as db:
            self.assertEqual([row[0] for row in db.execute("SELECT outcome FROM collection_runs ORDER BY run_id")],
                             ["partial", "failed"])
            self.assertEqual(db.execute("SELECT count(*) FROM source_attachments").fetchone()[0], 2)

    def test_model_failure_is_retryable_while_deterministic_drafts_are_saved(self):
        """Do not cache a model outage as a complete extraction result."""
        body = self.pdf("Notice", original=True)
        with patch("pipeline.extract_recruitment.ollama_claims", side_effect=OSError("Ollama unavailable")):
            failed_model = self.live(body, model="qwen2.5:7b")
        self.assertEqual(failed_model["status"], "partial")
        self.assertGreater(failed_model["counts"]["draft_assertions_created"], 0)
        with patch("pipeline.extract_recruitment.ollama_claims", return_value=([], [])) as model:
            recovered = self.execute("offline", collection_manifest=failed_model["stages"]["collection"],
                                     model="qwen2.5:7b")
        self.assertEqual(recovered["status"], "succeeded")
        self.assertEqual(recovered["counts"]["llm_requests"], 1)
        model.assert_called_once()

    def test_reviewed_fact_survives_an_automated_run(self):
        """Seed a reviewed record, then confirm an unlinked result cannot replace it."""
        from database.recruitment_store import add_fact, put
        # Create one existing reviewed record from a completed provisional original notice.
        baseline = self.live(self.pdf("Notice", original=True))
        self.assertEqual(baseline["status"], "succeeded")
        with closing(connect(self.db)) as db, db:
            row = db.execute("SELECT * FROM recruitment_documents").fetchone()
            db.execute("UPDATE recruitment_documents SET link_status='verified' WHERE recruitment_document_id=?",
                       (row["recruitment_document_id"],))
            post = put(db, "advertised_posts", "post_id",
                       {"notification_id": row["notification_id"], "post_key": "test-clerk"})
            add_fact(db, row["notification_id"], post, row["recruitment_document_id"], "test-reviewed-title",
                     {"field": "title", "status": "verified", "value": "Clerk", "normalized_value": "Clerk",
                      "method": "test_manual", "pdf_page": 1, "printed_page": "42",
                      "excerpt": "recruitment to the post of Clerk", "citation_match": True, "warnings": []},
                     select=True)
        result = self.live(self.pdf("Declaration of Result"))
        self.assertEqual(result["status"], "succeeded")
        with closing(connect(self.db)) as db:
            self.assertEqual(query(db, "posts")[0]["value"], "Clerk")
            self.assertEqual(db.execute("SELECT count(*) FROM fact_selections").fetchone()[0], 1)
