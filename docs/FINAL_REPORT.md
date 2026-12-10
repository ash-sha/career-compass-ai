# Career Compass AI v0.1 final evaluation

Stage 19 completed the local MVP verification and documentation on 10 December 2026. The app supports evidence-backed recruitment browsing, deterministic profile assessments, preference ranking, a tracker, in-app reminders and a bounded local assistant. Its public deployment proposal is in the [production roadmap](../PRODUCTION_ROADMAP.md).

## Data and pipeline

- **Historical SSC archive.** 716 PDFs, 710 distinct contents and 717 historical observations. Classification identified 35 preliminary original-notice candidates for review. These counts describe the archive, separately from the reviewed product catalog.
- **Active SQLite sample.** Two sources, five reviewed notices, 24 individual posts, 20 distinct document contents, 31 source attachments and 29 listing observations. There are 267 assertions and 145 fact selections, of which 142 are verified. Four amendment relationships are verified. Six TNPSC posts have reviewed baseline inputs for eligibility.
- **Collection evidence.** Historical bounded live SSC collection acquired one document and subsequently reused it after HTTP 304. Historical bounded live TNPSC collection acquired four documents from two listings. Stage 19 ran TNPSC replay twice on a temporary copy using the saved manifest. The first replay added seven unverified drafts and their evidence. The second wrote zero rows and reused three processing results and three extraction results. Both runs reported partial coverage because the OCR budget was zero and ten Group IV scan pages needed OCR. Replay manifest counters describe the earlier acquisition. Neither replay fetched new PDFs. The scheduler dry run found no sources due because both remain manual-only.
- **Persistence.** SQLite integrity and foreign-key checks passed on the approved database and replay copy. The approved database's SHA-256 matched the Stage 17 baseline. All 3,737 protected assets matched the Stage 1 manifest, including the original notebooks and corpus files. The three intentionally edited frontend files are accounted for separately. Schema validation also confirmed the historical CGL 7→6 amendment and the B15 uncertain result.
- **Extraction evaluation.** SSC matched 17 of 18 attempted values, with one missing and 35 of 53 references outside the attempted scope. TNPSC matched 34 of 42 attempts, with eight missing and 52 of 94 references outside scope. Two model proposals were rejected by validation. The attempt denominators describe selected extraction coverage.

## Eligibility, retrieval and assistant

- **Eligibility.** All 48 expected outcomes matched for eight fictional profiles across six reviewed TNPSC posts. Ten were potentially eligible, six were ineligible and 32 had insufficient information. The fixture yielded zero definitive eligible results.
- **Recommendations.** The tested fixture preserves deterministic eligibility grouping and preference scoring. At the browser fixture date, the catalog showed 16 open posts and eight unknown-status posts. The appointed clock made the result reproducible.
- **Retrieval.** The local index contains 170 chunks across 82 pages from 12 documents. On eight answerable fixtures, keyword, semantic and hybrid each achieved top-five hit rate and recall of 1.00 and precision of 0.20 under the single-target-page labeling. Reciprocal rank was 0.9375 keyword, 0.775 semantic and 0.9167 hybrid. One additional negative case checked insufficient evidence. Keyword remains the default because it ranked evidence highest and retrieved it fastest in this identifier-heavy sample. Performance on new notices remains open.
- **Answers.** Twelve expected checks matched. Two used actual locally generated Qwen answers with citation validation. Ten exercised deterministic paths. The result measures these fixture cases.
- **Agent.** Five of six real local-model cases completed as expected. The partial comparison found both expected records but made extra or malformed calls before returning a partial result. The six runs used 15 model calls, ten successful tool calls and two rejected selections, with mean elapsed time 13.7 seconds. One successful case used a recommendation result to query a post-specific deadline.

## Local application verification

- **Automated checks.** All 94 Python tests passed, as did the frontend JavaScript syntax check and Git whitespace check. Tests cover fixed-clock behavior, failure cases and deterministic or simulated inputs alongside the separately identified live checks.
- **User journey.** Actual Chrome exercised desktop and 390 px mobile layouts, profile persistence, filters, detail and source navigation, recommendations, tracker, notifications and the native local agent. The dependent recommendations-to-deadline trace executed. There were zero unexpected runtime errors or failed API requests. Deliberately blocking the backend produced the expected visible error state. The browser used a temporary fictional profile and the fixed clock 2 January 2027 IST. Source navigation confirmed the open request.
- **Installation.** A newly created Python 3.14 environment installed the pinned core dependencies and served the application with the approved SQLite copy. It returned analytics for 24 posts, an empty unavailable archive and deterministic assistant output with the model disabled. This smoke check covered the minimal installation. Full artifact reconstruction in a fresh environment remains unverified. The [installation guide](INSTALLATION.md) documents the extra inputs.

[Dashboard](screenshots/dashboard.png) · [Mobile layout](screenshots/mobile.png) · [Notifications](screenshots/notifications.png)

## Release boundaries

The evaluated system is suitable for a trusted person's local demo. Group IV carries an unresolved deadline discrepancy. Many age relaxations, reservation, equivalence and other eligibility clauses remain unreviewed or underspecified. Coverage remains bounded to the confirmed sources and reviewed sample. The local server, private artifacts and existing Git metadata must remain private pending the separate publication and public-deployment gates. See [publication readiness](PUBLICATION_READINESS.md) and the [production roadmap](../PRODUCTION_ROADMAP.md).

## Demonstration and learning order

Start the local app with `.venv/bin/python -m local_app`. Run the full local test suite with `.venv/bin/python -m unittest discover -s tests -q` from the workspace with approved artifacts available. Study the [architecture](../ARCHITECTURE.md), follow the [walkthrough](../PROJECT_WALKTHROUGH.md), then use the [learning notes](../LEARNING_NOTES.md) and [interview questions](../INTERVIEW_PREPARATION.md) to explain design choices. [Portfolio and CV copy](../PORTFOLIO.md)

Local browsing, tracking, in-app reminders, profile matching and the bounded assistant are implemented. OCR, extraction, eligibility assessment and citation retrieval operate within the measured coverage. Automated applications, external messaging, registered multi-user access and unattended source scheduling are outside the completed local release.
