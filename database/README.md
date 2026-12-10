# Stage 3 · Universal recruitment database proposal

This design uses SQLite for one local relational recruitment catalogue. It preserves the boundary between a source observation, downloaded bytes, a recruitment, and a post. The Stage 2 counts describe the source snapshot. Neither the counts nor the temporary test rows establish how many recruitment opportunities SSC published.

Run `python3 database/validate_design.py` from the repository root. It executes [the proposed schema](proposed_schema.sql) in memory using the Stage 2 fixtures. The production database, collection adapters, extraction, eligibility assessment, and frontend integration belong to later stages.

## Relationships

```mermaid
erDiagram
    RECRUITMENT_SOURCES ||--o{ COLLECTION_RUNS : runs
    RECRUITMENT_SOURCES ||--o{ SOURCE_LISTINGS : identifies
    COLLECTION_RUNS ||--o{ LISTING_OBSERVATIONS : records
    SOURCE_LISTINGS ||--o{ LISTING_OBSERVATIONS : observed_as
    LISTING_OBSERVATIONS ||--o{ SOURCE_ATTACHMENTS : contains
    DOCUMENT_CONTENTS o|--o{ SOURCE_ATTACHMENTS : byte_identity
    SOURCE_ATTACHMENTS ||--o{ RECRUITMENT_DOCUMENTS : associated_as
    RECRUITMENT_NOTIFICATIONS ||--o{ RECRUITMENT_DOCUMENTS : has
    RECRUITMENT_NOTIFICATIONS ||--o{ ADVERTISED_POSTS : advertises
    RECRUITMENT_NOTIFICATIONS ||--o{ RECRUITMENT_FACTS : scopes
    ADVERTISED_POSTS o|--o{ RECRUITMENT_FACTS : optionally_scopes
    RECRUITMENT_DOCUMENTS ||--o{ RECRUITMENT_FACTS : asserts
    RECRUITMENT_DOCUMENTS ||--o{ FACT_EVIDENCE : locates
    RECRUITMENT_FACTS ||--o{ FACT_EVIDENCE : cites
    RECRUITMENT_FACTS ||--o{ FACT_SELECTIONS : reviewed_in
    RECRUITMENT_DOCUMENTS o|--o{ RECRUITMENT_DOCUMENTS : amends
    RECRUITMENT_DOCUMENTS o|--o{ RECRUITMENT_DOCUMENTS : supersedes
```

The [data dictionary](../DATA_DICTIONARY.md) describes all 12 MVP tables and value shapes. The 8 observation and identity tables establish where bytes and recruitments came from. The other 4 link documents, assertions, evidence and review selections. Organisation names and geographic classifications start as structured facts. Organisation aliases, materialized reports, per-page text caches, review queues, user data and embeddings can get separate storage when they need independent lifecycles or query performance.

## Identity, idempotency and integrity

An adapter supplies a stable source key, a collection run key, and a listing key. Prefer an upstream ID. When one is absent, document the source-specific identity rule and keep any candidate collisions for review. Preserve each run's original title and metadata. Attachment identity is scoped to its listing observation and uses the original attachment ID or a documented stable fallback. URL, filename, advertisement reference and title can change or repeat.

A SHA-256 identifies preserved **bytes**. The first stored path is a retrieval location, while each observation can carry its own URL, filename and original path. Several observations can refer to the same content. A reused URL can refer to new bytes in a later run. The two misleading Selection Posts headlines from Stage 2 stay attached to their original observations. Associate content with a recruitment only after inspecting the PDF.

Allocate durable notification and notice-scoped post keys. Reconcile postings using reviewed organisation, role, department, period, explicit references and source post codes where available. Never merge posts by title or by a bare post code. Start with one transaction per import unit. Bind SQL parameters, turn on foreign keys on every connection before starting transactions, and use constraint-backed idempotency keys. A retry with the same key and different payload is a conflict to review. An independently scheduled run uses a new run key.

