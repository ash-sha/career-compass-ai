# Learning notes

- **Source document, notification and post.** A PDF is an artifact downloaded from a source. A notification is a recruitment announcement, and it can advertise several posts. The original notice and a corrigendum can both support the same post.
- **Provenance.** Keep a source URL, document ID and PDF page with a fact. When extracting an age limit, the reference date and relevant exception are part of that fact.
- **Hash and identity.** A SHA-256 hash fingerprints bytes. Two attachment records can refer to identical bytes, and one URL can later serve different bytes. Preserve both observations and content identity.
- **Idempotency and transactions.** Running an import twice with identical inputs should produce the same database state. Group related writes in one transaction so a failed import does not leave incomplete records.
- **Effective history.** Keep the old deadline and the amendment that extends it. Present the reviewed deadline that applies at the time of the query.
- **Extraction and verification.** A parser or model proposes a value. Schema checks confirm that it has the expected shape, and comparison with original pages confirms the meaning and scope.
- **Exploratory data analysis.** Start by counting actual files and checking how records connect. The Stage 2 script counts 717 attachment IDs, 716 PDF paths and 710 hashes. Each count measures a different unit.
- **Structured and unstructured data.** CSV rows have named columns and predictable joins. PDF prose, scanned images and tables need interpretation before they can become rows. Preserve the original so the interpretation can be checked.
- **Metadata and lineage.** Metadata describes an observation, such as its URL, retrieval time and attachment ID. Lineage traces that observation to saved bytes, a PDF page and an extracted fact. A local filename alone does not prove the page belongs to its listing.
- **OCR and data quality.** OCR reads text from images. The Accounts Officer scan shows how an apparent day can turn into stray characters and a role name can lose a word. Reusing text saves time, and reading the original page resolves meaning and layout.
- **Classification.** A baseline invites applications, a result reports selection, and a corrigendum changes something already published. A title helps sort candidates for review. A document's purpose determines whether it can create posts or only supply evidence.
- **Schema design and normalization.** A schema defines allowed types and relationships. Normalization can turn “01-08-2025” into an ISO date while keeping the original wording and reference event. Separate posts and scoped rule alternatives so a flattened column cannot merge different requirements.

## Stage 3 · Relational design

- **Tables, rows and columns.** A relational database stores named tables. In `advertised_posts`, one row represents one post and its columns hold identifiers used to join its title and other reviewed facts.
- **Primary and foreign keys.** A primary key identifies a row such as Havaldar's post ID. A foreign key points to an existing row such as the MTS/Havaldar notification. SQLite must enforce these references on every connection.
- **One-to-one, one-to-many and many-to-many.** One unique SHA-256 corresponds to one stored content row. One notification has many posts. Many attachments can support many notifications through the recruitment-document association table. An occurrence record remains distinct even when its file bytes are shared.
- **Database normalization.** Store the shared application deadline once as a notification-level fact. Each relevant post inherits it unless a reviewed post-specific slot overrides it. This reduces conflicting copies and keeps the original evidence link.
- **Unique constraints and indexes.** A unique constraint rejects a duplicate post key within one recruitment. An index helps SQLite locate matching rows by slot, attachment content or time. An index speeds lookup while expressing uniqueness only when requested.
- **SQL views.** A view is a named query. The reviewed-fact candidate view joins assertions to explicit review selections. Parameterized queries use it to answer what was known on a date and which facts may apply.
- **Evidence and integrity.** Foreign keys keep an evidence row attached to the right recruitment. Evidence adds the original PDF attachment, physical page and excerpt. Correct links and JSON types help prevent data errors. A reviewer still needs to decide what the page says.
- **Version management and idempotency.** A rerun with the same registered key should not create duplicate facts. An amendment creates a new assertion in an existing slot and records a new review decision. This preserves predecessor values and separates official effective time from when the system learned about them.

## Stage 4 · Source registry and adapters

