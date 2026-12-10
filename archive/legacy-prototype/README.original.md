# Career Compass AI

Career Compass is a government recruitment intelligence platform in development. Its goal is to bring official opportunities from UPSC, SSC, central ministries, and state agencies into one place, then help a candidate discover relevant roles, understand evidence-backed eligibility, track deadlines, and prepare application documents. The current data prototype starts with SSC; it is not the product's full source scope.

## Product architecture

- **Source ingestion:** agency connectors collect official notice metadata and PDFs. Each record keeps source URL, publication date, document ID, and ingestion history.
- **Document intelligence:** PyMuPDF extracts embedded PDF text; Tesseract OCR handles scanned pages. Canonical text remains page-aware.
- **Opportunity extraction and review:** LLM-assisted classification/extraction creates drafts. Human review attaches exact quotes, page numbers, and official URLs before any eligibility record is published.
- **Eligibility:** deterministic Python rules compare reviewed notice criteria with a candidate profile. Missing or stale evidence returns `needs_review`; an LLM does not make the eligibility decision.
- **RAG assistant:** Ollama embeddings, Chroma vector retrieval, and an Ollama chat model answer questions from retrieved notice passages with page and source references.
- **Web application:** FastAPI serves the browser UI and API; the current frontend is HTML, CSS, and vanilla JavaScript.
- **Agent workflow:** a bounded tool-calling agent can search notices, retrieve cited passages, list reviewed roles, and use the deterministic eligibility checker when profile consent is provided.
- **Future layers:** retrieval/citation evaluations, versioned traces and monitoring, account-backed profiles, alerts, and more central/state connectors.

## Current implementation

The repository contains the SSC source notebooks and local corpus, a FastAPI API, an SSC notice archive/search UI, a RAG assistant, a bounded tool-calling agent, and a deterministic eligibility engine. The agent has a fixed allowlist and hard step/call limits. The matching API only reads human-reviewed records from `data/verified_opportunities.json`. There is no reviewed opportunity record in the repository by default, so the app will not fabricate a profile match. The CSV classification output is a draft source for review, not eligibility truth.

The RAG notebook is also a study guide with cell-by-cell explanations and interview practice. Read it before changing the retrieval code.

## Local setup

The `data/` directory and Chroma index are ignored by Git. Generate them by running the SSC data pipeline and RAG notebook on a machine with the required local models available.

1. Create and activate a Python environment; install API packages:

   ```bash
   python -m pip install -r requirements.txt
   ```

2. Start Ollama and make sure the embedding and chat model names in `RAG_SSC.ipynb` are installed.

3. Load local configuration:

   ```bash
   cp .env.example .env
   set -a && source .env && set +a
   ```

   `.env` is ignored by Git. Do not put secrets in `.env.example`.

4. Start the API from the repository root:

   ```bash
   uvicorn backend.main:app --reload --port 8000
   ```

5. Serve the frontend in another terminal:

   ```bash
   python -m http.server 5500 --directory frontend
   ```

6. Open `http://127.0.0.1:5500`. API routes include `/api/health`, `/api/notices`, `/api/opportunities`, `/api/matches`, `/api/ask`, and `/api/agent/ask`.

## Opportunity review workflow

Create a draft queue from the current SSC classification output:

```bash
python -m backend.build_review_queue
```

This writes `data/opportunity_review_queue.json`. Verify each recruitment notice against its official PDF, then add a structured record to `data/verified_opportunities.json`. Each eligibility criterion, application status, and deadline must include a source URL, page where available, supporting quote, and review date. Only records marked `publication_status: "reviewed"` are exposed to matching.

The input shape is defined by `OpportunityRules` and `RuleEvidence` in `backend/eligibility.py`. Age is evaluated on the notice's stated reference date. If the profile has no date of birth and its entered age date does not match that reference date, the matcher returns `needs_review` rather than guessing.

## Privacy and launch limits

- Candidate details remain in browser storage. If matching consent is enabled, the browser sends only age or optional date of birth, category, education, discipline, and state for a one-time match/agent request; the API does not persist or log the profile body.
- The source archive currently covers SSC only. UPSC, central ministries, Tamil Nadu, and other state connectors still need implementation.
- The public API is not ready to expose to the internet. Before deployment, provide durable index/catalogue storage, an accessible model endpoint, HTTPS, rate limiting, monitoring, user deletion controls, and a disable/rollback mechanism.
- Notice dates and application status can change. The app only displays `open` when status evidence is verified and recently checked; otherwise it downgrades status to `unknown`. Users should confirm important details on the official notice.
- Deadline alerts, evaluation automation, user accounts, additional agency connectors, and fine-tuning are not yet implemented. They are separate milestones, not implied by the current prototype.
