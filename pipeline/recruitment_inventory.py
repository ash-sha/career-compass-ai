"""Classify the historical SSC snapshot from its existing canonical text.

The inventory keeps individual observations and reuses one classification per
content hash. These are preliminary labels for selecting a bounded batch.
"""

import argparse
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from .document_classification import classify_document
from .source_registry import load_sources
from .ssc_snapshot import DATA_ROOT, catalogue_rows, collect_snapshot

PAGE_HEADER = re.compile(r"(?m)^={20,}\nPAGE (\d+)\nTEXT SOURCE: [^\n]+\n={20,}\n")


def explicit_document_date(text):
    """Return a labelled notification or planned upload date and its provenance."""
    for label, pattern in (
        ("notification_date", r"Date of Notification[ \t]+(\d{2}[./-]\d{2}[./-]\d{4})"),
        ("stated_upload_date", r"To be uploaded[^\n]{0,180}?\bon[ \t]+(\d{2}[./-]\d{2}[./-]\d{4})"),
    ):
        match = re.search(pattern, text, re.I)
        if match:
            try:
                day = re.sub(r"[./]", "-", match[1])
                return datetime.strptime(day, "%d-%m-%Y").date().isoformat(), label
            except ValueError:
                continue
    return None, None


def classify_snapshot(sources, data_root=DATA_ROOT):
    """Read only the first physical page and keep duplicate listing lineage."""
    notices = catalogue_rows(data_root, "ssc_notice_catalogue.csv", {"notice_id"})
    snapshot = collect_snapshot(sources, [row["notice_id"] for row in notices], data_root)
    classified, observations, unavailable = {}, [], []
    for listing in snapshot["listings"]:
        for document in listing["documents"]:
            sha = document.get("content_sha256")
            relative = document.get("canonical_text_path")
            if not sha or not relative:
                unavailable.append(document["attachment_id"])
                continue
            if sha not in classified:
                path = (data_root.parent / relative).resolve()
                if not path.is_relative_to(data_root / "canonical_text"):
                    raise ValueError("Canonical path outside the preserved snapshot")
                with path.open(encoding="utf-8") as stream:
                    opening = stream.read(24000)
                header = PAGE_HEADER.search(opening)
                next_header = PAGE_HEADER.search(opening, header.end()) if header else None
                page = opening[header.end():next_header.start() if next_header else None] if header else ""
                classified[sha] = classify_document([{"text": page, "pdf_page": 1, "printed_page": None}])
                day, date_basis = explicit_document_date(page)
                classified[sha].update(document_date=day, date_basis=date_basis)
            observations.append({"listing_id": listing["listing_id"], "attachment_id": document["attachment_id"],
                                 "content_sha256": sha, "publication_date": listing["publication_date"],
                                 "document_date": classified[sha]["document_date"], "date_basis": classified[sha]["date_basis"],
                                 "category": classified[sha]["category"]})
    return {"source_key": "ssc", "review_status": "preliminary", "observations": observations,
            "classifications": classified, "unavailable": unavailable,
            "contents_by_category": dict(Counter(item["category"] for item in classified.values())),
            "observations_by_category": dict(Counter(row["category"] for row in observations))}


def main():
    """Print counts and optionally write the replayable inventory outside the source catalogue."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = classify_snapshot(load_sources())
    if args.output:
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(result, file, indent=2)
    print(json.dumps({key: result[key] for key in ("review_status", "contents_by_category",
                                                   "observations_by_category", "unavailable")}, indent=2))


if __name__ == "__main__":
    main()
