# Career Compass AI

Career Compass AI is a local assistant for exploring reviewed SSC and TNPSC recruitment. It connects application windows, eligibility conditions and changes in official notices to source-page evidence. Users can browse roles, save a private profile and track applications from one dashboard.

Government recruitment details often span listings, long PDFs and later addenda. Finding a relevant role is only the first step. The app keeps the underlying evidence visible when it checks a requirement, ranks a match or answers a question.

![Career Compass AI desktop dashboard with reviewed counts and a labelled demonstration clock](docs/screenshots/dashboard.png)

The screenshot uses the demonstration clock to show the verified TNPSC application window. [Mobile view](docs/screenshots/mobile.png) · [Notification view](docs/screenshots/notifications.png)

## Run locally

Use Python 3.14 and an approved local recruitment database. The small SQLite-only setup was verified in a fresh virtual environment without the historical corpus or a vector index. The full document and model workflow requires the optional tools and approved artifacts in the [installation guide](docs/INSTALLATION.md).

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
# Place the approved local recruitment database at data/recruitment.sqlite3.
.venv/bin/python -m local_app
```

Open [the local app](http://127.0.0.1:8000/). Browse **Explore opportunities** by issuer or status, open a post to inspect its evidence, then save a fictional profile to try matching. Ask “How many reviewed posts exist?” for a structured answer. With Ollama running, try Agent mode with “Find my open matches and check the deadline for the top returned post.”

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -q
```

The full suite uses the approved local corpus and reviewed artifacts. A source-only tree can run a database-only smoke check after receiving the approved SQLite copy. See [installation and testing](docs/INSTALLATION.md).

## Authenticated PostgreSQL staging

Stage 26 adds an isolated multi-user mode alongside the trusted SQLite workflow. See the [migration, access controls and test instructions](docs/STAGE_26_DATABASE_SECURITY.md).

## Personal Career Watchlist

Version 0.2 adds a private local workspace for your own employer list. Use **Career Watchlist** in the sidebar to register official careers URLs or import a CSV/JSON list, preview and approve static HTML sources, and browse evidence-backed matches. The government dashboard retains the separate v0.1 reviewed data and eligibility workflow. [Watchlist guide](docs/CAREER_WATCHLIST.md) · [Live employer pilot](docs/STAGE_22_LIVE_PILOT.md) · [Local monitoring and daily notifications](docs/STAGE_25_MONITORING.md)

## How it works

```mermaid
flowchart LR
    S[SSC and TNPSC] --> P[Bounded collection and document processing]
    P --> Q[Validated drafts and explicit review]
    Q --> D[(Reviewed recruitment SQLite)]
    Q --> V[(Page-cited Chroma index)]
    D --> E[Eligibility and recommendations]
    D --> A[Assistant and read-only agent]
    V --> A
    E --> B[Local FastAPI]
    A --> B
    B --> F[Vanilla JavaScript dashboard]
```

- **Data engineering.** A registry selects the SSC or TNPSC adapter. Content hashes identify reused PDFs while separate observation rows retain provenance. Poppler extracts embedded text and Tesseract can handle selected scan pages. Page-aware processing feeds deterministic extraction and optional local LLM extraction. Drafts, citations and reviewed selections remain distinct.
- **Reviewed recruitment database.** SQLite records sources, PDF observations, notices, posts, facts and evidence. Explicit selections resolve current and historical values. Amendments can supersede a value while preserving the original and its evidence.
- **Eligibility and recommendations.** Python checks reviewed requirements against the private profile. Unresolved conditions can produce a potentially eligible or insufficient-information result. Preference scores rank eligible and potentially eligible open posts in separate groups.
- **RAG and tool calling.** Reviewed facts use read-only SQLite. Keyword, semantic and hybrid search retrieve selected document passages. Local Qwen can return page-validated quotations or choose read-only tools through a bounded Python loop. The deterministic assistant handles structured questions and provides fallback.
- **Local workflow.** The FastAPI server and browser share one local origin. The UI offers reviewed analytics, saved applications, and in-app deadline reminders that refresh on user interaction.

The stack uses Python, FastAPI, Uvicorn, SQLite, ChromaDB, Ollama, Qwen 2.5 7B, EmbeddingGemma, Poppler, optional Tesseract and vanilla HTML, CSS and JavaScript.

## Measured scope

The reviewed dataset covers **2 sources, 5 notices and 24 individual posts**. A separate archive contains **716 SSC PDFs**, with **710 distinct contents** and **35 preliminary original-notice candidates**. The active index has **170 chunks across 82 pages from 12 documents**.

The bounded evaluations measured 17 correct SSC extraction matches out of 18 attempts and 34 correct TNPSC matches out of 42 attempts. All 48 expected eligibility assessments matched on eight fictional profiles across six reviewed posts. Each retrieval method found the expected page in all eight answerable top-five cases. Keyword had the highest reciprocal rank in that sample. The answer fixture matched all 12 expected checks, including two real local-model answers. The live agent completed five of six cases. See the [final evaluation](docs/FINAL_REPORT.md) for denominators, missing values and the partial agent case.

## Repository guide

- `pipeline/` contains source adapters, collection, processing, extraction and review ingestion.
- `database/` contains the SQLite schema and read models.
- `personalisation/` contains profile storage, eligibility and ranking.
- `assistant_rag/` contains indexing, retrieval, the cited assistant and the agent loop.
- `local_app/` and `frontend/` contain the local API, dashboard and personal workspace.
- `tests/` and `exploration/` contain regressions and reviewed fixtures.
- `archive/` and the four original notebooks preserve earlier implementations. Private datasets, indexes and backups remain outside the intended source distribution.

Read the [architecture](ARCHITECTURE.md), [guided code walkthrough](PROJECT_WALKTHROUGH.md), [interview preparation](INTERVIEW_PREPARATION.md) or [portfolio brief](PORTFOLIO.md).

## Boundaries and data sources

The reviewed sample is incomplete. Reservation and other conditions still leave uncertainty, Group IV has an unresolved deadline discrepancy, and the vector index covers selected pages. Both collection sources are manual-only. The app evaluates deadlines as of the request time. It does not submit applications or send external notifications.

Profiles are stored locally and kept outside the model context. Local cookie bindings are intended for one trusted computer. Treat eligibility explanations as guidance for reviewing the original notice. Publication of notices, excerpts or derived artifacts needs a separate rights review. [SSC Notice Board](https://ssc.gov.in/home/notice-board) · [TNPSC Notifications](https://www.tnpsc.gov.in/English/Notification1.aspx) · [Publication readiness](docs/PUBLICATION_READINESS.md)

The [project roadmap](docs/ROADMAP.md) covers scope beyond v0.1. The [production roadmap](PRODUCTION_ROADMAP.md) assesses readiness, infrastructure, security, costs and release gates for an independent public recruitment platform. Its deployment plan is pending approval.