- **Static configuration and runtime state.** The registry defines where a source publishes, which adapter reads it and when a future scheduler may run. Execution outcomes belong to collection runs, so retries and monitoring do not require editing configuration.
- **Adapter contract.** The SSC offline adapter joins notices, documents and canonical paths by recorded IDs. Future sources can have different page layouts and emit the same validated fields. This keeps publisher-specific parsing away from shared processing.
- **Validation and verification.** URL syntax, an official publisher page and a successful live collection are separate checks. A verified landing page does not establish API behavior. A valid collection record retains observed metadata without certifying that the underlying notice creates a job opportunity.

## Stage 5 · HTTP collection

- **Requests, responses and scraping.** A GET asks the official site for a resource. The response supplies a status code, headers and a body. Using the Notice Board's REST-style JSON API lets the adapter read named fields without parsing the visual page. Web scraping is the broader process of collecting information from a website.
- **Pagination.** SSC returns one page of results and a next-page pointer. The adapter follows that pointer within the explicit page and listing limits. Capping collection keeps a smoke test small.
- **Timeouts, retries and rate limits.** A timeout prevents an indefinite socket wait. A retry can recover a transient 503 or interrupted transfer. A permanent 404 is reported immediately and an access or rate-limit response stops further live requests. Spacing requests reduces load on the publisher.
- **Hashing, provenance and idempotency.** The downloader computes SHA-256 from the streamed bytes and publishes the file only when the transfer and PDF checks pass. Distinct attachment observations can point to one blob. Repeat runs add audit manifests while reusing identical stored bytes. ETag and Last-Modified are HTTP validators, while a SHA-256 describes the content itself.
- **Partial failure.** A failed attachment does not erase good listing observations or completed PDFs. The manifest links each result to its source and records specific errors for later diagnosis.

## Stage 6 · Page-aware text and document roles

- **Embedded text and scans.** Some PDFs let a reader select text, while scanned or outlined pages can render clearly with no text to extract. The Stage 5 answer-key PDF needed one OCR pass despite being legible on screen.
- **Physical pages and layout.** The processor keeps each PDF page as its own block and stores explicit printed footer labels separately. Layout mode preserves horizontal spacing. It still cannot establish which cells span several posts or which amendment column supersedes another.
- **Canonical text and cleaning.** Canonical text standardizes page separators, line endings and trailing padding. It preserves Unicode symbols, internal spacing, paragraph boundaries and footnotes. Raw extraction is retained alongside it so the normalization can be audited.
- **Rule-based classification.** Document opening phrases identify candidate roles such as result, corrigendum or recruitment invitation. A listing title helps flag contradictions. Unknown is an expected outcome. Zero-shot classification could propose categories without training examples, but it would need evaluation against source passages before use.
- **Lineage and incremental processing.** Collection IDs identify each observation. A content hash and processing recipe identify reusable derivatives. Page records preserve the text method, warnings and original-page references so later extraction can cite the correct evidence.

## Stages 7–9 · From document to reviewed facts

- **Deterministic extraction and regex.** A regular expression can bind a labeled date to the date string on the same row. When a heading wraps across two lines, the rule requires the actual continuation text before accepting the association.
- **Prompting, structured outputs and JSON.** The local Ollama request sends a bounded page context, a rule separating source text from instructions, and a JSON schema. A JSON parser checks syntax. Additional validation rejects malformed fields and citations outside the supplied pages.
- **Hallucinations and grounding.** A model can change an OCR word, cite the wrong page, or conflate a reservation category with a post. Requiring a verbatim page excerpt catches some of these errors. Linking an annexure to a verified single-post invitation supplies scope evidence. A human still has to review the interpretation.
- **Field-level evaluation.** A date is compared after normalization. A post title can be compared beyond superficial punctuation. Unattempted fields and deliberately unknown values are reported separately. A quoted page and correct data type do not certify factual correctness.
- **ETL, SQL transactions and constraints.** Extraction proposes assertions, transformation validates and normalizes them, and loading writes related rows into SQLite. One commit makes the related writes durable together. Foreign keys reject references to missing or different recruitment records.
- **Idempotency, incremental loading and versions.** Reusing immutable keys on replay keeps record counts stable. An amendment adds another assertion in the same field slot with its own source and review time. The earlier assertion remains queryable, and an unknown official effective date stays unknown.

