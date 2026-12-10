# Project walkthrough

Start with one question in the browser: “How many reviewed recruitment posts exist?” Then open one TNPSC post and follow a qualification from the page citation backward to the source attachment. The first exercise shows the short SQL path. The second explains why the document pipeline, review and provenance matter.

## Guided reading order

1. **Foundation.** Read [README.md](README.md), [ARCHITECTURE.md](ARCHITECTURE.md) and [pipeline/sources.json](pipeline/sources.json). Follow `load_sources` and `validate_source` in [source_registry.py](pipeline/source_registry.py).
2. **Data engineering.** Read `execute_source` in [run_pipeline.py](pipeline/run_pipeline.py), then `run_collection`, `process_manifests`, `extract_manifests` and `store_drafts`. Return to adapter details once the overall flow makes sense.
3. **Database.** Read [proposed_schema.sql](database/proposed_schema.sql), `add_fact` in [recruitment_store.py](database/recruitment_store.py), and `query` in [query_recruitment.py](database/query_recruitment.py). Inspect the two as-of SQL files before reading manual import code.
4. **Personalisation.** Read `validate_profile`, `evaluate_requirement_group`, `evaluate_job_eligibility` and `get_personalised_recommendations`. Run the fictional fixture with `.venv/bin/python -m personalisation.demo`.
5. **Generative AI.** Follow `document_chunks` → `retrieve` → `ask` → `validated_quotes`. Compare a SQL deadline answer with a quoted registration instruction.
6. **Agentic AI.** Follow `tool_schemas`, `validate_arguments`, `run_agent` and `render_findings`. Read one measured recommendation-to-deadline trace.
7. **Application integration.** Read `create_app`, `api`, `openJob`, and `refresh_alerts`. Use the browser Network tab to trace one user action.
8. **Testing.** Start with the relevant narrow test module. Read `evaluate`, `evaluate_tnpsc`, `evaluate_retrieval` and `evaluate_agent` after understanding the inputs and expected outputs.

The original notebooks and `archive/` explain project history. The steps above cover the active implementation without requiring those files.

## 1. Source discovery and collection

`pipeline/sources.json` describes source keys, issuer URLs, adapter identity, timezone and optional collection cadence. The registry validates the schema and URLs before collection begins. `ssc_live.discover_ssc` reads the bounded paginated SSC JSON API. `ssc_snapshot.collect_snapshot` joins the preserved local catalogues by explicit listing ID. `tnpsc_live.parse_tnpsc_html` turns the official notification table into listing and attachment observations, with publication values, original links and observed registration metadata separated. Each adapter feeds the shared contract in `adapter_contract.py`.

`collection_http.live_opener` and `read_with_retry` handle the verified host, robots check, TLS, pacing, request limits and bounded retries. `collect.collect_documents` keeps observation lineage and delegates transfers to `document_download.download_document`. That function streams bytes, checks file limits and PDF type, updates the SHA-256 digest and publishes the content-addressed blob only after verification. A listing can appear twice, or two listings can share the same PDF hash. The workflow retains both observations and reuses the content. If the server confirms an unchanged response with HTTP 304, the downloader verifies the previously stored blob before reusing it. Status codes, inaccessible pages and malformed data can produce a partial or failed run with explicit errors.

To extend collection, add a tested registry entry and adapter with the common output. Start disabled or manual-only. Use fixtures for normal, missing and duplicate rows before a bounded official-host run.

## 2. Processing, classification and extraction

`process_documents.checked_pdf` confines files to approved directories and verifies their SHA-256 before reading them. `derive_pages` calls Poppler for embedded text, then considers a small Tesseract budget for pages with inadequate text. A scan can render legibly while lacking a text layer. The saved artifact preserves physical page order, any printed label, original selected text, method and warnings. `cache_key` includes the content hash, processing version and OCR settings. Changed input invalidates the derivative. `document_classification.classify_document` uses source language and evidence from the opening pages to distinguish original notices, amendments and supplementary material. A result or answer key is an observed document. It does not create a job.

`extract_recruitment.deterministic_claims` and `tnpsc_eligibility_claims` extract labelled dates, notice identifiers and carefully scoped row facts. `select_context` gives Qwen a bounded set of source pages for harder language tasks. `ollama_claims` sends a local structured JSON request and `parse_model_claims` rejects malformed fields and quotes outside the supplied page. `validate_recruitment.validate_drafts` then checks data shape, credible dates, citations against the trusted artifact and source-specific post scope. A meaningful citation requires both the correct page and the correct association. Failed model calls, uncertain table layouts and unsupported requirements remain explicit. Add a deterministic rule with a stable literal source cue and test an ambiguous counterexample.

## 3. SQLite, evidence, revisions and replay

The schema separates `source_listings`, `listing_observations`, `source_attachments` and `document_contents` from `recruitment_notifications` and `advertised_posts`. `recruitment_documents` connects a notice and its supporting attachment. `recruitment_facts` stores values and review states, `fact_evidence` stores exact source excerpts and physical pages, and `fact_selections` records explicit review decisions. `recruitment_store.put` and `add_fact` use stable keys and parameterized SQL in transactions. The same valid replay can find earlier rows rather than duplicating them.

`draft_ingestion.store_drafts` writes the bounded pipeline result. `import_review.import_review` imports reviewed evidence, and `link_amendment` verifies document relationships. Selecting a revised value preserves its predecessor and review clock. `facts_as_of.sql` uses the date of the requested facts and the separate date at which the reviewer knew them. `application_status.sql` uses reviewed time evidence to sort open, closed, upcoming, cancelled and unknown statuses. A title or listed deadline alone cannot establish an open opportunity.

