# Recruitment database · Stage 3 proposal

[SQL proposal](database/proposed_schema.sql) · [Relationship diagram and queries](database/README.md)

All tables below are essential to this proposal. An ID is a SQLite INTEGER primary key unless specified. Foreign keys protect relationships. SQLite uses strict INTEGER and TEXT columns, including JSON serialized as validated TEXT. Columns marked optional accept SQL NULL. For timestamps use fixed-width UTC with six fractional digits. Issuer dates use ISO calendar dates. The writer validates dates, currencies and field-specific payload shapes before SQL writes.

## Observation and identity

### recruitment_sources

A collection source or feed. A publisher can expose multiple feeds, so a free-form source column on every notice would duplicate source identity and configuration.

- `source_id` — Primary key referenced by runs and listings.
- `source_key` — Unique, stable, nonblank TEXT adapter or registry key.
- `publisher_name` — Required TEXT label for the source publisher.
- `listing_url` — Optional TEXT entry URI, separate from observed per-listing URLs.

### collection_runs

One source collection attempt. Retaining runs makes retried and later observations traceable. A latest-only timestamp on the source would lose this history.

- `run_id` — Primary key.
- `source_id` — Required source FK.
- `run_key` — Required TEXT retry identity scoped to a source. Its pair with source is unique.
- `started_at_utc` — Required TEXT collection start.
- `finished_at_utc` — Optional TEXT completion at or after start.
- `outcome` — Required TEXT status. Defaults to running. Other values are succeeded, partial and failed.

### source_listings

An upstream listing identity. Keeping listings separate from observations avoids resetting identity when a headline changes.

- `listing_id` — Primary key.
- `source_id` — Required source FK.
- `source_listing_key` — Required nonblank TEXT upstream identifier or reviewed fallback. Unique within its source.

### listing_observations

A listing as seen during a particular run. A single mutable listing row would overwrite changed or conflicting source information.

- `observation_id` — Primary key.
- `source_id`, `listing_id`, `run_id` — Required INTEGER references. Composite FKs keep both the run and listing in the same source. The run/listing pair is unique.
- `observed_at_utc` — Required TEXT capture time, independent of any published date.
- `observed_url`, `observed_title` — Optional TEXT URI and headline as seen.
- `raw_metadata_json` — Optional valid JSON TEXT. Retains source fields such as API creation time, raw IDs and original dates without introducing nullable columns per source.

### document_contents

One row per distinct byte stream. A hash embedded in each attachment row alone would make shared storage and page metadata harder to maintain consistently.

- `content_id` — Primary key.
- `sha256` — Required unique 64-character lowercase hexadecimal TEXT.
- `storage_path` — Required unique relative TEXT storage locator for preserved original bytes.
- `byte_size` — Required nonnegative INTEGER size.
- `media_type` — Optional TEXT MIME type.
- `page_count` — Optional positive INTEGER count when the document is paginated and inspected.

### source_attachments

An attachment as listed or retrieved in one observation. This table keeps filenames, paths and URLs tied to upstream observations even if several attachments refer to the same bytes.

- `attachment_id` — Primary key.
- `observation_id` — Required listing observation FK.
- `source_attachment_key` — Required nonblank TEXT attachment ID or adapter fallback. Unique with its observation.
- `content_id` — Optional content FK. A discovered but unavailable artifact can have no downloaded bytes.
- `observed_url`, `observed_filename`, `observed_local_path` — Optional TEXT source URI, displayed filename and original local capture path.
- `retrieved_at_utc` — Optional TEXT time when these bytes were obtained.
- `raw_metadata_json` — Optional valid JSON TEXT for original attachment metadata.

### recruitment_notifications

The stable ID for a reviewed recruitment grouping or candidate grouping. A listing or advertisement code alone cannot serve as recruitment identity because amendments and different publishers can repeat it.

- `notification_id` — Primary key.
- `notification_key` — Required unique nonblank TEXT durable reference used by APIs and retrieval metadata. Title, issuer, jurisdiction and advertisement reference are fact slots.

### advertised_posts

One identity per advertised role and organisational scope within a recruitment. A notice-only record would combine posts with different requirements.

- `post_id` — Primary key.
- `notification_id` — Required parent notice FK.
- `post_key` — Required nonblank TEXT stable reference within the parent. Unique with that notice. Source post code and title are evidence-backed facts.

## Evidence, facts and publication

### recruitment_documents

Associates an attachment observation with a notice and its document role. A single document FK on the notice would lose many-to-many links and amendments.

- `recruitment_document_id` — Primary key.
- `notification_id`, `attachment_id` — Required notice and attachment FKs. Their pair is unique.
- `document_role` — Required nonblank TEXT classification such as baseline, vacancy statement, revised corrigendum, or result. Adapter and reviewer validate its vocabulary.
- `link_status` — Required TEXT, defaults to unverified. Verified means an accepted association. Contradicted means credible conflicting evidence. Rejected means reviewed and declined.
- `issued_on`, `published_on` — Optional TEXT dates as signed or officially published, respectively.
- `amends_document_id`, `supersedes_document_id` — Optional same-notice self FKs. They distinguish the changed document from an earlier document replaced by the current amendment.
- `link_note` — Optional TEXT reason and source locator, including conflicting source references.

### recruitment_facts

One candidate or reviewed assertion within a field slot. A wide table would be simpler for fixed fields, but would require separate parallel history and evidence models. Use stable structured field codes and typed payloads to keep this approach queryable.