## Stage 10 · Orchestration and operational state

- **Orchestration and ETL.** The entry point calls collection, processing, extraction, validation and loading in order. Each stage keeps its own artifact so a failed database write does not require another download.
- **Batch and incremental processing.** A run handles a bounded group of attachments. ETag and Last-Modified help reuse remote content. A content hash and recipe key decide whether the existing page or draft artifact still fits.
- **Scheduling and retries.** The registry holds elapsed or local-slot cadence. Operational summaries hold the actual attempt clocks and outcomes. A failed attempt backs off without advancing the last successful run.
- **Concurrency and locks.** Two processes can execute commands at the same time. A kernel-owned source lock lets only one collect or process that source. The filesystem entry survives a crash, but kernel ownership ends with the process.
- **Logging and monitoring.** A summary connects stage artifacts, counts, errors, durations and SQLite writes. Monitoring reads the summary and pending review rows. A dry run reads state without writing anything.
- **Fault tolerance and human review.** SQLite savepoints let other attachments commit after one attachment fails. Drafts and unassigned assertions remain distinct from reviewed selections. The scheduler follows configured rules and deterministic ETL steps. Optional model extraction supplies candidates, so the system is workflow automation.

## Stage 11 · Multi-source recruitment

- **Source identity and content identity.** TNPSC gives a notification number on the board and a separate advertisement number in the PDF. The source prefix prevents issuer-specific identifiers from colliding. A PDF URL identifies an attachment observation, and its byte hash identifies the downloaded content.
- **Date semantics and disagreements.** Registration start and notification issue are different dates. A dated observation can confirm a window is open without assuming an opening hour. An original PDF deadline and a newer listing deadline can both be retained until the change is reviewed.
- **Languages and table scope.** Same-row language links provide grouping evidence. Distinct files retain separate hashes and excerpts. Post codes disambiguate repeated titles. Merged age-table cells and Tamil Nadu reservation labels need source-level interpretation before a fact is selected.
- **Amendments.** Addendum 11C cites a specific paragraph and modifies a requirement for certain candidates. Its text can be captured as a draft while a reviewer establishes exactly which posts or conditions the change affects.

## Stage 12 · Batch extraction and eligibility evidence

- **Inventory and batch state.** Classifying one canonical opening per hash avoids repeating the same analysis across different source observations. A checkpoint names completed observations and the recipe. It leaves a failed or incomplete result eligible for retry.
- **Evidence and scope.** Duplicate job titles need an issuer post code. Table columns can interrupt otherwise readable quotes. A model's plausible reconstruction is still rejected when the original page does not contain the excerpt as quoted.
- **Sufficient reviewed information.** A post can have enough ordinary age and degree evidence for a basic demonstration while still lacking reviewed category exceptions. A qualification listed as a preference or a fallback has a different effect from a mandatory prerequisite. Preserve the exact applicability and any unresolved conditions.
- **Evaluation.** Count matches, missing targets, unsupported candidates, and fields outside coverage separately. A reviewed fact is reference data. Only independently extracted assertions count as automated matches.

## Stages 13 and 14 · Profiles, rules and recommendations

- **Profile features.** Birth dates, qualification records and work intervals describe the candidate. Preferred state or department affects ranking. Separate records prevent a single highest qualification from replacing the qualifications the issuer actually asks for.
- **Deterministic rules.** Repeating the same profile, reviewed facts and evaluation clock returns the same result. Evidence ties each check to the original notice. An LLM cannot override a DOB boundary, infer a degree equivalence or settle an unsupported qualification.
- **Boolean logic with uncertainty.** An AND group requires every applicable condition. An OR group can succeed through one valid pathway. Unknown means the evidence is incomplete. An unresolved alternative can prevent a definitive failure.
- **Constraint and content-based recommendation.** Eligibility and open status determine the section an opportunity belongs in. Exact reviewed education alignment and profile preferences contribute points within the section. A deadline or location preference cannot erase a failed mandatory condition.
- **Privacy and evaluation.** The local SQLite profile store is separate from recruitment and retrieval. The fictional test set includes appropriate unknown outcomes, while separate synthetic rules exercise arithmetic and logic edge cases the current reviewed dataset does not cover.

