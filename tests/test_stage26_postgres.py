"""Run real PostgreSQL checks with a fictional provider transport and isolated snapshots."""

import os
import unittest
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException
from fastapi.testclient import TestClient

from assistant_rag.agent import run_agent
from assistant_rag.chat import session_scope
from assistant_rag.agent_tools import validate_arguments
from career_watchlist import store
from database.pg_access import source_lease
from database.postgres.migrate import FICTIONAL_ACCOUNTS, migrate
from database.query_recruitment import query
from database.recruitment_store import connect
from local_app.api import create_app
from personalisation.demo import run_demo
from secure_app.auth import COOKIE, Principal, SupabaseAuth, token_digest
from secure_app.runtime import Settings, Runtime

ORIGIN = "http://127.0.0.1:8777"
ACTORS = list(FICTIONAL_ACCOUNTS) + ["10000000-0000-4000-8000-000000000004"]
PASSWORD = "fictional-password-26"


def fictional_provider(endpoint, *, payload=None, access=None):
    """Exercise the real provider adapter without making an external request."""
    if endpoint.startswith("/signup?"):
        return {}
    if endpoint.startswith("/token?") and payload["password"] == PASSWORD:
        name = payload["email"].split("@")[0]
        if name in {"a", "b", "admin", "delete", "unverified"}:
            return {"access_token": "fictional-stage26-token-" + name, "expires_in": 1800}
    if endpoint == "/user":
        name = access.removeprefix("fictional-stage26-token-")
        return {"id": ACTORS[["a", "b", "admin", "delete", "unverified"].index(name) % len(ACTORS)],
                "email_confirmed_at": name != "unverified", "aud": "authenticated",
                "app_metadata": {"role": "admin"}}
    raise HTTPException(401, "Invalid fictional credentials.")


def application(dsn):
    """Share identical application wiring between headless browser and API tests."""
    settings = Settings(dsn, ORIGIN, "https://stage26.supabase.co", "sb_publishable_fixture")
    provider = SupabaseAuth(settings.auth_url, settings.auth_key, transport=fictional_provider)
    runtime = Runtime(settings, provider)
    return runtime, create_app(database=runtime.catalog, secure=runtime, model_enabled=False,
                               demo_at="2027-01-02T10:00:00+05:30")


