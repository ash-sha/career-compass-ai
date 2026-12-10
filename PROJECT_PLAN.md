# Project plan

The supplied master specification and approved stage updates govern this project. Each stage ends with a review and approval checkpoint.

## P0 · Verified local data slice

1. **Stages 0–1** — Audit, restore-tested backup, preserved assets, and active project documentation.
2. **Stage 2** — Trace catalogue rows to original PDFs, canonical pages and OCR. Compare a baseline, a multi-post notification, a revision or corrigendum, and a non-opportunity document. Record examples of ambiguous classifications, page errors, duplicate bytes, source relationships and fields needed by the database.
3. **Stages 3–4** — Approve the data dictionary and SQLite schema from the findings. Register SSC first. Verify source URLs before enabling live collection.
4. **Stages 5–9** — Import a small local SSC sample, reuse page-aware text, extract and validate a few individual posts, and load them transactionally. Query their evidence and deadlines. Verify that a repeat run adds no duplicate records and an amendment affects only the intended facts.

The one-day target is an offline verified slice if evidence review and approvals fit. On day two, verify one amendment chain, add targeted failure and rerun checks, and document actual results.

## P1 · Extend the pipeline

After the local slice passes, add one representative Tamil Nadu source when its access and format are verified. Stage 10 adds per-source cadence and monitoring after manual runs work reliably.

## P2 · Connect product features

Stages 11–17 cover profiles and deterministic eligibility, recommendation ranking, three-mode cited RAG, bounded agent tools when justified, existing frontend integration, in-app alerts and evaluation. Keep tests alongside implemented functionality. Geographic and alert-channel expansion follow the initial product scope.
