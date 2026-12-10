"""Regression coverage for private relevance, UKRI snapshots and vacancy evidence."""

import tempfile
import unittest
from pathlib import Path

from career_watchlist import intelligence, reference, relevance, semantic, store
from tests import test_watchlist as workflow

URL = "https://careers.example.org/job/1"


def vacancy(title, **fields):
    """Supply separate listing and detail evidence with exact synthetic excerpts."""
    return {"title": title, "employer": "Example Institute", "last_seen": "2026-12-10",
            **fields, "evidence": {"url": URL, "fields": {
                key: {"excerpt": value, "url": URL + "/detail"} for key, value in {"title": title, **fields}.items()}}}


class CareerTests(unittest.TestCase):
    def test_no_incidental_data_and_missing_preferences(self):
        """Incidental words do not produce a high match, and missing is explicit."""
        preference = {"titles": ["Data Scientist"], "skills": ["Python"]}
        data = relevance.rank(vacancy("Administrator", description="Enter data and schedule meetings."), preference)
        self.assertEqual(data["keyword"], 0)
        self.assertEqual(data["score"], 0)
        self.assertIn("qualification", data["missing_profile"])
        title = relevance.rank(vacancy("Data-SCIENTIST"), preference)
        self.assertEqual(title["score"], 25)
        self.assertEqual(title["category"], "Review recommended")
        self.assertIn("semantic", title["missing_vacancy"])

    def test_configurable_factors_and_explicit_mismatch(self):
        """A listed mandatory requirement differs from a missing requirement."""
        prefs = store.Watchlist(name="Research", preferences={"titles": ["Data Scientist"], "qualifications": ["MSc"]},
                               weights={"title": 35, "semantic": 20, "skills": 20, "qualification": 15, "experience": 5, "location": 5}).normalized()
        scored = relevance.rank(vacancy("Data Scientist", required_qualifications="Doctorate in physics"), prefs)
        self.assertEqual(scored["score"], 35)
        self.assertEqual(scored["factors"]["qualification"]["value"], 0)
        self.assertEqual(scored["factors"]["qualification"]["evidence"]["excerpt"], "Doctorate in physics")
        with self.assertRaises(ValueError):
            store.Watchlist(name="Invalid", weights={"title": 100}).normalized()

    def test_versioned_official_import_verified_ambiguous_and_alias(self):
        """Identification relies on a current official snapshot and reviewed aliases."""
        html = f'<link rel="canonical" href="{reference.SOURCES["hosts"]}"><meta name="govuk:public-updated-at" content="2026-12-01T12:00:00Z">'
        entries = ["Example Institute", "Distinct Place"] + [f"Host Laboratory {n}" for n in range(10)]
        html += '<main><div class="govspeak"><h2 id="approved-research-organisations">Approved</h2><ul>'
        html += "".join(f"<li>{name}</li>" for name in entries) + "</ul></div></main>"
        with tempfile.TemporaryDirectory() as directory, store.connect(Path(directory) / "watchlist.sqlite3") as db:
            self.assertTrue(reference.import_snapshot(db, "hosts", html)["inserted"])
            self.assertFalse(reference.import_snapshot(db, "hosts", html)["inserted"])
            reference.import_snapshot(db, "hosts", html.replace("2026-12-01", "2026-11-01"))
            db.execute("INSERT INTO official_reference_aliases VALUES (?,?,?,?)",
                       ("hosts", "example institute", "research lab", "https://research.example.org/"))
            latest = reference.latest(db)["hosts"]
            self.assertEqual(reference.identity("The Example Institute", latest)["status"], "verified")
            self.assertEqual(reference.identity("Research Lab", latest)["status"], "verified")
            self.assertEqual(reference.identity("Example Institue", latest)["status"], "potential")
            self.assertEqual(reference.identity("Example Institute", latest)["updated"], "2026-12-01")
            with self.assertRaises(ValueError):
                reference.import_snapshot(db, "funders", html)

    def test_sponsorship_scope_conflict_and_reference(self):
        """Keep statements scoped to vacancy evidence, even if hosts are verified."""
        host = {"url": reference.SOURCES["hosts"], "updated": "2026-12-01", "retrieved_at": "today",
                "entries": {"example institute": ["Example Institute"]}, "aliases": {}}
        funder = {**host, "url": reference.SOURCES["funders"], "entries": {"example funder": ["Example Funder"]}}
        versions = {"hosts": host, "funders": funder}
        case = vacancy("KTP Associate", description="This project is funded by the Example Funder. Visa sponsorship is available.",
                       sponsorship="Visa sponsorship is not available for this role.")
        facts = intelligence.assess(case, versions)
        self.assertEqual(facts["sponsorship"], "conflicting")
        self.assertTrue(facts["ktp"])
        self.assertEqual(facts["host"]["status"], "verified")
        self.assertEqual(facts["endorsed_funders"][0]["name"], "Example Funder")
        self.assertEqual(facts["global_talent"], "relevant_pathway_evidence")
        for excerpt in facts["visa_evidence"]:
            self.assertEqual(excerpt["url"], URL + "/detail")
        cases = [("Visa sponsorship is available.", "offered"), ("Visa sponsorship may be available subject to eligibility.", "conditional"),
                 ("We cannot provide Skilled Worker visa sponsorship.", "unavailable"), ("Employers may hold a sponsor licence.", "not_stated"),
                 ("Please contact us about visa sponsorship.", "ambiguous"),
                 ("You must already have the right to work in the UK.", "not_stated")]
        for text, status in cases:
            result = intelligence.assess(vacancy("Research Associate", description=text), versions)
            self.assertEqual(result["sponsorship"], status)
        no_visa = intelligence.assess(vacancy("KTP Associate", sponsor_reference="Employer on licensed sponsor register"), versions)
        self.assertEqual(no_visa["sponsorship"], "not_stated")
        self.assertEqual(no_visa["global_talent"], "insufficient_evidence")
        self.assertEqual(intelligence.assess(vacancy("Self-funded PhD opportunity"), {})["doctoral"], "self_funded")

    def test_semantic_private_stable_key_and_cache(self):
        """Cache by vacancy ID, model and content, and recompute only modified inputs."""
        numbers = [1.0] + [0.0] * 767
        batches = []
        def embed(texts):
            batches.append(texts)
            return [numbers for _ in texts]
        with tempfile.TemporaryDirectory() as directory, store.connect(Path(directory) / "career.sqlite3") as db:
            career = {"titles": ["Data Scientist"]}
            rows = [{"id": 99, **vacancy("Data Scientist", description="Clinical models")}]
            first = semantic.refresh(db, 7, career, rows, embed=embed, identity=lambda _: "local-model")
            second = semantic.refresh(db, 7, career, rows, embed=embed, identity=lambda _: "local-model")
            rows[0]["description"] = "Clinical ML models"
            third = semantic.refresh(db, 7, career, rows, embed=embed, identity=lambda _: "local-model")
            self.assertEqual([first["embedded"], second["embedded"], third["embedded"]], [2,0,1])
            self.assertEqual(len(batches), 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM career_embeddings").fetchone()[0], 2)
            self.assertEqual(semantic.dot_cosine(numbers, numbers), 1)
            self.assertNotIn("Clinical", db.execute("SELECT content_digest FROM career_embeddings LIMIT 1").fetchone()[0])

    def test_structured_private_endpoint_does_not_join_public_catalogue(self):
        """The watchlist endpoint exposes only watchlist vacancies and grounded evidence."""
        work = workflow.WatchlistWorkflow()
        work.setUp()
        self.addCleanup(work.doCleanups)
        path = work.enabled()
        key, _ = work.list_with_employer("Career")
        work.request("POST", path + "/run/collection")
        rows = work.request("GET", f"/lists/{key}/results")["vacancies"]
        self.assertEqual(rows[0]["career_evidence"]["sponsorship"], "unavailable")
        self.assertEqual(work.request("GET", f"/lists/{key}/evidence/ktp")["count"], 1)
        self.assertNotIn("Example Research Lab", work.client.get("/api/analytics").text)