`run_pipeline.execute_source` persists run summaries with collection, processing, extraction and storage counts. `recruitment_inventory.classify_snapshot` classifies the preserved SSC catalogue once per unique content. `recruitment_batch.run_batch` chooses and resumes offline batches. `scheduling.source_state` calculates eligibility for scheduling, and `source_lock` prevents same-source overlap. The current configuration is manual-only.

## 4. Private profiles, eligibility and ranking

`personalisation/profiles.py` validates optional profile values before writing to a separate mode-0600 SQLite store. `save_profile` updates associated qualifications, experience and preferences atomically. Dates and qualification histories are input facts. Preferred issuer and location are soft preferences. No model decides what is eligible.

`eligibility.evaluate_requirement_group` composes predicates with AND, OR and explicit unresolved outcomes. For example, an OR passes if a verified alternative passes, even when another alternative remains unknown. `opportunities.evaluate_job_eligibility` selects supported reviewed evidence for the job. It checks applicable age boundaries at the required reference time, compares reviewed educational routes and avoids double-counting overlapping experience. Missing certification, unresolved reservation provisions or other mandatory gates remain visible. A potential match describes the current evidence state. It is not an eligibility guarantee.

`recommendations.rank_preference` adds explainable soft contributions. `get_personalised_recommendations` separates verified open statuses and eligibility groups before ranking. A deadline change or the end of a window can remove a card from active recommendations. To experiment, adjust the rank weights on a disposable branch and check whether order changes without altering eligibility.

## 5. Search and source-grounded answers

`assistant_rag/index.document_chunks` creates stable chunks from validated page artifacts. Each keeps source, physical page, hash and relevant metadata. `local_model.embed_texts` uses EmbeddingGemma to transform text into 768 numbers. Chroma stores vectors and their metadata. Semantic retrieval ranks pages by embedding distance, while `keyword_rank` scores terms and identifiers. `retrieve` can combine ranks using reciprocal rank fusion and counts a page once even when multiple chunks match.

`chat.route_question` sends exact reviewed values and counts to structured queries. A document question uses `context_builder` to bound source text and local Qwen returns a short structured quote list. `validated_quotes` accepts only known source IDs and exact evidence phrases from the selected context. A page citation supports a quotation; it does not independently establish that an original notice is still effective. If tooling or the model fails, stable reviewed answers remain available with a visible limitation.

## 6. Agentic AI

`agent_tools.TOOLS` is the registry. `tool_schemas` advertises parameters, and `validate_arguments` enforces them outside the model. `agent.run_agent` asks Qwen for native actions and executes only allowed tools. It can feed a recommendation post code into a later deadline check. The loop tracks tool, model, time and context budgets, rejects repeated calls and labels partial results. `render_findings` builds final facts and source IDs from tool returns. The private profile ID is bound by the app, never chosen by a tool argument. A synthetic prompt injection can exercise the allowlist without altering any original government document.

## 7. API, dashboard, notifications and tracker

`local_app.api.create_app` defines the same-origin FastAPI routes. Follow `frontend/app.js` from `openJob` to `api`, then into the selected router and back to the DOM. The browser renders model and source content as text. It uses loading messages, abortable requests and explicit failure states. `local_app.services.analytics` counts reviewed posts separately from drafts and documents. `workspace.refresh_alerts` records a baseline and deduplicates new events by profile, event and deadline. Initial load does not label the existing catalogue as new. An old reminder is deactivated when its window closes or a new reviewed deadline replaces it. Personal tracker changes use `save_tracking`; an official-link click has no application side effect.

## 8. Testing and evaluation

The unittest suite combines isolated fake inputs, protected historical fixtures and local SQLite integration. `tests/browser_local.py` drives real Chrome through the private local journey. The extraction fixture scores attempted assertions and missing coverage. Eligibility checks compare expected outcomes, including correct abstentions. Retrieval checks use physical pages as the relevance unit. Answer and agent fixtures verify citations and steps separately. See the [final evidence](docs/FINAL_REPORT.md).

## Hands-on exercises

1. Copy `pipeline/sources.json` to a scratch file and add a disabled sample entry. Load it with `load_sources(path)`; inspect which fields are required.
2. On the copy, change one schedule interval and compare the result of `source_state`. Keep the real source registry manual-only.
3. Run `shasum -a 256` on an approved sample PDF and trace its hash from a collection manifest to `document_contents`.
4. Open a draft reference in `data/extraction/` and find the quoted line on its physical page. Compare that line with the independently selected reviewed fact.
5. Read `application_status.sql`, then use `python -m database.query_recruitment status` at two effective times on either side of a deadline.
6. Read both reviewed CGL Section Head pay values with `python -m database.query_recruitment history --post cgl-section-head --field pay_level`.
7. Save a fictional profile to a scratch database and vary its birth date across a tested boundary. Keep all other fields fixed.
8. Modify one recommendation weight in a scratch copy and verify that evidence and eligibility stay the same.
9. Run the retrieval comparison from the assistant guide. Trace one exact post code across keyword, vector and hybrid results.
10. Change the document prompt in a scratch branch and check whether a longer quote still passes the same citation validation.
11. Describe and test one small read-only agent tool. Include an invalid argument, an exhausted budget and a known-source citation.
12. Add an explicitly labelled dashboard metric and assert its unit and value in an integration test. Avoid adding unlike units to the same total.