- `fact_id` — Primary key carried through queries and evidence.
- `notification_id` — Required notice FK for every assertion.
- `post_id` — Optional same-notice post FK. NULL denotes notice scope.
- `recruitment_document_id` — Required same-notice document link that asserted the candidate.
- `assertion_key` — Unique required TEXT repeatable import key.
- `field_code` — Required nonblank TEXT controlled field identity.
- `scope_key` — Required nonblank TEXT stable discriminator, defaults to main. Use it for distinct dimensions or condition groups, never a revision counter.
- `raw_value` — Optional TEXT original spelling or raw extraction.
- `normalized_json` — Optional valid JSON TEXT holding a string, number, group or other documented field shape. Missing and not-applicable states use SQL NULL.
- `extraction_method` — Required TEXT about how the assertion was produced. A successful parse does not imply verification.
- `review_status` — Required TEXT controlled state, defaults to unverified.
- `recorded_at_utc` — Required TEXT ingestion/registration time for this assertion.
- `review_note` — Optional TEXT interpretation, limitation or conflict reason.

### fact_evidence

A locator and excerpt for a given assertion. One quote column on the assertion would lose alternate pages and contradictory evidence.

- `evidence_id` — Primary key.
- `notification_id`, `fact_id`, `recruitment_document_id` — Required INTEGER references. Composite FKs keep the assertion and evidence document under the same recruitment.
- `evidence_key` — Required TEXT stable evidence identifier, unique within the fact.
- `pdf_page` — Optional positive INTEGER physical PDF index, one-based and checked against known page count on insert.
- `printed_page` — Optional TEXT printed label, including Roman numerals where applicable.
- `section_locator` — Optional TEXT clause, table cell, bounding region or unpaginated source anchor. Required when no PDF page is supplied.
- `excerpt` — Required nonblank TEXT verbatim supporting, contextual or contradictory passage.
- `evidence_role` — Required TEXT role. Defaults to supports. Alternatives are contradicts and context.

### fact_selections

An explicit review decision that promotes an assertion into the read model. A selected flag on an assertion would lose the timing and history of those decisions.

- `selection_id` — Primary key and deterministic tie-breaker when selection times tie.
- `fact_id` — Required assertion FK. An insert trigger requires a reviewed state and supporting evidence from the verified, preserved asserting document.
- `selection_key` — Required unique TEXT idempotency key.
- `selected_at_utc` — Required TEXT review clock, at or after assertion recording time.
- `effective_at_utc` — Optional TEXT established effective instant. NULL means unknown.
- `effective_date_raw` — Optional TEXT official date/effect wording, including a date without a time.
- `decision_note` — Required nonblank TEXT explaining the verified selection or unknown decision.

## Review states

- **Verified** — A reviewer checked the value, scope and supporting source. A verified assertion still needs an explicit selection.
- **Unverified** — A candidate awaiting review. Includes the B15 extracted cross-document association.
- **Missing** — The source/sample fails to establish a value. Retain the reason and use SQL NULL.
- **Ambiguous** — Multiple supported interpretations, conflicting sources or uncertain applicability. Keep candidates and show unavailable if selected as the review outcome.
- **Contradicted** — Reviewed evidence undermines this candidate. Preserve its audit record.
- **Rejected** — A reviewer declined the candidate, for example due to a wrong source link or unreliable extraction.
- **Not applicable** — Evidence confirms the field or rule does not apply at this scope. This can mask an inherited default. Use SQL NULL.

Application state is a different concept. Open, upcoming, closed, cancelled and unknown describe a time-dependent opportunity, with verification and applicability prerequisites.

## Logical fact families

- **Notice and post identity.** TEXT JSON values for notice title, advertisement reference, recruiting organisation, title, source post code, department, government type, country, state, description and employment type. Use ISO country/subdivision codes when verified and original labels alongside them. Repeat location facts by stable scope where appropriate.
- **Vacancy and pay.** An integer count or object carrying count status, as-of date, department, location and source category. Keep total and category slots distinct, including reservation axis. Pay level is a source code. Salary/remuneration use decimal money strings or integer minor units with currency, period, minimum/maximum where known and raw text.
- **Dates and application.** Date, local datetime, partial dates, and date ranges preserve precision and timezone. Relative dates carry amount, unit and anchor. Derived exact `application_opens_utc` and `application_closes_utc` string facts enable time filtering only after verification. Separate publication, option edits, payment, interview and exam slots. Store notification and application URLs by role. Fee values preserve currency, units and exemptions. Required documents, instructions and ordered selection stages can repeat by scope.
- **Eligibility.** Age objects may contain min/max years, source DOB limits, inclusivity and a fixed date or referenced event. Alternative education, subjects, marks, specialization, experience and exceptions use small nested groups or typed predicates. Nationality, domicile, language, physical/medical and registration share the predicate structure with distinct codes. Unsupported clauses retain raw text and an unresolved state.
- **Source-specific and unresolved.** Use namespaced fields with documented valid JSON when a source needs an uncommon detail. Never convert missing metadata to false, zero, or a default age/category. Preserve the original source data and evidence alongside normalized values.

## Indexes and optional future storage

Primary and unique keys already index identities and retry keys. The explicit indexes serve listing history, shared content lookup, recruitment-document reverse lookup, repeated fact-slot queries and time-based selection. Composite FKs prevent cross-recruitment evidence from silently entering a fact. Broader analytics indexes and materialized projections should follow measured query workloads. Separate organisation aliases, category registries, page-text caches, profile storage, review queues and vector indexes are future additions when a concrete feature needs them.