@unittest.skipUnless(os.getenv("COMPASS_STAGE26_APP_DSN"), "Requires isolated Stage 26 PostgreSQL fixture")
class Stage26Postgres(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Import and re-import the same protected data before testing application mutations."""
        cls.dsn = os.environ["COMPASS_STAGE26_APP_DSN"]
        cls.owner = os.environ["COMPASS_STAGE26_ADMIN_DSN"]
        fixture = Path(os.environ["COMPASS_STAGE26_FIXTURES"])
        recruitment = Path(os.environ["COMPASS_STAGE26_RECRUITMENT"])
        cls.snapshots = {"recruitment": recruitment, "profiles": fixture / "profiles.sqlite3",
                         "watchlist": fixture / "career.sqlite3"}
        cls.counts = migrate(cls.owner, cls.snapshots)
        cls.repeat = migrate(cls.owner, cls.snapshots)
        cls.runtime, cls.app = application(cls.dsn)

    def client(self, name=None):
        """Give each actor independent browser cookies."""
        client = TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        self.addCleanup(client.close)
        if name:
            response = client.post("/api/account/sign-in",
                                   json={"email": name + "@example.invalid", "password": PASSWORD})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("HttpOnly", response.headers["set-cookie"])
        return client

    def test_migration_and_queries(self):
        self.assertEqual(self.counts, self.repeat)
        self.assertEqual(self.counts["recruitment"]["advertised_posts"], 24)
        self.assertEqual(self.counts["watchlist"]["official_reference_entries"], 435)
        with closing(connect(self.snapshots["recruitment"])) as sqlite, closing(self.runtime.catalog.open()) as postgres:
            for report in ("organisations", "notifications", "posts", "facts", "status", "history", "eligibility"):
                with self.subTest(report=report):
                    args = {"known_at": "2027-01-02T04:30:00Z", "effective_at": "2027-01-02T04:30:00Z"}
                    self.assertEqual(query(sqlite, report, **args), query(postgres, report, **args))
        original = run_demo(self.snapshots["recruitment"])
        self.assertEqual(len(original["outcomes"]), 48)
        self.assertEqual(original, run_demo(self.runtime.catalog))

    def test_public_and_owned_actions(self):
        anonymous, a, b, admin = [self.client(name) for name in (None, "a", "b", "admin")]
        for route in ("/api/jobs", "/api/analytics", "/api/notices"):
            self.assertEqual(anonymous.get(route).status_code, 200, route)
        for route in ("/api/profile", "/api/recommendations", "/api/tracker", "/api/watchlist", "/api/admin/sources"):
            self.assertEqual(anonymous.get(route).status_code, 401, route)
        for index, actor in enumerate((a, b), 1):
            self.assertIn(f"Fictional graduate {index}", actor.get("/api/profile").text)
            self.assertIn(f"Private fictional note {index}", actor.get("/api/tracker").text)
            self.assertIn(f"Fictional government notice {index}", actor.get("/api/notifications").text)
            self.assertEqual(actor.get("/api/recommendations").status_code, 200)
        self.assertEqual(a.put("/api/profile", json={"user_id": ACTORS[1]}).status_code, 422)
        self.assertEqual(b.get("/api/watchlist").status_code, 403)
        self.assertEqual(b.get("/api/admin/sources").status_code, 403)
        self.assertEqual(b.post("/api/admin/review/1/select", json={"note": "denied"}).status_code, 403)
        self.assertEqual(admin.get("/api/admin/sources").status_code, 200)
        self.assertEqual(admin.get("/api/admin/review").status_code, 200)
        key = a.get("/api/watchlist").json()["watchlists"][0]["id"]
        foreign = admin.get("/api/watchlist").json()["watchlists"][0]["id"]
        self.assertEqual(a.get(f"/api/watchlist/lists/{foreign}/results").status_code, 404)
        self.assertEqual(a.delete(f"/api/watchlist/lists/{foreign}").status_code, 404)
        self.assertEqual(admin.get(f"/api/watchlist/lists/{key}/notifications").status_code, 404)
        self.assertIn("Fictional notice 1", a.get(f"/api/watchlist/lists/{key}/notifications").text)
        with store.connect(self.snapshots["watchlist"]) as sqlite:
            expected = store.results(sqlite, key, owner=ACTORS[0])
        result = a.get(f"/api/watchlist/lists/{key}/results")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(expected)
        self.assertEqual(result.json()["vacancies"], expected)
        shared = admin.get(f"/api/watchlist/lists/{foreign}/results").json()["vacancies"]
        self.assertEqual([row["id"] for row in shared], [row["id"] for row in expected])

    def test_admin_approval_gates_and_audit(self):
        """Exercise an audited fact selection and a pending source with no network requests."""
        import psycopg
        from database.recruitment_store import stable_key

        admin, ordinary = self.client("admin"), self.client("b")
        employer = {"name": "Fictional Stage 26 employer", "kind": "private", "country": "GB",
                    "homepage": "https://example.com/", "career_url": "https://example.com/stage26-test"}
        route = "/api/admin/sources"
        self.assertEqual(ordinary.post(route, json=employer).status_code, 403)
        blocked = {**employer, "career_url": "https://127.0.0.1/careers"}
        self.assertEqual(admin.post(route, json=blocked).status_code, 422)
        source = admin.post(route, json=employer)
        self.assertEqual(source.status_code, 200, source.text)
        source_id = source.json()["id"]
        note = "Fictional audit verification"
        selection_key = None
        try:
            self.assertEqual(source.json()["state"], "registered")
            self.assertEqual(admin.post(f"{route}/{source_id}/approve/1", json={}).status_code, 422)
            self.assertNotIn(employer["name"], self.client("a").get("/api/watchlist").text)
            with psycopg.connect(self.owner) as db:
                fact = db.execute("SELECT fact_id FROM cc_catalog.recruitment_facts "
                                  "WHERE review_status='verified' ORDER BY fact_id LIMIT 1").fetchone()[0]
            selection_key = stable_key("staging-review", str(fact), "", note)
            response = admin.post(f"/api/admin/review/{fact}/select", json={"note": note})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["selected"])
            self.assertFalse(admin.post(f"/api/admin/review/{fact}/select", json={"note": note}).json()["selected"])
            with psycopg.connect(self.owner) as db:
                result = db.execute("SELECT reviewer_id FROM cc_catalog.review_audit JOIN "
                                    "cc_catalog.fact_selections USING(selection_id) WHERE selection_key=%s",
                                    (selection_key,)).fetchone()
                self.assertEqual(result[0], ACTORS[2])
        finally:
            with psycopg.connect(self.owner) as db:
                db.execute("DELETE FROM cc_catalog.review_audit WHERE selection_id IN "
                           "(SELECT selection_id FROM cc_catalog.fact_selections WHERE selection_key=%s)", (selection_key,))
                db.execute("DELETE FROM cc_catalog.fact_selections WHERE selection_key=%s", (selection_key,))
                org = db.execute("DELETE FROM cc_career.sources WHERE id=%s RETURNING organisation_id",
                                 (source_id,)).fetchone()
                db.execute("DELETE FROM cc_career.organisations WHERE id=%s", (org[0],))

    def test_rls_and_actual_agent_dispatch(self):
        """Prove RLS independently of HTTP and reject an injected model tool call."""
        actor = Principal(ACTORS[0], False, True)
        with self.runtime.transaction("cc_personal", actor) as db:
            self.assertIsNone(db.execute("SELECT user_id FROM user_profiles WHERE user_id=?", (ACTORS[1],)).fetchone())
            self.assertEqual(db.execute("DELETE FROM user_profiles WHERE user_id=?", (ACTORS[1],)).rowcount, 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM local_tracker").fetchone()[0], 1)
        reads = []

        def load_owned_profile():
            from personalisation.profiles import read_profile
            reads.append(actor.user_id)
            with self.runtime.personal(actor).transaction() as db:
                return read_profile(db, actor.user_id)

        replies = iter([
            {"message": {"tool_calls": [{"function": {"name": "recommendations", "arguments": {"user_id": ACTORS[1]}}},
                                       {"function": {"name": "recommendations", "arguments": {}}}]}},
            {"message": {"content": ""}},
        ])

        def local_fixture(_endpoint, payload, **_options):
            self.assertNotIn("2001-01-01", str(payload))
            self.assertNotIn("Fictional graduate", str(payload))
            return next(replies, {"message": {"content": ""}})

        output = run_agent("What are my recommendations?", mode="personalised", database=self.runtime.catalog,
                           at="2027-01-02T04:30:00Z", model_client=local_fixture,
                           session=session_scope(profile_id=actor.user_id, profile_loader=load_owned_profile))
        self.assertEqual(reads, [ACTORS[0]])
        self.assertGreaterEqual(output["tool_calls"], 1)

    def test_sessions_ai_and_failure_boundaries(self):
        import psycopg
        a = self.client("a")
        self.assertEqual(a.post("/api/account/register", json={"email": "demo@example.invalid", "password": PASSWORD}).status_code, 200)
        self.assertEqual(a.post("/api/account/sign-in", json={"email": "unverified@example.invalid", "password": PASSWORD}).status_code, 401)
        self.assertEqual(a.put("/api/profile", headers={"Origin": "https://wrong.invalid"}, json={}).status_code, 403)
        self.assertEqual(a.put("/api/profile", json={"x": "a" * 120_001}).status_code, 413)
        self.assertEqual(a.post("/api/chat", json={"question": "Recommend jobs", "user_id": ACTORS[1]}).status_code, 422)
        result = a.post("/api/chat", json={"question": "Which jobs should I apply for?", "mode": "personalised", "engine": "agent"})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertNotIn("2001-01-01", result.text)
        self.assertNotIn("Fictional graduate 2", result.text)
        with self.assertRaises(ValueError):
            validate_arguments("recommendations", {"user_id": ACTORS[1]}, {"recommendations"})
        with self.assertRaises(ValueError):
            validate_arguments("run_sql", {}, {"recommendations"})
        digest = token_digest(a.cookies.get(COOKIE))
        with psycopg.connect(self.owner) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM cc_security.sessions WHERE digest=%s", (digest,)).fetchone()[0], 1)
            db.execute("UPDATE cc_security.sessions SET expires_at=now()-interval '1 minute' WHERE digest=%s", (digest,))
        self.assertEqual(a.get("/api/profile").status_code, 401)
        b = self.client("b")
        self.assertEqual(b.post("/api/account/sign-out", json={}).status_code, 200)
        self.assertEqual(b.get("/api/profile").status_code, 401)
        anonymous = self.client()
        anonymous.cookies.set(COOKIE, "0" * 64)
        self.assertEqual(anonymous.get("/api/profile").status_code, 401)

    def test_account_erasure(self):
        import psycopg
        # This extra synthetic account is disposable between controlled runs.
        with psycopg.connect(self.owner) as db:
            db.execute("DELETE FROM cc_security.accounts WHERE user_id=%s", (ACTORS[3],))
        actor = self.client("delete")
        try:
            self.assertEqual(actor.put("/api/profile", json={"display_name": "Fictional erasure"}).status_code, 200)
            self.assertEqual(actor.delete("/api/profile").status_code, 200)
            self.assertIsNone(actor.get("/api/profile").json()["profile"])
            self.assertEqual(actor.put("/api/profile", json={"display_name": "Fictional erasure"}).status_code, 200)
            self.assertEqual(actor.delete("/api/account").status_code, 200)
            self.assertEqual(actor.get("/api/profile").status_code, 401)
            self.assertEqual(actor.post("/api/account/sign-in", json={"email": "delete@example.invalid", "password": PASSWORD}).status_code, 403)
            with psycopg.connect(self.owner) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM cc_personal.user_profiles WHERE user_id=%s", (ACTORS[3],)).fetchone()[0], 0)
        finally:
            with psycopg.connect(self.owner) as db:
                db.execute("DELETE FROM cc_personal.user_profiles WHERE user_id=%s", (ACTORS[3],))
                db.execute("DELETE FROM cc_security.accounts WHERE user_id=%s", (ACTORS[3],))

    def test_advisory_lease(self):
        with self.assertRaisesRegex(RuntimeError, "simulated"):
            with source_lease(self.dsn, "shared-source") as first:
                self.assertTrue(first)
                with source_lease(self.dsn, "shared-source") as second:
                    self.assertFalse(second)
                with source_lease(self.dsn, "independent-source") as independent:
                    self.assertTrue(independent)
                raise RuntimeError("simulated interruption")
        with source_lease(self.dsn, "shared-source") as recovered:
            self.assertTrue(recovered)