SQLite constraints verify identities, cross-source and cross-recruitment references, required columns, valid JSON and positive page numbers. They cannot settle substantive requirements or trust an original link automatically. The later writer validates ISO calendar dates, IANA zone assumptions, known field shapes, page-locator forms, allowed scope keys, amendment-link cycles, and evidence content. Append corrections and review selections instead of editing previously selected assertions. The SQL proposal uses insert-time checks. Enforcing an append-only writer or adding update guards is a production integration decision.

## Reviewed facts, scope and clocks

A single fact slot is `notification + optional post + field_code + scope_key`. A fact row records one original or amended assertion for that slot. The default scope is `main`. Use a stable distinct key for a second vacancy breakdown, selection stage, relaxation, or conditional event. Choose scope keys based on the subject of the fact so a revision replaces the same slot. A notice-level default is inherited by each post. A selected post-level decision overrides the same slot, including a reviewed unknown or a confirmed nonapplicable requirement. A requirement scoped to particular posts stays on those posts. Keep its conditions within the structured value. Do not append a second unrelated value to the same slot.

Verification describes an assertion. Selection is a separate append-only review decision. Keep unverified and contradicted candidates outside the effective projection. If conflict undermines an existing selection, make a new evidence-backed ambiguous decision for the affected slot so the old value does not quietly remain current. A selected unknown override also blocks inheritance. To restore notice inheritance, a reviewer should explicitly select the applicable replacement at post scope in the MVP. A dedicated restore-inheritance operation is deferred.

Evidence links multiple quoted passages/register rows to a single fact and stores the original attachment, content hash, physical page, printed label and optional section or table locator. For unpaginated text/HTML keep an anchor or paragraph locator and original preserved bytes. The selection trigger requires supporting evidence against the asserting document and a verified document association. Multiple cited documents can supplement it. Extraction validation determines shape, and the reviewer determines whether the source supports the fact and its scope.

Keep source observation/download time, issuer signed date, source publication date, assertion recording time, reviewer selection time and official effective date separate. Preserve unknown effective dates as NULL. Store source local date/time and time precision in the event value. An exact, timezone-qualified instant has a separate normalized UTC slot for opening/closing queries. A date-only event needs an explicit issuer timezone and approved date-boundary convention before it becomes an exact instant. For UTC instants use YYYY-MM-DDTHH:MM:SS.ffffffZ so comparisons are lexical and chronological. Captured timestamps never become issuer dates. Store month/range/relative events in their original precision, and use an anchor reference for relative deadlines.

## Current and historical queries

[facts_as_of.sql](facts_as_of.sql) binds two clocks and an optional notice ID. For a current reviewed display, bind both clocks to now and set `require_known_effective=0`. Each slot resolves to the latest applicable explicit selection, with known future effective dates excluded. An unknown effective time stays visible on the chosen row. For exact effective-time queries, use strict mode. An undated selected revision returns unknown rather than substituting the prior value. For “what did the app know then,” also move the knowledge clock back to that instant. To reconstruct a date with later evidence, hold knowledge at the present and move the effective clock back. Review order records accepted decisions about a slot. Importing an older document later does not justify selecting it over an established authoritative value.

