# Career Compass AI · Portfolio brief

**One line:** A local SSC and TNPSC recruitment assistant with deterministic profile matching, page-cited retrieval and bounded native tool calling.

## Concise project description

Career Compass AI helps users browse reviewed government recruitment, inspect source evidence, compare their profile to published requirements and track application deadlines. The local browser app combines a SQLite recruitment read model, a separate private profile store, a small Chroma index and Ollama. It records uncertain requirements rather than inferring eligibility.

## Technical description

The offline and live adapters share a source contract. Download and processing identity separates source observations from SHA-256-identified PDF contents. Poppler and bounded Tesseract processing preserve per-page evidence. Layout-aware rules and optional Qwen JSON create draft assertions, with manual review promoting selected values into SQLite. The application supports as-of status and amendments, deterministic eligibility and preference ranking. A cited RAG assistant routes exact values to SQL and document questions to retrieval. A native tool loop binds a limited registry to read-only functions, validates arguments and returns grounded partial output or a deterministic fallback when necessary.

## CV bullets by target role

### Data Scientist

- Built deterministic eligibility and preference-ranking logic across reviewed SSC and TNPSC records, matching 48 expected assessments on eight fictional profiles and six posts while preserving unknown outcomes.
- Designed a page-level retrieval evaluation comparing keyword, semantic and hybrid methods. All methods found the expected page in the top five for eight answerable cases; keyword ranked highest on that sample.

### AI/ML Engineer

- Implemented citation-validated local RAG using Qwen 2.5 7B, EmbeddingGemma and a Chroma index of 170 chunks across 82 pages from 12 documents.
- Built a bounded native tool-calling loop with eight validated read-only tools, session-bound profile access and provenance-aware responses. Five of six live evaluation cases completed, including a recommendation-to-deadline workflow.

### Data Engineer

- Implemented two recruitment source adapters, SHA-256 content deduplication, conditional HTTP reuse, page-aware OCR processing and incremental SQLite ingestion with explicit evidence and review history.
- Classified 710 unique contents from 716 preserved SSC PDFs, distinguishing 35 preliminary original-notice candidates from 24 reviewed posts across the active SSC and TNPSC database.

## Research-oriented description

A local study of evidence-preserving eligibility and recruitment retrieval. The evaluation separates publisher-specific extraction coverage, rule correctness on predefined fictional cases, page-level retrieval quality, grounded answer checks and completion of dependent tool calls. Reviewed facts and uncertainty are preserved separately from model predictions. The small reference sets support reproducible case comparisons.

## Demonstration

1. Start the app with `.venv/bin/python -m local_app` and open the dashboard.
2. Filter TNPSC reviewed posts, open a post and expand its source evidence.
3. Save a fictional civil engineering profile. Explain why a match remains potentially eligible.
4. Ask a reviewed statistics question, then use Agent mode for recommendations and the deadline of the first match.
5. Show in-app reminders and a manual tracker update. Use the explicit browser demonstration clock if current application dates have passed.

The stack is Python, SQLite, FastAPI, vanilla JavaScript, ChromaDB, Ollama, Qwen, EmbeddingGemma, Poppler and optional Tesseract. The [evaluation report](docs/FINAL_REPORT.md) records actual measured outcomes. Publication of the code and assets remains a separate manual step.
