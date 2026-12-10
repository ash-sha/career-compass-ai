# Technical interview preparation

## Four versions of the project explanation

**30 seconds.** I built a local recruitment assistant for SSC and TNPSC. It collects official documents, preserves the source of each reviewed requirement, and checks fictional profiles with deterministic Python rules. A browser dashboard provides recommendations, deadline reminders and citations. Local Qwen can retrieve supporting quotes and select read-only tools for multi-step questions.

**One minute.** Career Compass AI is a local MVP for comparing government recruitment notices with a user profile. The pipeline keeps source observations separate from unique PDF content, then extracts text by page, uses bounded OCR when necessary and creates reviewable draft facts. Explicit review determines what enters the current SQLite read model. Eligibility is deterministic, so an unspecified requirement can remain unknown. The assistant uses SQLite for exact facts and a bounded Chroma index for selected public pages. I tested the complete browser flow, including a native Qwen call that obtained recommendations and then used a returned post code to look up its deadline.

**Two minutes.** I started with two different publisher interfaces, an SSC API and TNPSC HTML. Adapters produce one common contract. The downloader validates content and SHA-256 fingerprints separate observation identity from byte identity. Page artifacts preserve embedded text, OCR and physical page numbers. Regexes handle explicit formats. Optional Qwen JSON handles less regular extraction, with source quotes and field types validated before a draft is stored. Reviewed selections retain both the effective time and the date the project learnt the fact. Eligibility reads that model and returns explicit uncertainty, while preference weights sort within eligible groups. The assistant takes a short SQL route for exact questions and a retrieval route when a cited passage is needed. Native tool calling uses a bounded loop and allowlist for dependent questions. In small fixtures, all 48 expected eligibility outcomes matched across fictional profiles and five of six live agent tasks completed. The data and evaluation are limited, so the project claims a local, measurable demonstration.

**System design.** The interfaces are an adapter contract, validated page artifacts, reviewed SQLite read models, typed personalisation outputs and same-origin JSON. The pipeline can retry or rerun without discarding historical evidence. The local API opens recruitment data read-only and routes private writes to the profile database. The vector index is derivative and model-specific. Typed predicates and selection history drive factual outputs; Ollama is a local language component. Model failure degrades to deterministic answers. A broader system would isolate ingestion from serving, enforce authentication, add observable review queues and measure quality before widening automation.

## Engineering questions and answers

### Python, collection and ETL

1. **Why Python?** The same language handles file processing, validation, rule evaluation and HTTP serving. Most data engineering depends on standard modules; external binaries do PDF rasterisation and OCR.
2. **What is an adapter in this project?** It translates publisher-specific input into common metadata. SSC and TNPSC differ in discovery, but downstream collection expects the same listing and attachment structure.
3. **How does SSC pagination work?** The live adapter requests bounded pages of JSON and honours an explicit page and listing limit. The local snapshot route selects known listing IDs from CSV catalogues.
4. **What changes for HTML collection?** TNPSC uses table rows and same-host PDF links. The adapter preserves an observed registration window as metadata and keeps an addendum attached to its listing.
5. **How do you limit requests?** The common opener confines requests to the official host, checks robots policy, keeps TLS verification enabled and enforces pacing and budgets.
6. **What did the 304 demonstrate?** A saved live SSC run received an unchanged response and reused the verified local blob. The later offline replay merely reused local artifacts and needed no HTTP.
7. **Why hash the entire PDF?** SHA-256 describes the bytes rather than file name, title or URL. This identifies duplicate contents and detects new bytes at the same address.
8. **Why keep duplicate observations?** Two listings can independently establish where a file was cited. A shared blob avoids redundant storage while preserving each observation.
9. **How does a replay differ from a fresh run?** It consumes saved collection metadata and bytes. Stable keys and recipe-aware caches avoid duplicate writes for the same result.
10. **When is OCR needed?** Poppler first attempts embedded text. Selected pages with insufficient embedded text can receive bounded Tesseract OCR under the run's budget.
11. **Why keep physical page numbers?** Printed page labels may be absent or repeated. A one-based physical PDF page still lets a reader locate evidence reliably.
12. **How do you classify recruitment documents?** The classifier looks for evidence in opening pages, preserving types such as notices, amendments and results. Unknown remains an available class.
13. **Why combine rules and an LLM?** Rules handle clearly labelled dates and identifiers. Local extraction can propose facts from less regular text. The two routes share validation and provenance.
14. **What does structured JSON improve?** It lets code validate keys, types and scopes. A JSON response can still contain incorrect assertions, so structure is only one gate.
15. **How do you validate an extracted claim?** Check field shape, approved date parsing, physical-page evidence and any required post scope. Store it as a draft until review.
16. **What failures appear in a run summary?** Network problems, incomplete derivatives, rejected claims and partial storage are reported separately. A usable notice can coexist with an incomplete document in the same run.

### SQLite, review and personalisation