- **Notifications and posts.** Resolve reviewed notice titles from `subject_post_id IS NULL` and `field_code='notice_title'`, then join `recruitment_notifications`. List posts from `advertised_posts` for the notice and project their resolved titles, status and fields. Unselected draft identities can remain available to reviewers.
- **Organisation / government type.** Filter resolved `recruiting_organisation`, `department` or `government_type` on the relevant scope using bound values. Use the normalized identity for filters and the original source label for display.
- **Qualifications, deadlines and age.** Filter effective post slots by `education`, `qualification_cutoff`, `age_band`, `maximum_age`, `age_relaxation`, or the applicable timestamp/event slots. Return the source reference and availability. Additional unresolved band or exception slots remain visible.
- **Currently open.** Compose [application_status.sql](application_status.sql) after `WITH effective AS (<facts_as_of.sql query>)`, with strict mode and an explicit UTC time. Filter the resulting status to `open`. It requires a known active recruitment plus verified and comparable instants. An effective cancellation at notice scope overrides a post's active state. An explicit post cancellation affects that post. An absent listing, relative deadline, conflicting interval or unknown timing does not establish an open window. Closing is exclusive at the approved cutoff instant.
- **Evidence.** Select `fact_evidence` by bound `fact_id` and join `recruitment_documents → source_attachments → document_contents`. Return the document hash, observed URL, original excerpt, and selected page locator. Keep conflicting/context passages in the audit response.
- **Original and amended values.** Filter `recruitment_facts` by notice/post, field and scope, then left-join `fact_selections` and source documents. Order by recording and selection timestamps for the system timeline, and show issuer/effective dates separately. Unselected candidates remain visible in this history.
- **Review backlog.** Filter assertions with `unverified`, `ambiguous` or `contradicted`, and independently inspect unverified/contradicted document links. Missing slots are actionable only when collection or verification can fill them. A rejected candidate retains its reason.

For example, the runtime composition for application status is parameterized. The SELECT files here end without semicolons so they can also be used as CTEs.

```python
# Read the two versioned SELECTs and bind both clocks as data.
query = "WITH effective AS (" + facts_select + ")\n" + application_select
# Use strict effective timing because this query makes a claim about openness.
rows = connection.execute(query, {
    "notification_id": None,
    "known_at_utc": now_utc,
    "effective_at_utc": now_utc,
    "require_known_effective": 1,
}).fetchall()
```

## Applying the Stage 2 evidence

With [the Stage 2 fixtures](../exploration/ssc_reference_fixtures.json), notification-level facts are stored once. This walkthrough loads all 53 assertions and their original page locators. Test review timestamps are synthetic, so the fixture run does not assert when the application learned any historical fact.

- **CBDT Income Tax Inspector.** Source row 8 provides title, department and Group C. The amended Group B belongs in the same post/classification slot, backed by the revised corrigendum p. 1. B15 from the later vacancy statement has evidence and the unverified fact status. It receives no effective selection.
- **DGFT Section Head.** Two values in the post Pay Level slot preserve 7 and 6 with separate documents and pages. The amended level stays independent of a monetary scale. Without an independently supported new scale, the old level's amount does not automatically apply to the new level.
- **Statistical Investigator Grade II.** The original §8.2.1 education slot stores the degree, Statistics and duration requirements. The amended value carries recognized institution and one-of disciplines. A reader can inspect both options in history. JSO's separate bachelor's-plus-Maths or bachelor's-with-Statistics pathways are additional source examples in the Stage 2 report, with no invented JSO fixture post.
- **MTS.** Its usual age band and explicit DOB range are verified. A different band for unspecified departments stays an ambiguous, separate scope. Missing vacancy count has SQL NULL as its normalized value. A matching engine would treat an unresolved mandatory condition as unknown.
- **Havaldar.** The source-specific age and PET/PST rules are scoped to this post. The 1,075 vacancy count has a tentative status and an annexure locator. The common Matriculation requirement and deadline are inherited.
- **Stenographer Grades C and D.** Each has its own post ID, age/DOB and WPM. They share the original application dates and qualification cut-off. A Grade D civilian-employee condition requires the verified post group, service duration and closing-date reference. Allocation results have a lifecycle role and produce no new posts.
- **Accounts Officer.** Four vacancies and Pay Level 7 tie to the source, while the application deadline stays missing and the two-month Employment News rule remains recorded. Five years in cash/accounts/budget is a different requirement from five years in grade. Keep the analogous-post alternative, exam/training branches and exclusion clauses with review notes if grouping remains uncertain.

For qualifications, use a small JSON tree within an otherwise relational fact. A group has `all` or `any` and a set of children. A leaf has a controlled predicate, typed comparison/value and optional reference event. A conditional node can wrap an applicant category or a post condition and the rule that applies. Store an exception as an explicit condition with its effect, or preserve its original text with an unresolved review status. No rule evaluator is part of this stage. For example, JSO's first branch groups bachelor's and school Maths ≥60%, and the second groups bachelor's and degree-level Statistics. The two branches sit under `any`. Accounts Officer would group cadre alternatives and qualification/experience under `all` only when their sourced interpretation has been confirmed.

