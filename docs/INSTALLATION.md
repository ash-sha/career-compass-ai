# Installation and reproducibility

## Core app

1. Obtain the approved source tree from the project owner. The current local Git history and data are subject to the [publication review](PUBLICATION_READINESS.md).
2. Install Python 3.14, create the environment and install the pinned core packages.

   ```sh
   python3.14 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```

3. Create `data/` and place an approved copy of `recruitment.sqlite3` there. The current reviewed sample is about 588 KiB on disk. Keep it local. A database with only the schema provides an empty reviewed catalogue.

   ```sh
   mkdir -p data
   # Optional empty database for interface checks.
   .venv/bin/python -c 'from database.recruitment_store import connect; connect("data/recruitment.sqlite3", initialize=True).close()'
   ```

4. Run the app and open [the loopback interface](http://127.0.0.1:8000/).

   ```sh
   .venv/bin/python -m local_app
   ```

The profile store initialises when the first profile is saved. Set `COMPASS_PROFILES` to use a separate private database, and set `COMPASS_NO_MODEL=1` to use structured answers and a labelled fallback without Ollama. Source registration lives in `pipeline/sources.json`. The application binds to loopback. Do not forward its port.

## Document processing and AI

- Install optional retrieval and test packages with `.venv/bin/python -m pip install -r requirements-dev.txt`. ChromaDB supports document search. The HTTP test client is used by the integration suite. Websocket-client and an installed Chrome browser drive the browser checks.
- Install Poppler for `pdfinfo`, `pdftotext`, `pdfimages` and rasterisation. Install Tesseract and the configured language data if you will run OCR. The verified workstation used Python 3.14.7, SQLite 3.53.4, Poppler 25.03.0 and Tesseract 5.5.4. Passing an OCR budget of zero reuses any validated prior derivatives and leaves new OCR-needed pages pending.
- Start the installed local Ollama service. Check the models with `ollama list`. If absent, obtain `qwen2.5:7b` and `embeddinggemma` under their terms. The project uses Qwen for generation and native tool selection and EmbeddingGemma for 768-dimensional vectors. The index checks the installed embedding digest before reuse.
- Obtain the approved PDFs and the validated page artifacts referred to by the reviewed database for the 12-document search sample, or use an approved copy of `data/assistant_index/`. Approved document/index artifacts must be supplied privately and remain within the source and model terms. A source-only checkout cannot reconstruct the reviewed sample solely from its schema. Some saved processing paths are absolute; moved artifacts need regenerated manifests or an established matching workspace layout.
- Build the bounded index with `.venv/bin/python -m assistant_rag.index --documents 12 --pages 12`. Omit this step for the tested database-only demo. The full historical archive is optional for local browsing; it is required for historical classification and the full corpus-dependent suite.

## Verification commands

```sh
.venv/bin/python -m unittest discover -s tests -q
.venv/bin/python -m database.validate_design
.venv/bin/python -m pipeline.run_pipeline dry-run
node --check frontend/app.js
```

The full Chrome fixture and demonstration clock are covered in the [local application guide](../local_app/README.md). Use scratch profile storage for test identities. Live remote collection is unnecessary for running the reviewed demo. The [pipeline guide](../pipeline/README.md) describes explicit bounded refresh and offline replay.

Stage 19 built a fresh core-only Python environment from the pinned packages and verified the HTTP UI, health, 24-post analytics, absent-archive empty result and deterministic fallback using only an approved copied recruitment database. The existing full environment ran the complete suite and the local-model browser test. A first-time rebuild of all historical OCR, model and retrieval artifacts was outside that fresh-environment smoke check.

## Career Watchlist

The v0.2 watchlist adds the pinned static HTML parser in the core requirements. Start the same local module and open **Career Watchlist**. The [Watchlist guide](CAREER_WATCHLIST.md) covers imports, source approvals, the separate local database and the saved-fixture browser demo.
