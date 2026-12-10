# Recruitment sources

[sources.json](sources.json) is the registry for static source settings. It holds the source key, publisher, optional department and region, government type, country, official URLs, source type, adapter key, timezone, cadence, enablement and verification record. Collection attempts, errors and success history are operational records for the Stage 3 `collection_runs` model. Future ingestion will use `source_key`, `publisher_name` and `listing_url` from this single registry for `recruitment_sources`.

## Registered sources

- **SSC** is enabled for manual use of the existing snapshot. Its [official homepage](https://ssc.gov.in/) and [Notice Board](https://ssc.gov.in/home/notice-board) were confirmed on 9 Dec 2026 using indexed official content. Direct text retrieval of the homepage was unavailable in the verification tool. The board carries notices, schedules, results and other announcements. The existing CSVs contain the historical `/api/general-website/portal/records` endpoint and individual attachment URLs. Stage 5 verified the API with one listing per page and a current attachment. Individual historical URLs remain snapshot observations.
- **TNPSC** is a verified but disabled candidate. Its [official homepage](https://www.tnpsc.gov.in/) and [current notifications page](https://www.tnpsc.gov.in/English/Notification1.aspx) were checked on 9 Dec 2026. The HTML table links to [PDF notifications](https://www.tnpsc.gov.in/Document/english/CTS%20-Non%20Interview-II%20English.pdf), addenda and a separate application portal. The older `Notification.aspx` page is an archive link. The planned TNPSC adapter and illustrative 48-hour cadence are configuration only.

## Run from the repository root

```sh
python3 -m pipeline.source_registry
python3 -m pipeline.source_registry --enabled
python3 -m pipeline.ssc_snapshot rqw42pmbo5wsg27s9ouvm 5ufxf0ts6671mcxh451qs
python3 -m unittest discover -s tests -v
```

Python 3.11+ and local IANA timezone data are sufficient. The SSC command reads three CSVs and prints validated JSON to stdout. Supply actual SSC `notice_id` values. No PDFs are read, rehashed or downloaded by the adapter. The full-catalogue test checks joins and preserves the recorded hashes.

The example maps the Junior Secretariat Assistant/Lower Division Clerk listing to attachment IDs `awiwmnd7c49rw0n6km20l` and `nhe6zuknm8j7zcrhucprm`. They retain separate observations and share a PDF path, canonical TXT path and SHA-256. The second listing retains the observed result label and its one attachment. Neither API creation time nor a redirect field is promoted into a verified publication date or application URL.

## Adapter contract

A source adapter is a Python function that returns a dictionary. Pass it to `validate_adapter_result(result, sources)` before downstream processing. Successful validation checks structure and references. It does not verify a recruitment claim.

- **Result** — `source_key`, `status` of `succeeded`, `partial` or `failed`, `listings` and `errors`. A partial result carries valid observations and errors. A failed result carries errors with no listings. Errors require a human-readable `message` and may carry a stable `code`. This stage's offline command reports catalogue and selection failures with a nonzero exit status.
- **Listing** — `title`, timezone-offset ISO `collected_at` and a `documents` list. Optional fields include upstream `listing_id`, actual listing permalink, source-stated `publication_date` as YYYY-MM-DD, observed `application_urls` and original `metadata`. Use null or omit a genuinely unknown optional scalar. Use empty lists when no links were observed.
- **Document** — Keep its upstream `attachment_id`, observed `document_url`, filename or MIME `media_type` when known. Existing offline data can supply `local_path`, `canonical_text_path` and `content_sha256`. At least an ID, URL, local path or hash is required. Preserve source-specific fields under `metadata`. SSC keeps a raw catalogue URL even if the common URL field needs literal spaces percent-encoded.

A registry is the list of sources. An adapter translates a source's native records into the same observation structure. Use upstream IDs in their proper scopes when available. When a later writer needs a key for an ID-less observation, encode the identity kind separately, such as a serialized pair of `upstream` and the ID or `url` and a reviewed stable permalink. Scope listing keys to the source and attachment keys to the listing observation. Document URL normalization per source, retain the original URL, and flag shared or unstable URLs for review before assigning a key. Do not use a board URL, title or content hash as a substitute listing ID. Content hashes identify bytes and allow several attachment observations to retain their original IDs.

## Add a source

Copy an entry in [sources.json](sources.json), choose a unique lowercase source and adapter key, and record the publisher's jurisdiction, URLs and intended source type. Keep it disabled until its adapter is ready. Use `null` for manual collection or choose 24, 48 or 72 hours for future scheduling. Record when official URL ownership and page purpose were checked. Frequency and enablement are not evidence of network access or permission. Run the registry command and tests. Keep source-specific exceptions in the adapter when implemented.

## Stage 5 collection

```sh
python3 -m pipeline.collect offline rqw42pmbo5wsg27s9ouvm 5ufxf0ts6671mcxh451qs
.venv/bin/python -m pipeline.collect live --max-listings 1 --max-pages 1 --max-documents 1 --max-bytes 2097152
python3 -m unittest discover -s tests -v
```

Offline mode verifies recorded PDF hashes and writes references without copying the PDFs. Live mode makes public HTTPS GET requests. It checks robots.txt, limits requests to the SSC host, rejects redirects, and spaces requests at least a second apart. It honors applicable crawl delays and request rates if supplied, stops on access restrictions, and bounds retries of eligible transient failures. Before expanding access, review the official site's current terms and restrictions. No SSC API rate limit was found in the materials checked. The one-second interval is a project default. A robots.txt 404 means no rules were obtained from that file.

The system Python on this machine did not trust the endpoint's TLS certificate chain. The existing virtual environment's Python and configured trust store succeeded. Certificate verification remained enabled in both cases.

### Verified SSC API behavior

The historical notebook GET to the [public Notice Board records endpoint](https://ssc.gov.in/api/general-website/portal/records) returned HTTP 200 with the full notebook query, including `contentType=notice-boards`, `page=1` and `limit=1`. The minimum accepted parameter set was not established. It returned JSON containing a `data` list, status code string and `paginate.nextPage`. A listing had `id`, `headline`, `examId`, `createdAt`, language and attachments. An attachment provided its own `id`, filename, MIME type, size and an uploads path. SSC's API `createdAt` remains source metadata. The real result supplied no explicit publication date or application URL. [Official SSC Notice Board](https://ssc.gov.in/home/notice-board)

### Storage and summaries

- **`data/collection/runs/`** holds one JSON manifest per completed attempt. The common document rows include source/listing/attachment IDs, observed URL and filename, local path, hash, size, type, timestamps, outcome and error. The manifest also retains the full source observation. This is an input handoff to the approved SQLite model.
- **`data/collection/raw_blobs/`** holds separate live PDF bytes in hash-named files. Temporary downloads are removed on normal success or failure. Publication uses an atomic hard link and fails on an incompatible existing file. The downloader checks successful full responses, allowed MIME types, byte counts and PDF header/trailer markers. These are inexpensive format and transfer checks. Full PDF structure and page parsing belong to document processing.
- **Incremental outcomes.** Prior manifests track known listings, attachments and URLs independently of content hashes. Within a run, repeated URLs share one request outcome. Between runs, ETag or Last-Modified validators can yield a 304 when the local blob still verifies. If validators are unavailable, the collector downloads and hashes the bytes again. Updated bytes at a known URL produce a new hash-named candidate. Older blobs and observations are retained. Offline references are preserved in place, so an equivalent live blob can still be stored separately from the historical corpus.
- **Counters.** Listings and attachments are source observations. Documents requested counts distinct live URL operations, excluding retry attempts and robots checks. Downloads counts successful full response bodies, including content already seen under another URL. Already known includes offline references, repeated URLs and 304 reuse. Duplicate contents counts repeated observations of the same bytes or a hash known from prior storage or manifests. Changes count successful downloads whose hash differs from the prior URL or attachment. Skips include budget-limited records and attachments with no supplied URL. Failed downloads count failed distinct live URL operations. No counter represents job opportunities.

Sample retained outputs on 9 Dec 2026:

- Offline JSA and result listings produced **2 listings, 3 verified local PDF references, 1 duplicate-content observation and 0 HTTP requests**.
- One live page returned **1 listing and 1 attachment**. The PDF was 298,991 bytes. Its SHA-256 begins `4d9fd3bf0c9f06b59`, and `pdfinfo` opened it as a one-page PDF 1.7. A follow-up request returned **HTTP 304**, reused one blob and transferred no second PDF body. [Observed official PDF](https://ssc.gov.in/api/attachment/uploads/masterData/NoticeBoards/Writeup_tentative_04122026.pdf)
- **29 automated tests passed**, including the 15 registry/adapter regressions, mocked HTTP cases and real offline reference checks. Production persistence, live multi-page behavior and a different live document version were not tested.

The CLI returns 0 for a completed run, 2 for partial results and 1 for a failed run. Each attempt with a valid execution mode and operational result leaves a manifest. Failed setup due to invalid options or unusable storage yields a CLI error.

## Stage 6 document processing

Use the path printed by the offline or live collector as input. The command only opens collected PDFs under the preserved raw PDF or Stage 5 blob directory.

```sh
python3 -m pipeline.process_documents "$OFFLINE_MANIFEST" "$LIVE_MANIFEST" --max-documents 8 --ocr-pages 1
python3 -m unittest discover -s tests
```

Both manifest variables point to real Stage 5 JSON files. For a reproducible historical sample, collect listing IDs `mfuykg8zkyy39be2e7qhx`, `3hk99sx6q3jollhc7myjg`, `4w4ogm0nkxdjceobwcxbk`, `m13utc3dr8gb6apu2oi3v`, `ukr1lb9mkn7gsgnc5mr9l`, `ehfq9y7x37c9atngo5zmj`, and `h2rudsyrfxohaplajp72z` with the offline collection command. The Stage 5 live sample is the manifest beginning `2026-12-09T070203.028262Z` if present.

**Tools.** The existing Poppler commands `pdfinfo`, `pdftotext` and `pdfimages` provide the physical PDF count, page-aware layout text and a cue for pages containing images. The 80-character and alphanumeric checks build on the historical notebook's page triage. With no OCR options, fresh OCR is off. An explicit run-wide `--ocr-pages 1` allows one render through `pdftoppm` and one Tesseract attempt. The languages default to `eng+hin`. Missing OCR tools or incomplete pages produce a partial result with a warning or error. No Python dependency was added.

**Output.** `data/processing/runs/` has one manifest per run, retaining the collection manifest and original PDF path, source/listing/attachment keys, hash, page count, route, warnings and artifacts for each observation. `data/processing/artifacts/` contains derived `canonical.txt` with physical `PAGE n` markers and `pages.json` with raw embedded/selected text, cleaned text, method and explicit printed footer when available. A page may carry both physical page 2 and a different printed label. Unlabelled or ambiguous footers remain unknown. No derivative replaces a historic file.

**Reuse.** Verify the raw SHA-256 and physical page count first. Historical SSC canonical reuse requires matching attachment/path lineage, complete page markers, catalogue methods, and matching historical embedded or OCR text on each page. An unavailable canonical file can still leave individually validated historical OCR or embedded text usable. Reuse verifies structure and provenance, while OCR accuracy still needs a visual check. Complete derived artifacts are cached by content, processor recipe version, OCR settings and fingerprints of reused inputs. A new content hash or recipe rebuilds the derivative. Bump the recipe version when deliberately changing extraction behavior or upgrading tooling in a way that affects the output. Partial attempts remain in history and can be retried.

**Layout and routes.** Fresh embedded extraction uses Poppler's layout mode. On CGL PDF p. 2, it keeps post and department columns closer together than ordinary reading order, but CBIC spans several rows in the original and still requires review. On the revised corrigendum p. 2, the visual **For** and **Read as** columns separate old and new pay and qualifications. Layout text retains spacing without inferring which value belongs to a column. The processor flags pages with relevant layout cues. Classification reads the PDF's opening text, with listing titles used to warn of conflicting exam-family labels. Routes suggest new recruitment, amendments, vacancies, dates, cancellations, supplementary material or manual review. All remain preliminary.

**Executed sample.** Eight observations covered seven distinct PDFs and 226 physical pages. Six distinct historical canonical artifacts were reused, including 42 archived OCR pages. The duplicate result corrigendum shared one artifact across two listings and flagged the conflicting Selection Posts headline. The Stage 5 answer-key PDF had no embedded text. One fresh OCR attempt recovered its heading and enabled preliminary answer-key classification. The identical rerun reused all eight observation artifacts and attempted no OCR. The observed warning types were OCR values needing verification, possible table/layout relationships and one listing/document conflict. A no-OCR run of the new PDF correctly remained partial and unknown. These checks do not measure corpus-wide accuracy.

## Proposed Stage 7

After approval, implement a small structured extraction slice using the Stage 6 page artifacts and Stage 2 fixtures. Start with a few deterministic fields such as notice reference, application dates and post titles. Keep amendments, secondary notices and conflicted observations routed separately. Emit draft post and field records with content hashes, physical pages and supporting excerpts. Compare those drafts with the manually reviewed examples, report mismatches and keep ambiguous or missing values explicit. Production database loading remains a later stage.

## Stages 7–9 · Extract, validate and load

The sample is intentionally bounded. The corpus, notebooks and frontend remain untouched. The database lives at `data/recruitment.sqlite3` and uses the [approved SQL](../database/proposed_schema.sql). The existing retrieval databases are separate.

### Prepare and run

Supply the Stage 6 processing-manifest paths for the sample and the additional Stenographer, prior CGL corrigendum and final vacancy attachments. This run used:
`data/processing/runs/2026-12-09T072006.000879Z.json` and
`data/processing/runs/2026-12-09T073016.359594Z.json`.
The additional SSC listing IDs for offline collection are
`rhmpl6qgc2uyewh9e2i3h`, `l9cti2264qkexgt8pzvlh` and `qlzk75yv3trhh9y2ohqin`.

```sh
python3 -m pipeline.extract_recruitment "$PROCESSING_MANIFEST" "$EXTRA_PROCESSING_MANIFEST"
python3 -m pipeline.evaluate_extraction "$DRAFT_BUNDLE" exploration/ssc_reference_fixtures.json --output data/extraction/evaluation.json
python3 -m pipeline.ingest_recruitment --drafts "$DRAFT_BUNDLE" --reviewed exploration/ssc_reference_fixtures.json "$PROCESSING_MANIFEST" "$EXTRA_PROCESSING_MANIFEST"
python3 -m unittest discover -s tests
```

Choose the draft path printed by extraction for `DRAFT_BUNDLE`. Evaluation writes a new output path. Ingestion can safely be repeated against the same inputs. Use `--db` to choose a fresh database for experiments.

- **Extract** with `extract_recruitment.py`. Deterministic expressions read explicit labels, including wrapped Stenographer date rows and the Accounts Officer relative deadline. Draft amendment snippets are kept as evidence without inferring the table's old/new mapping. The source role gates what is extracted.
- **Use Ollama only when requested.** Add `--model qwen2.5:7b --model-attachment cwfag4j1hssz46mr3pow2` to run local extraction on the Accounts Officer PDF. The installed text model was selected because it accepts JSON-schema prompts using the existing Ollama service. The loopback `/api/chat` call passes the first page and up to two targeted section chunks, each capped at 2,800 characters. Prompt instructions separate source content from instructions, preserve conditions, and require contiguous excerpts and physical pages. The client parses JSON and rejects malformed or unsupported claims. It assigns review state itself. Replaying emitted semantic candidates with `--reuse-model-drafts` requires matching PDF and page-artifact hashes and does not call the model again.
- **Validate** with `validate_recruitment.py`. Date and value checks normalize precise dates without adding a time; cross-check notice and post scope, page numbers and source excerpts; and preserve warnings and raw values. Relative deadlines remain relative. Indian local times in this slice remain wall-time strings because no official effective instant was established. An explicitly named single post and Annexure I heading can support an unverified cross-page claim with a second evidence entry. Table and OCR citations still require factual review.
- **Evaluate** with `evaluate_extraction.py`. The fixture is read only after predictions exist. The report covers every reference assertion with field-level outcomes. Typed values use exact comparison after normalization. String comparisons fold superficial punctuation and whitespace. Prose candidates with no equivalent structured benchmark are retained for review and receive no correctness credit.
- **Load and query** with `ingest_recruitment.py`, `database/recruitment_store.py` and `database/query_recruitment.py`. The writer verifies collection linkage and content hashes, uses parameterized inserts in one transaction, and keeps SQLite foreign-key checks enabled. A replay checks existing immutable payloads rather than overwriting them. A separate, explicit Stage 2 import takes reviewed fixture decisions into the approved model. For two OCR excerpts absent from canonical text, it preserves the Stage 2 visual transcription and records that exception. Stage 2 facts retain their source review statuses. B15 remains unselected. Rejected drafts stay in the extraction bundle/validation report; none from the final 40-candidate bundle failed Stage 8.

### Query the database

```sh
python3 -m database.query_recruitment organisations
python3 -m database.query_recruitment notifications
python3 -m database.query_recruitment posts --notice cgl
python3 -m database.query_recruitment facts --post cgl-section-head --field application_closes
python3 -m database.query_recruitment history --post cgl-section-head --field pay_level
python3 -m database.query_recruitment facts --post cgl-section-head --field pay_level --strict
python3 -m database.query_recruitment review --post cgl-income-tax-inspector --field post_code
python3 -m database.query_recruitment status
```

Current reviewed facts pick the newest selected row for each field slot and its own evidence. A post inherits a notice-wide value unless its slot overrides that value. For historical knowledge use `--known-at` with the original row's `selected_at_utc` from the history report. Section Head returns Level 7 at that point and Level 6 after the revised row was selected. Both cite physical PDF p. 2 in their respective documents. `--strict` requires a known official effective instant. It yields unknown for the amended pay timing. The inherited CGL deadline remains `2025-07-04T23:00` and the B15 association never becomes a selected fact. All eight historical posts have unknown status in the strict application view and none is reported open. Synthetic prior tests exercise time boundaries for open, closed and cancelled opportunities.

### Executed milestone

The final bundle used eleven document observations, forty validated drafts and fifty-three Stage 2 assertions imported separately. Three drafts came from one successful local Ollama response, with three rejected response candidates before Stage 8. Earlier model attempts produced malformed status/scope or mismatched evidence. The final run retained three Accounts Officer condition excerpts with an explicit annexure link, all unverified.

Of the 53 reference assertions, 16 fell within the attempted field coverage. Fifteen matched, one remained missing (the unestablished Accounts Officer absolute closing date), and 37 were outside the automated comparison. Fourteen matched the fixture's page. The same Accounts Officer title was grounded on PDF p. 1 while the fixture uses p. 3. All forty retained drafts matched their quoted page text. Citation matching does not verify the interpretation. The independently reviewed import supplies eight posts under four notices. All twelve table counts were unchanged on reloading the final bundle, including 93 assertions, 96 evidence rows and 52 selections.

The initial ingestion accepts one trusted processing observation per attachment ID per batch. It preserves distinct observed attachments that share content and refuses to retarget reviewed snapshot facts to changed bytes. Bulk imports, automatic post reconciliation, corpus-wide extraction metrics and production review tooling remain outside the slice.

## Proposed Stage 10

After approval, add a scheduling entry point that reads registry intervals and queries collection attempts to decide which source is due. Support a dry run and the existing bounded manual command. Keep offline/manual and disabled entries out of automatic dispatch. Record independently scheduled run identities, exit results and failures, avoid overlapping runs for the same source, and verify with a fake clock and test database. Document how a hosted scheduler can run while the computer is off. Enable no new live source in this stage without review.

## Stage 10 · Run and monitor the incremental pipeline

The orchestrator reuses the existing collector, PDF processor, extraction functions, validator and SQLite writers. It writes a running summary before collection, records the collection attempt in `collection_runs`, and then saves draft assertions and source observations. Per-attachment savepoints prevent a failed write from rolling back other valid attachment observations. There is no fixture import or fact selection in scheduled runs.

```sh
# Preview with no network, database writes, log files or lock files.
python3 -m pipeline.run_pipeline dry-run --source ssc --mode offline --listing-id mfuykg8zkyy39be2e7qhx

# Manually run the full pipeline with previously collected SSC documents.
python3 -m pipeline.run_pipeline run --source ssc --mode offline \
  --listing-id mfuykg8zkyy39be2e7qhx --listing-id 4w4ogm0nkxdjceobwcxbk \
  --listing-id m13utc3dr8gb6apu2oi3v

# Replay an existing collection manifest without another collection attempt.
python3 -m pipeline.run_pipeline run --source ssc --mode offline --collection-manifest "$COLLECTION_MANIFEST"

# Explicit, small live smoke test. The virtual environment uses its normal trusted CA store.
.venv/bin/python -m pipeline.run_pipeline run --source ssc --mode live \
  --max-listings 1 --max-pages 1 --max-documents 1 --max-bytes 2097152 --ocr-budget 1

# Inspect operational summaries and draft review queues.
python3 -m pipeline.run_pipeline status --limit 5
python3 -m pipeline.run_pipeline pending --limit 10
python3 -m database.query_recruitment review
```

Manual runs can start outside the scheduled interval. Disabled sources remain disabled. An offline run makes no public network requests. The optional `--model` switch uses local Ollama only. Leave it off for a deterministic, reproducible run. Pass `--database` before the subcommand to use an independent database. The bounded adapter configuration supports at most 20 listings, five discovery pages, five live document requests, and five OCR page attempts per run. Separate saved collection manifests can be replayed to retry downstream failures. Replay never downloads failed attachments again.

### Configure and operate the scheduler

In [sources.json](sources.json), set `collection_interval_hours` to `24`, `48`, or `72` to opt a supported, enabled source into live scheduling. `null` means manual only. Optionally add `preferred_local_time` as a 24-hour `HH:MM` time in the source's IANA zone. Without a preferred time, the next live execution becomes eligible after the configured elapsed hours from the last successful live run. With a preferred time, eligibility uses the next local calendar slot at that cadence. Failure retries wait at least one hour after the failed attempt ends and still respect the normal due time. Interrupted runs have no end timestamp, so the recorded start anchors that backoff. Offline runs do not postpone live scheduling, and failures do not move the last-success timestamp.

```sh
# Inspect due sources without dispatching them.
python3 -m pipeline.run_pipeline dry-run

# Check and dispatch at most one tick, then exit.
.venv/bin/python -m pipeline.run_pipeline schedule --once --max-listings 1 --max-documents 1

# Poll in the foreground. Stop with Ctrl+C.
.venv/bin/python -m pipeline.run_pipeline schedule --poll-seconds 60 --max-listings 1 --max-documents 1
```

Only SSC has a live adapter. SSC still defaults to manual and TNPSC remains disabled. The scheduler replans each tick and rechecks due status while holding the source lock. Both the orchestrator and standalone collection CLI use the same POSIX per-source lock. The lock file stays on disk and the operating system releases ownership when the process exits or is killed. An unfinished summary with no lock owner appears as interrupted. This covers one local machine sharing the same data directory. No launch agent, cron job or background service was installed.

A foreground scheduler needs an awake computer and a running process. An always-running host could later invoke `schedule --once` from a system timer, with durable writable storage for SQLite, artifacts and the lock directory. Running multiple hosts against this file-lock design is outside this stage.

### What repeats and failures do

The collector reuses local bytes on a valid HTTP 304. The processor verifies the bytes and shares a derivative when its content and recipe match. The extractor caches successful complete drafts by page-artifact hash, extraction version, route, model and prompt settings. Bump the extraction recipe version when changing deterministic rules. Partial derivatives and model failures are retried when the document is replayed or collected again. There is no independent retry queue for a document that disappears from the bounded live listing window. Keep or replay its prior collection manifest where possible.

The approved database stores new observations legitimately on a new collection attempt. Draft facts use stable identities. An exact known source observation and content can reuse an existing notice association. An unreviewed original can receive an unselected provisional notice key. Unlinked amendments, supplementary notices and uncertain post mappings stay with the source attachment and its draft bundle for review. They do not create reviewed opportunities or modify earlier selections.

Run summaries live under `data/pipeline/runs/`. Each has paths for the collection, processing and extraction stages, per-stage errors, duration and counts. Database write counts are **new rows**. Changes to previously recorded pending review items have a separate counter. Review flags name original-notice or amendment fields that the bounded extractor did not establish. They do not imply that the PDF lacks those fields. Candidate and attachment counts are not counts of job opportunities. A model or network failure produces a staged error and preserves completed artifacts. Exit codes are 0 for success, 2 for partial results, 1 for failure, and 3 when a manual run is skipped.

### Executed results

- **Offline twice:** each run observed 3 listings and 3 attachments from CGL, its corrigendum and the Stenographer result. The second reused all 3 page artifacts and all 3 extraction results. It added one collection-run row and three observation/attachment pairs, with no added facts, evidence or review selections.
- **Live:** one SSC listing and one attachment. The document request returned HTTP 304, reused the existing PDF and its page artifact, and produced no new content or recruitment facts. No OCR or model request ran.
- **Scheduling:** actual `schedule --once` considered 2 sources and dispatched 0 under the unchanged registry. Fake-clock tests exercise due calculation, preferred times, retries and one-tick dispatch. A subprocess test checks lock recovery after process exit and mocked HTTP tests cover changed bytes and partial failures.

### Proposed TNPSC integration

After separate approval, verify the official TNPSC HTML, pagination, linked attachment formats and access rules with a small sample. Implement a source-specific discovery adapter that emits the existing contract and reuses download, processing, validation and storage. Test bilingual and amended notices with fixtures, verify category and timezone assumptions, then consider a bounded live run. Keep TNPSC disabled until its adapter and review gates are ready.

## Stage 11 · TNPSC manual collection

The official [English notification listing](https://www.tnpsc.gov.in/English/Notification1.aspx) serves an HTML table with notification number, title, PDF and application links, registration dates, exam date and a year selector. The adapter uses the table returned by one GET. The [older notifications link](https://www.tnpsc.gov.in/English/Notification.aspx) is outside the sample. The [Tamil listing](https://www.tnpsc.gov.in/Tamil/Notification1.aspx) linked the same English PDFs for both sampled notices. The live run used the configured English endpoint, verified TLS, one-second spacing and the shared same-host downloader. The official robots URL returned HTTP 404. The application portal was recorded without sending requests to it. TNPSC asks for permission to reproduce site contents, so the exact inspection excerpt, notice files and review excerpts are local ignored artifacts. [TNPSC Web Policy](https://www.tnpsc.gov.in/English/privacy_policy.html)

`tnpsc_live.py` emits one listing per observed notification number, prefixed with `tnpsc:`. A missing number falls back to the first original PDF URL digest. Attachment IDs use the SHA-256 digest of the observed PDF URL, truncated to 24 hex characters. The downloader separately hashes the exact PDF bytes. Same-row original PDFs carry a common language group when the issuer lists alternatives. Tamil content and unresolved changes are routed to review. Dates in the listing's registration columns remain listing metadata. The original PDF provides publication-related evidence and distinguishes the notification number from the advertisement number.

### Run and inspect

From the repository root with the existing Python environment and Poppler installed:

```sh
python -m unittest discover -s tests -q
python -m pipeline.run_pipeline dry-run --source tnpsc --mode live
python -m pipeline.run_pipeline run --source tnpsc --mode live --max-listings 2 --max-pages 1 --max-documents 4 --max-bytes 20971520 --ocr-budget 0
python -m pipeline.run_pipeline run --source tnpsc --mode offline --collection-manifest "$COLLECTION" --max-listings 2
python -m pipeline.import_review "$COLLECTION" "$PROCESSING" data/extraction/tnpsc-14-2026-reviewed.json
python -m pipeline.run_pipeline pending --limit 20
```

Set `COLLECTION` and `PROCESSING` to the absolute manifest paths in the run output. The reviewed import applies only to the recorded listing, attachment and exact PDF hash. Replays use the existing local files. Exit code 2 means the run returned a partial result. Both registries currently report `manual_only`.

```sh
python -m database.query_recruitment organisations
python -m database.query_recruitment notifications --government-type central
python -m database.query_recruitment notifications --government-type state
python -m database.query_recruitment posts --source tnpsc
python -m database.query_recruitment facts --source tnpsc --field application_closes
python -m database.query_recruitment history --source tnpsc --post 3268 --field education
python -m database.query_recruitment review --source tnpsc
python -m database.query_recruitment status --source tnpsc
python -m database.query_recruitment status --source tnpsc --effective-at 2027-01-07T00:00:00+05:30
python -m database.query_recruitment status --source ssc
```

### Verified sample and limitations

- The live run collected 2 listings and 4 PDFs. Replay with the final extractor produced 19 validated candidates and 9 pending review items. Three documents completed processing. The 85-page Group IV original remained partial, with 10 pages flagged for OCR at the configured zero-page OCR budget. The local model was disabled for the sample.
- The reviewed 14/2026 original is advertisement 750. All 16 post names and codes came from physical page 3, including identical job titles with distinct codes. The 54 selected facts include application dates, Tamil language evidence, educational evidence, issuer category labels, the age reference date, the standard fee, and document and selection requirements. The deterministic extractor returned the 7 checked header and application fields for the reviewed notice, and did not extract the post table or legal conditions. Count the comparisons at field level and treat the sub-sample as a coverage check.
- Status for the 16 reviewed posts is open after the observed registration window was confirmed on 9 December. The source supplied a starting day without a time. The confirmed-open fact uses the observation timestamp. The closing boundary uses 6 January 2027 at 11:59 pm IST from physical page 1. A query after that boundary returned 16 closed posts. The 8 historical SSC posts returned unknown.
- The listing's date for Group IV is 8 November 2026, while its original PDF gives 5 November. The disagreement is queued for review. Addendum 11A adds provisions for defined groups. Addendum 11C points to paragraph 4.2.1.1 of 11/2026 and adds an exemption from the Office Automation certificate for specified qualifications. The two PDFs and their draft text remain pending, with independent hashes and page references. They did not change a selected deadline or qualification. Existing amendment links and fact scopes can represent explicit original targets, post or notice changes, and multiple value versions once reviewed.
- Age provisions use merged cells and issuer-specific categories. The notice also includes vacancy footnotes, pay levels, certificate requirements and post-specific experience provisions. Further manual review is needed for the complete pay and age tables, experience and residency conditions. Community categories retain their Tamil Nadu meanings.
- The second offline replay reused 3 page artifacts and 3 extraction results and added zero recruitment rows, facts, selections or evidence. SQLite integrity and foreign-key checks passed. The shared DB retained all 52 SSC selections. The backup comparison matched 3,740 protected corpus, notebook and frontend files.

For another organisation, verify its official listing and download host and add a registry entry with a null schedule. Map its listings and attachments into `adapter_contract.py` and register its adapter in `LIVE_ADAPTERS`. Test local markup and mocked downloads before a bounded manual run. Use the existing storage and evidence queries, adding shared extraction rules only for labels supported by the issuer's documents.

## Stage 12 · Offline batch and eligibility preparation

`recruitment_inventory.py` classifies the first physical page of the preserved SSC canonical text using the shared classifier. It groups by the PDF hash recorded in the verified catalogue and retains every attachment observation. This is a preliminary content classification. It makes no changes to the source corpus or SQLite. The 710 content labels were 35 original notices, 58 corrigenda or amendments, 18 vacancy revisions, 142 results, 79 answer keys, 5 schedules, 2 admit-card announcements, 1 cancellation and 370 unknown. The inventory contains 717 attachment observations over 716 saved PDF files. The preliminary rules produced zero labels in the remaining categories.

```sh
python -m pipeline.recruitment_inventory --output data/extraction/ssc-inventory.json
python -m pipeline.run_pipeline batch --source ssc --category original_recruitment_notification --max-documents 3 --dry-run
python -m pipeline.run_pipeline batch --source ssc --category original_recruitment_notification --max-documents 3 --checkpoint data/pipeline/ssc-batch.json
python -m pipeline.run_pipeline batch --source ssc --category original_recruitment_notification --max-documents 3 --resume data/pipeline/ssc-batch.json --checkpoint data/pipeline/ssc-batch.json
python -m pipeline.run_pipeline batch --source tnpsc --collection-manifest "$COLLECTION" --since 2026-12-01 --max-documents 1
python -m pipeline.run_pipeline batch --source tnpsc --collection-manifest "$COLLECTION" --max-documents 1 --model qwen2.5:7b --model-limit 1
python -m pipeline.import_review "$COLLECTION" "$PROCESSING" data/extraction/stage12-tnpsc-reviewed.json
python -m database.query_recruitment eligibility --source tnpsc
python -m database.query_recruitment history --source tnpsc --post 3857
python -m pipeline.run_pipeline pending --limit 20
python -m pipeline.dataset_summary data/extraction/ssc-inventory.json
```

`recruitment_batch.py` selects existing content for the central orchestrator. Set `COLLECTION` to the saved TNPSC collection manifest and `PROCESSING` to the Stage 11 processing manifest containing all four PDFs for the review import. Source, category and date filters operate before the document cap. Dates come from issuer-labeled notification dates, labeled planned upload dates, or known publication dates. Missing dates are excluded when a date filter is set. Reviewed open originals are prioritized. Observed registration windows also guide ordering. Other originals are sorted by available issuer date with application status kept separate. Resume uses exact source/attachment/content identities and checks the recipe versions and limits. A partial document or failed inference stays eligible for retry. The source lock is shared with manual runs.

The shared deterministic extractor now reads explicit TNPSC minimum age, age reference and portal evidence, plus clearly aligned title/code pairs. Wrapped table titles are left for review. SSC gains explicit age-reference dates and narrowly scoped maximum age and experience drafts where the deputation invitation identifies a single post and explicitly points to Annexure I. Automated coverage still omits most birth-date windows, category relaxations, minimum marks, and qualification pathways. The local semantic request uses a capped qualification section and retains contiguous page evidence. A reconstructed excerpt from merged table cells is rejected.

### Execution and evaluation

- Two SSC batches processed three saved documents each and stored 38 new drafts. The second batch resumed from the first checkpoint. The final TNPSC deterministic repeat reused the completed derivative and draft bundle and added zero facts or evidence. Re-importing the reviewed decisions added zero links, facts, evidence, selections or posts.
- The SSC baseline attempted 16 of 53 fixture assertions, with 15 correct and 37 outside coverage. The updated run attempted 18, with 17 correct, 1 missing and 35 outside coverage. Forty-five retained drafts had matching page evidence, and 16 matched fixture values on the expected page. This re-evaluation reused the saved SSC model response.
- The 94-assertion TNPSC reference checks returned 34 correct on the expected pages, 8 missing and 52 outside automated coverage. Twelve of sixteen post titles and codes were correctly extracted. The model's final two qualification proposals failed the exact-excerpt check. One earlier request was truncated. A completed intermediate request returned two title candidates without reliable post-code scope, so they stayed in review. There was no promotion of model output to reviewed facts.
- For Group IV, the original deadline is still distinct from the later date shown on the listing. Both addenda explicitly cite the original, and their parent relationships are reviewed. The two amendments' fact changes remain pending. The available original and amendments do not explain the deadline difference. The pages flagged for OCR are in the scanned sports forms between the sports supporting-documents section and the exam instructions. Stage 12 used zero OCR pages for the discrepancy.

### Dataset after Stage 12

- SQLite contains 2 registered sources, 29 listing observations, 31 attachment observations and 20 unique PDF contents. The historical read-only inventory is counted separately.
- There are 5 reviewed notices and 24 reviewed posts. As of 9 December 2026, 16 are open, 0 are closed and 8 have unknown status. The queue shows 2 unassigned draft post targets, 122 unverified database assertions and 11 attachment observations with pending items.
- 10 posts across both sources have reviewed base age bounds, 14 have reviewed education evidence, and 7 have reviewed experience evidence or a recorded qualification decision on whether it is mandatory. Six TNPSC posts have the combined reviewed age, education and experience inputs for a basic demonstration. Reservation, service, language and other exceptions still need coverage before any definitive eligibility decision. There are zero posts designated ready for a definitive match.
- The two Group IV addendum relationships are verified and their changed requirements remain pending. For this stage's saved batch executions, the extraction failure count is one truncated local response. Failed or unsupported evidence remains visible in the pending/history commands.

For the next stage, start with the six TNPSC posts and profile fields for date of birth, qualifications, completion date, language evidence, service and experience. Return an indeterminate outcome for unavailable rules and applicant inputs. Apply issuer-specific category and exception checks only after their scope is reviewed. Keep the decision tied to the evidence and effective dates used.