## Amendments and effective state

The CGL 26 June link amends the 9 June baseline and supersedes the 25 June document. Preserve the earlier amendment's conflicting reference date in its link note. Complete a partial amendment by asserting changed slots, adding supporting passages and then selecting the verified values together in one transaction. The signed date remains distinct from effective time. In the original, the closing date applies at notice scope. The revised document changes selected posts' pay, qualification or classification, a centre slot, and a conditional option event. Other slots retain their previous decisions.

- **Deadline extension.** Replace only the appropriate application, payment or correction slot. Keep its original evidence and precise effective date where known.
- **Qualification/pay change.** Review and replace the corresponding post slot. An amendment to one post does not replace other posts' rules.
- **Vacancy revision.** Match post, region, category, count type and snapshot scope before selecting. Preserve tentative and final contexts without double-counting horizontal groups.
- **Cancellation.** Record verified lifecycle state at the right scope. Missing pages, source outages and historical closed windows carry different meanings.
- **Conflict or unverified target.** Retain candidates and documents. Do not select an unverified association. If the current value is no longer trustworthy, select a reviewed unknown with evidence and note which claims conflict. Original facts remain queryable.

## Beyond SSC and downstream access

Design assumptions for additional sources are format-neutral. A Tamil Nadu board may supply HTML, Tamil or bilingual text, different IDs, regional categories and deadlines. None of those are assumed to impose a specific actual rule. Store original Unicode labels, validated source-scoped category codes, source-specific criteria and URI/section evidence. Public institutions and other countries can supply different jurisdiction, currency and application procedure values. Department identity is a filter in the shared database. New adapters populate the same observation model.

A future eligibility engine reads reviewed age, qualification and experience rules for a stable post. Recommendations use reviewed status and matching outcomes. Analytics count live posts by source/jurisdiction and valid vacancy dimensions. Alerts compare reviewed deadline selections. Universal chat can use resolved SQL facts, personalized chat can join consented matching outcomes, and job-specific chat can query a post and its applicable document links. Chroma metadata should include stable notification/post keys, attachment/content identifiers and page locators. SQLite needs no embedding column. Agent tools can read this same projection and submit review candidates, subject to a later authorization design.

## Verified outcome and remaining decisions

The in-memory run mapped 8 posts, 9 documents and 53 evidence rows with all fixture statuses preserved. It tested CGL Level 7 before the reviewed amendment and 6 after it, the inherited deadline, unknown official effective timing, B15 exclusion, content reuse, invalid references, duplicate keys, out-of-range pages and temporal application boundaries. SQLite integrity and foreign key checks passed. Synthetic active/cancellation and UTC-boundary cases exercise behavior only.

Historical replay covers selected facts, with document-link review history and separate adjudication of all rejected decisions deferred. The proposal leaves field-specific payload validation, local date/time boundary policies, linked document review procedures, official visibility policy for unknown effective dates, complete per-source identity/crosswalk rules and indexing against production query volumes for the next applicable stage. Porting to PostgreSQL uses equivalent composite references and window functions, native `jsonb`, identity keys, `date`/`timestamptz`, and PostgreSQL-specific trigger and JSON syntax. Keep explicit raw text, evidence and precision through conversion.

## Stage 4 approval scope

After approval, implement the source registry contract and a small reviewed source list. Register SSC as an offline snapshot source first and verify its official listing and attachment reference paths when live access is allowed. Select at most one Tamil Nadu candidate for verification. Record source identifiers, jurisdiction, URL provenance, adapter placeholder/ownership, enablement, cadence and run status expectations. Test configuration parsing and rejection of duplicate keys or incomplete enabled entries. Leave live collection, scheduling, evidence import and production database creation to the corresponding approved stages.
