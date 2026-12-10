"""Offline tests using synthetic HTML shaped like the TNPSC notification table."""

from pathlib import Path
import unittest

from pipeline.adapter_contract import validate_adapter_result
from pipeline.source_registry import load_sources
from pipeline.tnpsc_live import parse_tnpsc_html

URL = "https://www.tnpsc.gov.in/English/Notification1.aspx"
NOW = "2026-12-09T12:00:00+00:00"
ROW = """<tr><td>1</td><td>91/2099</td><td>
<a href="../Document/English/example.pdf">Example Examination</a>
<a href="../Document/Tamil/example.pdf">Tamil</a>
<a href="../Document/Tamil/example.pdf">Tamil again</a>
<a href="http://tnpscexams.in">APPLY ONLINE</a>
<ul><li><a href="../Document/English/addendum.pdf">Addendum (91A/2099)</a></li>
<li><a href="../Document/English/corrigendum.pdf">Corrigendum</a></li></ul>
</td><td>08/12/2099</td><td></td><td></td></tr>"""


def parse(rows):
    """Wrap synthetic rows in the same named table as the official listing."""
    return parse_tnpsc_html(f'<table id="noti_table"><tbody>{rows}</tbody></table>', URL, NOW, 3)


class TnpscAdapterTests(unittest.TestCase):
    def test_synthetic_relationships_and_duplicates(self):
        result = parse(ROW + ROW)
        validate_adapter_result(result, load_sources())
        self.assertEqual(result["skipped_listings"], 1)
        listing, = result["listings"]
        self.assertEqual(listing["listing_id"], "tnpsc:91/2099")
        self.assertEqual(listing["application_urls"], ["http://tnpscexams.in"])
        self.assertIsNone(listing["publication_date"])
        self.assertEqual(listing["metadata"]["registration_from"], "2099-12-08")
        self.assertIsNone(listing["metadata"]["registration_to"])
        english, tamil, addendum, corrigendum = [row["metadata"] for row in listing["documents"]]
        self.assertEqual((english["language"], tamil["language"]), ("en", "ta"))
        self.assertEqual(english["language_group"], tamil["language_group"])
        self.assertEqual(addendum["attachment_reference"], "91A/2099")
        self.assertIsNone(addendum["language_group"])
        self.assertEqual(corrigendum["role"], "corrigendum")
        self.assertEqual(corrigendum["parent_listing_id"], listing["listing_id"])

    def test_unknown_structure_and_missing_reference(self):
        self.assertEqual(parse_tnpsc_html("<p>Changed site</p>", URL, NOW, 1)["status"], "failed")
        self.assertEqual(parse("<tr><td>unexpected</td></tr>" + ROW)["status"], "partial")
        listing, = parse(ROW.replace("<td>91/2099</td>", "<td></td>"))["listings"]
        self.assertTrue(listing["listing_id"].startswith("tnpsc:url:"))
        self.assertIsNone(listing["metadata"]["notification_number"])

    def test_private_official_excerpt(self):
        path = Path("data/collection/fixtures/tnpsc-official-2026-12-09.html")
        if not path.is_file():
            self.skipTest("Optional private excerpt of the official listing is unavailable")
        result = parse_tnpsc_html(path.read_text(), URL, NOW, 2)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual([row["listing_id"] for row in result["listings"]],
                         ["tnpsc:14/2026", "tnpsc:11/2026"])
        self.assertEqual([len(row["documents"]) for row in result["listings"]], [1, 3])


class SharedTnpscPipelineTests(unittest.TestCase):
    def test_mock_live_review_and_offline_replay(self):
        """Exercise two language observations, an amendment and explicit reviewed facts."""
        import json
        import tempfile
        from contextlib import closing

        from database.query_recruitment import query
        from database.recruitment_store import connect
        from pipeline.import_review import import_review
        from pipeline.run_pipeline import execute_source
        from test_collection import Response, api_page, notice, scripted_opener
        from test_document_processing import tiny_pdf

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            db_path = data / "recruitment.sqlite3"
            sources = load_sources()
            pdf = root / "notice.pdf"
            tiny_pdf(pdf, heading="TAMIL NADU PUBLIC SERVICE COMMISSION", lines=[
                "Assistant Examiner 789", "Notification No. 91/2099", "Advertisement No.123",
                "Applications are invited only through online mode for direct recruitment.",
                "Date of commencement of receiving application 08.12.2099",
                "Last date and time for submission of online application 22.12.2099 11:59 PM",
            ])
            baseline = pdf.read_bytes()
            tiny_pdf(pdf, heading="Addendum", lines=["The following para. is included in Notification No.91/2099."])
            amendment = pdf.read_bytes()
            tiny_pdf(pdf, heading="Tamil version placeholder", lines=["Tamil review handling"])
            tamil = pdf.read_bytes()
            options = {"root": data / "pipeline", "data_root": data, "database": db_path,
                       "limits": {"max_listings": 2, "max_documents": 3}}
            ssc_opener, _ = scripted_opener(api_page([notice("ssc-fixture", "uploads/test.pdf")]), Response(baseline))
            execute_source(sources["ssc"], mode="live", opener=ssc_opener, **options)
            opener, requests = scripted_opener(
                Response(f'<table id="noti_table">{ROW}</table>'.encode(), media_type="text/html"),
                Response(baseline), Response(tamil), Response(amendment),
            )
            run = execute_source(sources["tnpsc"], mode="live", opener=opener, **options)
            self.assertEqual(run["collection_status"], "succeeded")
            self.assertEqual(len(requests), 4)
            self.assertEqual(run["counts"]["new_document_contents"], 2)  # The SSC fixture shared one hash.
            manifests = [json.loads(Path(run["stages"][stage]).read_text())
                         for stage in ("collection", "processing")]
            first = manifests[1]["documents"][0]
            review = {"originals": [{**{field: first[field] for field in (
                "listing_id", "attachment_id", "content_sha256"
            )}, "issued_on": "2099-12-08", "claims": [
                {"field": "title", "value": "Assistant Examiner", "post_code": "789",
                 "pdf_page": 1, "excerpt": "Assistant Examiner 789"},
            ]}]}
            for _ in range(2):
                import_review(db_path, *manifests, review, data_root=data)
            replay = execute_source(sources["tnpsc"], mode="offline",
                                    collection_manifest=run["stages"]["collection"], **options)
            self.assertEqual(replay["database_writes"]["fact_selections"], 0)
            self.assertEqual(replay["database_writes"]["fact_evidence"], 0)
            with closing(connect(db_path)) as db:
                self.assertEqual({row["source_key"] for row in query(db, "organisations")}, {"ssc", "tnpsc"})
                self.assertEqual(len(query(db, "notifications", government_type="state")), 1)
                self.assertEqual(len(query(db, "posts", source="tnpsc")), 1)
                self.assertEqual(query(db, "posts", source="ssc"), [])
                self.assertEqual(db.execute("SELECT count(*) FROM fact_selections").fetchone()[0], 1)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            warnings = manifests[1]["documents"][1]["classification"]["warnings"]
            self.assertIn("tamil_document_review_required", warnings)