## Stage 15 · Retrieval-augmented generation

- **Loading, chunking and context.** PDF derivatives supply page-specific text. Bounded, overlapping chunks keep nearby context, while the physical page and source hash remain addressable. Only selected chunks fit into the model context window.
- **Embeddings, vectors and search.** EmbeddingGemma represents each text as 768 numbers. Chroma uses an approximate nearest-neighbour index and cosine distance to find top-K passages that point in similar directions. Metadata filters constrain the document scope. Keyword search rewards rare terms and exact identifiers.
- **Hybrid retrieval and evaluation.** Reciprocal rank fusion combines positions from keyword and vector lists. Precision measures relevant pages among returned slots. Recall measures covered reference pages. Hit Rate checks whether a question found any reference page. Mean Reciprocal Rank rewards fetching a reference page first.
- **Routing and tools.** The router uses reviewed SQLite for exact counts and current facts. It calls deterministic personalisation tools for eligibility and recommendations. Semantic search supplies passages for questions the database cannot answer directly.
- **Grounding, faithfulness and citations.** Qwen receives instructions and public evidence in distinct messages, and selects short, exact quotations. The host checks the citations and excerpts against the provided context. Missing support produces abstention. A genuine quote can still be insufficient to establish applicability or current status.

## Stage 16 · Agentic tool calling

- **Native function calls and schemas.** Qwen chooses a registered tool and proposes typed arguments. The Python registry validates those arguments independently and calls a read-only function. The model has no direct connection to SQLite or profiles.
- **Agent state and conditional execution.** The loop records permitted calls and their bounded results. A later call can use an identifier discovered by an earlier one. An optional graph library would make the same transitions explicit as named nodes and edges.
- **Grounding and termination.** Final answers come from executed tool findings and application-generated citation identifiers. Invalid or repeated calls cannot execute again. Execution budgets preserve useful partial results, and the deterministic assistant remains available for failures.
- **Evaluation.** A real sequence is measured from executed calls and their arguments. A matching fact alone is insufficient evidence for a successful agent task if the agent fails to finish. The qualification comparison showed this distinction.

## Stages 17 and 18 · Same-origin app and local events

- **Frontend and backend.** The browser asks the local FastAPI server for JSON via asynchronous fetch calls. GET reads data. PUT replaces a profile or saves tracker state, and POST runs an assistant request or refreshes notifications. FastAPI validates inputs and calls the existing services.
- **State and errors.** The browser holds the selected job and display state in memory. A private SQLite binding restores the local profile after reload. Loading text and timeouts turn failed calls into visible outcomes. DOM text nodes keep dictionary values and model responses inert.
- **Analytics and notifications.** Database and read-model aggregations count consistent reviewed units. A notification's stable key prevents refreshes from duplicating it. A changed deadline invalidates the old reminder and creates a replacement only when the new verified time is in range.
- **End-to-end testing.** Browser automation exercises actual UI events, persistence, live requests and the native local agent. Separate integration tests can move the clock beyond a deadline, simulate a reviewed extension or replace the model with a deterministic test double.

## Stage 19 · Evaluation and production planning

- **Scope and denominators.** Report archived documents, reviewed notices and supported posts separately. An extraction match rate describes attempted fields. Eligibility and retrieval results describe the specific labeled fixtures.
- **Reproducibility.** Check a clean minimal installation, verify the approved database fingerprint and replay against a scratch copy. Use a fixed clock and fictional profile for repeatable UI evidence.
- **Public readiness.** A local profile binding cannot enforce account ownership. A public service needs identity, authorization at request and database boundaries, auditable publication, durable jobs, usage controls and rehearsed recovery. The hosted model boundary should accept only approved public context.
