"""Exercise the local API with temporary profile state and actual reviewed recruitment data."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from local_app.api import create_app
from local_app.services import safe_url
from local_app.workspace import refresh_alerts, workspace
from personalisation.opportunities import list_reviewed_jobs
from personalisation.profiles import save_profile

DEMO = "2027-01-02T10:00:00+05:30"
EXPIRED = "2027-01-07T00:01:00+05:30"
PROFILE = {"display_name": "Fictional Applicant", "date_of_birth": "2001-07-01", "qualifications": [{
    "level": "undergraduate", "degree_type": "B.E.", "specialisation": "Civil Engineering",
    "status": "completed", "completion_date": "2025-07-01", "institution_recognised": True}]}


class LocalAppTests(unittest.TestCase):
    def setUp(self):
        """Isolate profile writes and expose a deterministic mutable application clock."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "profiles.sqlite3"
        self.at = DEMO
        self.app = create_app(profiles=self.path, clock=lambda: self.at, model_enabled=False)
        self.client = TestClient(self.app, base_url="http://localhost")

    def saved_profile(self):
        response = self.client.put("/api/profile", json=PROFILE)
        self.assertEqual(response.status_code, 200)
        self.assertIn("HttpOnly", response.headers["set-cookie"])
        self.assertNotIn("user_id", response.json()["profile"])

    def job(self):
        return next(row for row in self.client.get("/api/jobs?source=tnpsc").json()["jobs"] if row["post_key"] == "3270")

    def test_same_origin_startup_and_actual_analytics(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertIn("default-src 'self'", self.client.get("/").headers["content-security-policy"])
        self.assertEqual(self.client.get("/api/health").json()["status"], "ok")
        data = self.client.get("/api/analytics").json()
        self.assertEqual((len(data["sources"]), data["reviewed_posts"], data["status"]["open"]), (2, 24, 16))
        self.at = EXPIRED
        later = self.client.get("/api/analytics").json()
        self.assertEqual(later["status"]["open"], 0)
        self.assertEqual(later["status"]["closed"], 16)

    def test_filters_reviewed_details_and_archive(self):
        rows = self.client.get("/api/jobs", params={"source":"tnpsc", "status":"open", "q":"3270", "state":"Tamil Nadu"}).json()
        self.assertEqual(rows["count"], 1)
        result = self.client.get("/api/job", params={"id":rows["jobs"][0]["job_id"]}).json()
        self.assertTrue(result["official_notice_url"].startswith("https://"))
        self.assertTrue(any(row["field_code"] == "education" and row["evidence"] for row in result["facts"]))
        self.assertEqual(self.client.get("/api/jobs?source=ssc&status=open").json()["count"],0)
        self.assertTrue(self.client.get("/api/notices?source=ssc&q=combined").json()["documents"])
        self.assertEqual(self.client.get("/api/job?id=not-a-job").status_code, 404)
        self.assertEqual(self.client.get("/api/jobs?status=unsafe").status_code, 422)

    def test_profile_isolation_and_recommendation_output(self):
        self.saved_profile()
        self.assertEqual(self.client.get("/api/profile").json()["profile"]["display_name"], PROFILE["display_name"])
        other = TestClient(self.app, base_url="http://localhost")
        self.assertIsNone(other.get("/api/profile").json()["profile"])
        self.assertEqual(other.get("/api/recommendations").status_code,404)
        self.assertEqual(self.client.put("/api/profile",json={**PROFILE,"display_name":"Updated Fictional"}).status_code,200)
        result = self.client.get("/api/recommendations").json()
        self.assertFalse(result["eligible_open"])
        self.assertEqual(len(result["potentially_eligible_open"]),3)
        assessment = self.client.get("/api/eligibility",params={"id":self.job()["job_id"]}).json()
        self.assertEqual(assessment["eligibility_assessment"],"potentially_eligible")
        self.assertEqual(self.client.put("/api/profile",json={"date_of_birth":"9999-01-01"}).status_code,422)
        self.assertEqual(self.client.delete("/api/profile").status_code,200)
        self.assertIsNone(self.client.get("/api/profile").json()["profile"])

    def test_notifications_dedup_and_tracker_manual_states(self):
        self.saved_profile()
        endpoint = "/api/notifications/refresh"
        first = self.client.post(endpoint,json={}).json()
        self.assertEqual(first["unread"],3)
        self.assertTrue(all(x["kind"] == "reminder" for x in first["notifications"]))
        self.assertEqual(self.client.post(endpoint,json={}).json(),first)
        key = first["notifications"][0]["id"]
        self.assertEqual(self.client.put("/api/notifications/"+key,json={}).status_code,200)
        self.assertEqual(self.client.get("/api/notifications").json()["unread"],2)
        job_id = self.job()["job_id"]
        self.assertEqual(self.client.put("/api/tracker",json={"job_id":job_id,"status":"planning","notes":"Fictional"}).status_code,200)
        self.client.put("/api/tracker",json={"job_id":job_id,"status":"saved","only_if_new":True})
        tracked = self.client.get("/api/tracker").json()["items"][0]
        self.assertEqual((tracked["status"],tracked["job"]["application_status"]),("planning","open"))
        self.at = EXPIRED
        self.assertFalse(self.client.post(endpoint,json={}).json()["notifications"])
        self.assertEqual(self.client.get("/api/tracker").json()["items"][0]["status"],"planning")
        with workspace(self.path) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_synthetic_reviewed_extension_supersedes_old_reminder(self):
        """Use a synthetic changed deadline without editing the persistent recruitment database."""
        identity = save_profile(PROFILE, path=self.path)["user_id"]
        row = next(job for job in list_reviewed_jobs(at=DEMO) if job["post_key"] == "3270")
        match = [{"job_id": row["job_id"], "status": "potentially_eligible"}]
        initial = refresh_alerts(self.path, identity, [row], match, DEMO)
        self.assertEqual({item["kind"] for item in initial["notifications"]}, {"reminder"})
        amended = {**row, "deadline": "2027-01-08T23:59", "deadline_utc": "2027-01-08T18:29:00Z"}
        verified_links = [(row["notification_key"], row["post_key"], "fixture-amendment", row["official_notice_url"])]
        next_state = refresh_alerts(self.path, identity, [amended], match, DEMO, amendments=verified_links)
        self.assertEqual({item["kind"] for item in next_state["notifications"]}, {
            "deadline_extended", "amendment", "reminder"})
        self.assertTrue(all(item["deadline"] == amended["deadline"] for item in next_state["notifications"]))
        self.assertNotIn(initial["notifications"][0]["id"], {item["id"] for item in next_state["notifications"]})

    def test_assistant_modes_and_model_fallback(self):
        self.saved_profile()
        general = self.client.post("/api/chat",json={"question":"How many reviewed recruitment posts exist?","mode":"universal"}).json()
        self.assertIn("24 reviewed posts",general["answer"])
        context = {"job_id":self.job()["job_id"]}
        scoped = self.client.post("/api/chat",json={"question":"What is the deadline for this post?","mode":"job",**context}).json()
        self.assertIn("2027-01-06",scoped["answer"])
        self.assertEqual(scoped["citations"][0]["page"],1)
        personal = self.client.post("/api/chat",json={"question":"Am I eligible for post 3270?","mode":"personalised",**context}).json()
        self.assertIn("potentially eligible",personal["answer"])
        fallback = self.client.post("/api/chat",json={"question":"How many reviewed posts are open?","engine":"agent"}).json()
        self.assertEqual(fallback["execution_mode"],"deterministic_fallback")
        enabled = TestClient(create_app(profiles=self.path, demo_at=DEMO),base_url="http://localhost")
        with patch("local_app.api.run_agent",return_value={"answer":"Observed result","execution_mode":"agentic"}) as run:
            self.assertEqual(enabled.post("/api/chat",json={"question":"Count reviewed jobs","engine":"agent"}).json()["execution_mode"],"agentic")
            run.assert_called_once()

    def test_local_boundary_rejects_unsafe_parameters(self):
        self.assertEqual(self.client.get("/api/health",headers={"Host":"remote.test"}).status_code,400)
        self.assertEqual(self.client.put("/api/profile",json=PROFILE,headers={"Origin":"https://remote.test"}).status_code,403)
        self.assertEqual(self.client.post("/api/chat",json={"question":"Test","profile_id":"arbitrary"}).status_code,422)
        self.assertEqual(self.client.post("/api/chat",data="text").status_code,415)
        for value in ("javascript:alert(1)","data:text/html,example","https://user@localhost/x","//example.test"):
            self.assertIsNone(safe_url(value))
        source = Path("frontend/app.js").read_text()
        self.assertNotIn(".innerHTML",source)
        self.assertNotIn("localStorage",source)
