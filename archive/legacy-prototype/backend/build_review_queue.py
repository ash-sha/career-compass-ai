"""Create draft opportunity records for human review from SSC classifications.

Run from the repository root with:
    python -m backend.build_review_queue

This tool never publishes records. LLM classification output can be noisy, so
every draft retains its source and is marked for verification.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
CLASSIFICATION_FILE = DATA_DIR / "ssc_llm_document_classification.csv"
OUTPUT_FILE = DATA_DIR / "opportunity_review_queue.json"
OFFICIAL_NOTICE_BOARD = "https://ssc.gov.in/home/notice-board"


def build_draft_queue() -> list[dict[str, object]]:
    """Convert likely recruitment-baseline classifications into review drafts."""
    if not CLASSIFICATION_FILE.exists():
        raise FileNotFoundError(
            f"Classification catalogue not found: {CLASSIFICATION_FILE}"
        )

    drafts: list[dict[str, object]] = []
    with CLASSIFICATION_FILE.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            if row.get("document_type") != "recruitment_notification":
                continue
            if row.get("is_recruitment_baseline", "").casefold() != "true":
                continue

            drafts.append({
                "opportunity_id": row.get("attachment_id", ""),
                "title": row.get("headline", ""),
                "organisation": row.get("source") or "SSC",
                "official_notice_url": row.get("pdf_url") or OFFICIAL_NOTICE_BOARD,
                "notice_date": row.get("official_notice_created_at", ""),
                "recruitment_year": row.get("recruitment_year") or None,
                "exam_families": [
                    item.strip()
                    for item in row.get("exam_families", "").split(",")
                    if item.strip()
                ],
                "classification": {
                    "model": row.get("model_name", ""),
                    "confidence": row.get("confidence", ""),
                    "needs_human_review": row.get("needs_human_review", "true"),
                    "evidence_page": row.get("evidence_page") or None,
                    "evidence_quote": row.get("evidence_quote", ""),
                    "evidence_verified": row.get("evidence_verified", "false"),
                },
                "eligibility_rules": {},
                "application_status": "unknown",
                "publication_status": "draft",
                "review_instructions": (
                    "Confirm this is an active recruitment-baseline notice. Extract each "
                    "eligibility rule and deadline with an exact source quote, page, URL, "
                    "and review date before adding it to verified_opportunities.json."
                ),
            })

    return drafts


def main() -> None:
    drafts = build_draft_queue()
    OUTPUT_FILE.write_text(
        json.dumps(drafts, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Created {len(drafts)} draft records for human review: {OUTPUT_FILE}")
    print("Draft records are not returned by public opportunity-matching routes.")


if __name__ == "__main__":
    main()