17. **Why SQLite for the MVP?** It supplies transactions, foreign keys, parameterized queries and reproducible local files with little operational overhead.
18. **What is the difference between a source listing and a recruitment post?** A listing is an observation on a publisher's site. A notice may advertise several distinct posts, or an observed document may advertise none.
19. **How do you preserve provenance?** Join source, listing, observation, attachment, document link, fact and evidence. The evidence includes a physical page and exact excerpt.
20. **How do amendments work?** Store the amendment link, preserve the original fact, and record an explicit reviewed selection for a revised value. Some amendments still lack reviewed effects.
21. **What is the difference between known time and effective time?** The first tracks when a fact entered review knowledge. The second determines when it applies. The two clocks make historical questions reproducible.
22. **How do transactions help?** A review write should preserve related evidence and selections as a consistent unit. Transaction rollback and stable identity protect retries.
23. **Can an open flag be inferred from publication?** No. The read model needs reviewed application evidence and checks the relevant clock. Unknown remains a first-class status.
24. **Why use deterministic eligibility?** It makes boundary conditions and uncertainty inspectable. The same inputs and reviewed rule versions produce the same result independently of model phrasing.
25. **How do you handle AND and OR?** AND requires each applicable condition. OR can pass through a verified alternative. Unknown is retained when it could change the result.
26. **What does potentially eligible mean?** Some reviewed checks support the match and unresolved conditions remain. No fixture outcome was definitively eligible.
27. **How do you avoid overlapping experience counts?** Evaluate relevant periods according to reviewed constraints and count the union of overlapping intervals.
28. **Why preference ranking instead of collaborative filtering?** The dataset has no reliable behavioural histories. Explicit user preferences provide interpretable weight contributions.
29. **Why separate eligibility from ranking?** A preference score changes sort order. It does not make an unsupported or closed opportunity eligible.
30. **How does local profile isolation work?** The server binds an HttpOnly cookie to a record in a separate private SQLite file. The local MVP is designed for a trusted computer, with no production authentication.

### RAG, tools and evaluation

31. **Why page-aware chunking?** It preserves the locator needed to verify a retrieved passage. A stable identifier and hash also help reuse chunks safely.
32. **Which model creates embeddings?** EmbeddingGemma creates the active 768-dimensional vectors. Qwen handles local generation and tool-call selection.
33. **Why Chroma?** It provides persistent local vector storage, metadata filtering and cosine-distance search. The project uses a separate active collection with verified embedding configuration.
34. **How do keyword and semantic retrieval differ?** Keyword scoring is strong on notice codes and exact terms. Semantic retrieval helps match related language even when exact terms differ.
35. **How does hybrid retrieval combine them?** Reciprocal rank fusion rewards a result when either ranking places it near the top. It does not treat raw scores from different methods as comparable.
36. **Why is keyword the current default?** All methods hit the relevant page for the eight answerable cases at top five. Keyword's mean reciprocal rank was highest on that identifier-heavy sample.
37. **How do you handle hallucinations?** Exact facts come from structured read models. Document generation must cite supplied IDs and return accepted quotations. Unsupported answers can abstain.
38. **What makes the tool loop agentic?** Qwen can choose the next tool after seeing an earlier result. In the recommendation demonstration, the returned post code became a later tool argument.
39. **What does the allowlist protect?** The executor validates the function and parameter names and supports only read-only actions. A request to modify a profile or execute arbitrary SQL cannot be delegated to the model.
40. **Why one agent and a Python loop?** A small number of tools and state transitions fit explicit functions and budgets. The installed Qwen model supported native calls, and LangGraph was absent from the environment.
41. **How do you stop the agent?** Bound calls, elapsed time, context and retries. Suppress repeat calls. Return a partial answer when useful results exist, or fall back when appropriate.
42. **What failed in the comparison case?** It fetched the two intended qualifications but continued with unnecessary evidence calls and malformed output. The report preserved the useful facts and marked the workflow partial.
43. **How can an LLM answer remain safe with a private profile?** Application code supplies the deterministic check result, with the scope bound to the session. The raw profile stays outside model context.
44. **What is a prompt injection risk in recruitment RAG?** Source text can contain instructions that look model-directed. Treat it as untrusted data, require valid evidence IDs and enforce tool policy outside the prompt.
45. **How are browser requests validated?** The loopback server checks parameters, JSON and same-origin state changes. Browser rendering uses DOM text and validates outbound link schemes.
46. **Why keep the existing JavaScript?** It already housed the intended layout and interactions. The new API adapter could wire up those controls without adding a frontend framework.
47. **What is measured in retrieval evaluation?** Physical document-page relevance measures precision and recall at K, hit rate and reciprocal rank. The sample size does not support a broad accuracy claim.
48. **Why separate extraction coverage from matching correctness?** An extractor may be correct on attempted fields while leaving others missing or outside its current coverage.
49. **How did you test the complete system?** Unit and integration tests check rules, replay, privacy, API and deadline transitions. Actual Chrome checked the local UI and native agent; real and mocked cases were reported separately.
50. **What would you improve for scale?** Expand reviewed requirements first. Then separate ingestion from serving, add operational monitoring and review capacity, and evaluate retrieval across more publishers, languages and dates. Multi-user authentication and deployment would need their own design.

## Honest follow-up answers

The first improvement is review coverage. SSC and TNPSC samples demonstrate different layouts and rules, but five reviewed notices cannot support broad eligibility claims. More source data alone would not fix the unresolved mandatory conditions. Improve review tooling and hold-out extraction evaluation first.

The assistant index is a small representative collection, and the agent makes occasional unnecessary calls. Profile data and the application remain local. Scheduling is implemented and configured manual-only. The [evaluation report](docs/FINAL_REPORT.md) separates measured results from the [future roadmap](docs/ROADMAP.md).
