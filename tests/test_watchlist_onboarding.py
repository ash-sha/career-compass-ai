"""Test deterministic onboarding, pagination evidence and approval without employer traffic."""

import unittest

from career_watchlist import adapter, expanded, fetch, store
from tests import test_watchlist as workflow
from tests.test_watchlist import CONFIG
from tests.watchlist_demo import CARDS, PAGED, fixture_fetch


def configuration(**changes):
    """A reusable test configuration for the synthetic page pair."""
    return adapter.Selectors.model_validate({"rows": ".job-card", "title": "h2", "detail": "a",
                                            "max_pages": 3, **changes})


class PaginationTests(unittest.TestCase):
    def test_paginated_complete_with_overlap_and_detail_priority(self):
        """A repeated row on a different page is counted once."""
        config = configuration(max_details=1, prioritize_details=True,
                               detail_fields={"required_qualifications": ".essential",
                                              "preferred_qualifications": ".preferred"})
        result = expanded.run(fixture_fetch(PAGED), config, fixture_fetch, fixture_fetch,
                              detail_priority=lambda job: int("Clinical" in job["title"]))
        self.assertEqual((result["pages_requested"], result["pages"], result["unique_vacancies"]), (2, 2, 3))
        self.assertEqual((result["listings_observed"], result["duplicate_listings"]), (4, 1))
        self.assertEqual(result["status"], "succeeded")
        self.assertFalse(result["pagination_remaining"])
        first = result["vacancies"][0]
        self.assertIn("Python", first["required_qualifications"])
        self.assertIn("research partners", first["preferred_qualifications"])
        self.assertIn("/details/1", first["evidence"]["fields"]["required_qualifications"]["url"])

    def test_content_repeat_and_limited_pages_remain_partial(self):
        """A distinct requested URL can still return the same vacancy page."""
        first = fixture_fetch(PAGED)
        def replay(target):
            return fetch.Page(target, 200, "text/html", first.text)
        result = expanded.run(first, configuration(), replay, fixture_fetch)
        self.assertEqual((result["pages_requested"], result["pages"]), (2, 1))
        self.assertEqual(result["status"], "partial")
        self.assertIn("repeated", result["message"])
        one = expanded.run(first, configuration(max_pages=1), replay, fixture_fetch)
        self.assertEqual(one["pages_requested"], 1)
        self.assertTrue(one["pagination_remaining"])

    def test_documented_cursor_and_invalid_or_repeated_tokens(self):
        """Validate token syntax and terminate when continuation repeats across URLs."""
        html = '<article class="job-card"><h2>Research Assistant</h2><a href="/a">View</a></article>'
        control = '<button id="next" data-next-cursor="{}">Next</button>'
        config = configuration(pagination_mode="cursor", pagination_parameter="after",
                               pagination_attribute="data-next-cursor", fields={"pagination": "#next"})
        first = fetch.Page(PAGED, 200, "text/html", html + control.format("next_12"))
        requests = []
        def repeat(url):
            requests.append(url)
            redirected = PAGED + "/other"
            return fetch.Page(redirected, 200, "text/html", html.replace("/a", "/b") + control.format("next_12"))
        result = expanded.run(first, config, repeat, fixture_fetch)
        self.assertEqual(requests, [PAGED + "?after=next_12"])
        self.assertIn("continuation token", result["message"])
        bad = fetch.Page(PAGED, 200, "text/html", html + control.format("https://other.example/x"))
        rejected = expanded.run(bad, config, repeat, fixture_fetch)
        self.assertEqual(rejected["pages_requested"], 1)
        self.assertEqual(rejected["status"], "partial")

    def test_linked_platform_is_evidence_without_collection_approval(self):
        """A link from the employer landing page supplies a lead for human review."""
        landing = fetch.Page("https://employer.example.org/careers", 200, "text/html",
            '<a href="https://example.fa.oraclecloud.com/hcmUI/CandidateExperience/">Recruitment portal</a>')
        result = adapter.inspect(landing)
        self.assertIsNone(result["platform"])
        self.assertEqual(result["linked_platforms"][0]["platform"], "Oracle Cloud HCM")
        self.assertFalse(result["linked_platforms"][0]["approved"])
        self.assertIsNone(result["suggested_adapter"])

    def test_title_alias_retains_grounded_reason(self):
        """Aliases belong to explicitly selected targets and preserve skill evidence."""
        preferences = store.Watchlist(name="Research", preferences={"titles": ["Data Scientist"], "skills": ["Python"]},
                                      title_aliases={"Data Scientist": ["Clinical Data Architect"]}).normalized()
        score, reasons = store.match({"title": "Clinical Data Architect", "description": "Python"}, preferences)
        self.assertGreater(score, 7)
        self.assertIn("Configured title alias: Data Scientist", reasons)
        self.assertIn("Skill evidence: Python", reasons)


class ApprovalTests(unittest.TestCase):
    def test_candidate_preview_preserves_approved_revision_and_rejects_external_origin(self):
        """Preview output is review evidence, with no authority to activate it."""
        work = workflow.WatchlistWorkflow()
        work.setUp()
        self.addCleanup(work.doCleanups)
        path = work.enabled()
        draft = {**CONFIG, "listing_url": "https://new.example.org/other"}
        work.request("POST", path + "/preview-candidate", draft, status=422)
        report = work.request("POST", path + "/preview-candidate", {**CONFIG, "max_details": 1})
        self.assertTrue(report["ready_for_approval"])
        state = work.request("GET")["sources"][0]
        self.assertEqual((state["revision"], state["state"]), (1, "enabled"))
        work.request("PUT", path + "/config", {**CONFIG, "rows": ".missing"})
        failure = work.request("POST", path + "/run/preview")
        self.assertFalse(failure["ready_for_approval"])
        work.request("POST", path + "/state/approve", status=422)
        restored = work.request("POST", path + "/state/restore")
        self.assertEqual(restored, {"state": "approved", "revision": 1})
        work.request("POST", path + "/state/enable")
        self.assertEqual(work.request("GET")["sources"][0]["state"], "enabled")
