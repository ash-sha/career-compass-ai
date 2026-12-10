-- Stage 3 proposal. Load into an empty SQLite database for design validation.
-- Inputs are collection observations and reviewed recruitment assertions.
-- Outputs are durable identities, scoped facts, and references to original evidence.
-- The caller must enable this pragma before opening any transaction on each connection.
PRAGMA foreign_keys = ON;

-- A source identifies the publishing feed or archive. One organisation can have several feeds.
CREATE TABLE recruitment_sources (
    source_id INTEGER PRIMARY KEY,
    source_key TEXT NOT NULL UNIQUE CHECK (length(trim(source_key)) > 0), -- Internal stable key.
    publisher_name TEXT NOT NULL, -- The collector's display name for the publisher.
    listing_url TEXT -- Optional verified entry point. Individual URLs are preserved below.
) STRICT;

-- Each run identifies one observed source snapshot or collection attempt.
CREATE TABLE collection_runs (
    run_id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES recruitment_sources,
    run_key TEXT NOT NULL, -- Retry the same attempt using the same key.
    started_at_utc TEXT NOT NULL, -- YYYY-MM-DDTHH:MM:SS.ffffffZ, validated by the writer.
    finished_at_utc TEXT, -- NULL when unfinished.
    outcome TEXT NOT NULL DEFAULT 'running'
        CHECK (outcome IN ('running', 'succeeded', 'partial', 'failed')),
    UNIQUE (source_id, run_key),
    UNIQUE (run_id, source_id), -- Composite FK target for source consistency.
    CHECK (finished_at_utc IS NULL OR finished_at_utc >= started_at_utc)
) STRICT;

-- Stable source listing identity survives changed headlines and repeated collections.
CREATE TABLE source_listings (
    listing_id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES recruitment_sources,
    source_listing_key TEXT NOT NULL CHECK (length(trim(source_listing_key)) > 0),
    UNIQUE (source_id, source_listing_key), -- Adapter ID, or a documented fallback key.
    UNIQUE (listing_id, source_id)
) STRICT;

-- One observation per listing per run. Retaining rows preserves contradictory metadata.
CREATE TABLE listing_observations (
    observation_id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL,
    listing_id INTEGER NOT NULL,
    run_id INTEGER NOT NULL,
    observed_at_utc TEXT NOT NULL, -- Retrieval clock, independent of issuer dates.
    observed_url TEXT,
    observed_title TEXT,
    raw_metadata_json TEXT CHECK (raw_metadata_json IS NULL OR json_valid(raw_metadata_json)),
    FOREIGN KEY (listing_id, source_id) REFERENCES source_listings (listing_id, source_id),
    FOREIGN KEY (run_id, source_id) REFERENCES collection_runs (run_id, source_id),
    UNIQUE (run_id, listing_id)
) STRICT;

-- Content identity is format-independent; local storage stays outside the database.
CREATE TABLE document_contents (
    content_id INTEGER PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE
        CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
    storage_path TEXT NOT NULL UNIQUE, -- Durable relative path selected for this content.
    byte_size INTEGER NOT NULL CHECK (byte_size >= 0),
    media_type TEXT, -- E.g. application/pdf or text/html, confirmed from the bytes when possible.
    page_count INTEGER CHECK (page_count > 0) -- NULL for unpaginated or uninspected material.
) STRICT;

-- An attachment observation retains its own ID, URL and name even when bytes are shared.
CREATE TABLE source_attachments (
    attachment_id INTEGER PRIMARY KEY,
    observation_id INTEGER NOT NULL REFERENCES listing_observations,
    source_attachment_key TEXT NOT NULL CHECK (length(trim(source_attachment_key)) > 0),
    content_id INTEGER REFERENCES document_contents, -- NULL while not fetched or unavailable.
    observed_url TEXT,
    observed_filename TEXT,
    observed_local_path TEXT, -- Historical path, which may differ from the content storage path.
    retrieved_at_utc TEXT, -- Clock for downloading these bytes, when known.
    raw_metadata_json TEXT CHECK (raw_metadata_json IS NULL OR json_valid(raw_metadata_json)),
    UNIQUE (observation_id, source_attachment_key)
) STRICT;

-- Use a local stable identifier. Titles, issuer references and geography are versioned facts.
CREATE TABLE recruitment_notifications (
    notification_id INTEGER PRIMARY KEY,
    notification_key TEXT NOT NULL UNIQUE CHECK (length(trim(notification_key)) > 0)
) STRICT;

-- A post key only needs to be unique within a recruitment. Do not key by title.
CREATE TABLE advertised_posts (
    post_id INTEGER PRIMARY KEY,
    notification_id INTEGER NOT NULL REFERENCES recruitment_notifications,
    post_key TEXT NOT NULL CHECK (length(trim(post_key)) > 0),
    UNIQUE (notification_id, post_key),
    UNIQUE (notification_id, post_id)
) STRICT;

-- Many attachment observations can support a recruitment, and one observation can serve several.
-- Link review confirms this document's role for this recruitment. Fact review is separate.
CREATE TABLE recruitment_documents (
    recruitment_document_id INTEGER PRIMARY KEY,
    notification_id INTEGER NOT NULL REFERENCES recruitment_notifications,
    attachment_id INTEGER NOT NULL REFERENCES source_attachments,
    document_role TEXT NOT NULL CHECK (length(trim(document_role)) > 0), -- Controlled labels in writer.
    link_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (link_status IN ('unverified', 'verified', 'contradicted', 'rejected')),
    issued_on TEXT, -- Signed/issued date if stated, as YYYY-MM-DD.
    published_on TEXT, -- Issuer publication date if established. Never copied from collection clock.
    amends_document_id INTEGER, -- Explicit target for an amendable document, within this recruitment.
    supersedes_document_id INTEGER, -- Earlier document explicitly superseded.
    link_note TEXT, -- Reason and exact source locator for the target/link decision.
    UNIQUE (notification_id, attachment_id),
    UNIQUE (notification_id, recruitment_document_id),
    FOREIGN KEY (notification_id, amends_document_id)
        REFERENCES recruitment_documents (notification_id, recruitment_document_id),
    FOREIGN KEY (notification_id, supersedes_document_id)
        REFERENCES recruitment_documents (notification_id, recruitment_document_id),
    CHECK (amends_document_id IS NULL OR amends_document_id <> recruitment_document_id),
    CHECK (supersedes_document_id IS NULL OR supersedes_document_id <> recruitment_document_id)
) STRICT;

-- One assertion/version per row. Both proposed values and unknown states are retained.
-- A slot is notification + optional post + field + scope key. Revisions reuse the same slot.
CREATE TABLE recruitment_facts (
    fact_id INTEGER PRIMARY KEY,
    notification_id INTEGER NOT NULL REFERENCES recruitment_notifications,
    post_id INTEGER, -- NULL means the fact applies at notification scope.
    recruitment_document_id INTEGER NOT NULL, -- Document that asserted this candidate.
    assertion_key TEXT NOT NULL UNIQUE, -- Reproducible idempotency key for extraction/review import.
    field_code TEXT NOT NULL CHECK (length(trim(field_code)) > 0),
    scope_key TEXT NOT NULL DEFAULT 'main' CHECK (length(trim(scope_key)) > 0),
    raw_value TEXT, -- Original representation or original extraction when available.
    normalized_json TEXT CHECK (normalized_json IS NULL OR json_valid(normalized_json)),
    extraction_method TEXT NOT NULL, -- Manual, deterministic parsing, OCR-assisted, etc.
    review_status TEXT NOT NULL DEFAULT 'unverified' CHECK (review_status IN (
        'verified', 'unverified', 'missing', 'ambiguous', 'contradicted', 'rejected', 'not_applicable'
    )),
    recorded_at_utc TEXT NOT NULL, -- Time this assertion was registered, distinct from source clocks.
    review_note TEXT,
    CONSTRAINT status_value_consistency CHECK (
        (review_status NOT IN ('missing', 'not_applicable') OR normalized_json IS NULL)
        AND (review_status <> 'verified' OR
             (normalized_json IS NOT NULL AND json_type(normalized_json) <> 'null'))
    ),
    UNIQUE (notification_id, fact_id),
    FOREIGN KEY (notification_id, post_id) REFERENCES advertised_posts (notification_id, post_id),
    FOREIGN KEY (notification_id, recruitment_document_id)
        REFERENCES recruitment_documents (notification_id, recruitment_document_id)
) STRICT;

-- One fact can cite multiple independent passages. A passage can support multiple facts.
-- A physical page is one-based. HTML/text evidence may instead have a section locator.
CREATE TABLE fact_evidence (
    evidence_id INTEGER PRIMARY KEY,
    notification_id INTEGER NOT NULL,
    fact_id INTEGER NOT NULL,
    recruitment_document_id INTEGER NOT NULL,
    evidence_key TEXT NOT NULL, -- Stable locator key for retrying within the fact.
    pdf_page INTEGER CHECK (pdf_page > 0),
    printed_page TEXT, -- Labels can be Roman numerals or blank.
    section_locator TEXT, -- Clause, anchor, table row/column, or bounding region reference.
    excerpt TEXT NOT NULL CHECK (length(trim(excerpt)) > 0),
    evidence_role TEXT NOT NULL DEFAULT 'supports'
        CHECK (evidence_role IN ('supports', 'contradicts', 'context')),
    UNIQUE (fact_id, evidence_key),
    CHECK (pdf_page IS NOT NULL OR section_locator IS NOT NULL),
    FOREIGN KEY (notification_id, fact_id) REFERENCES recruitment_facts (notification_id, fact_id),
    FOREIGN KEY (notification_id, recruitment_document_id)
        REFERENCES recruitment_documents (notification_id, recruitment_document_id)
) STRICT;

-- Explicit review decisions control publication. A selected missing or ambiguous fact blocks fallback.
-- Unknown effective instants are kept NULL. No publication or collection time is substituted.
CREATE TABLE fact_selections (
    selection_id INTEGER PRIMARY KEY,
    fact_id INTEGER NOT NULL REFERENCES recruitment_facts,
    selection_key TEXT NOT NULL UNIQUE, -- Writer's retry key.
    selected_at_utc TEXT NOT NULL, -- When a reviewer accepted this outcome into the read model.
    effective_at_utc TEXT, -- UTC instant if established or derived via an approved day-boundary policy.
    effective_date_raw TEXT, -- Original effective date or wording, if any.
    decision_note TEXT NOT NULL CHECK (length(trim(decision_note)) > 0)
) STRICT;

-- Structural evidence validation, independent of whether a fact is selected.
CREATE TRIGGER check_evidence_page
BEFORE INSERT ON fact_evidence
WHEN NEW.pdf_page > (
    SELECT c.page_count FROM recruitment_documents AS d
    JOIN source_attachments AS a ON a.attachment_id = d.attachment_id
    JOIN document_contents AS c ON c.content_id = a.content_id
    WHERE d.recruitment_document_id = NEW.recruitment_document_id
)
BEGIN
    SELECT RAISE(ABORT, 'evidence page exceeds known document length');
END;

-- Require an explicit supported decision. An unverified B15 association never becomes publishable
-- by inserting a selection row alone. The reviewer still has to assess the source text itself.
CREATE TRIGGER check_fact_selection
BEFORE INSERT ON fact_selections
WHEN NOT EXISTS (
    SELECT 1 FROM recruitment_facts AS f
    JOIN recruitment_documents AS d
      ON d.recruitment_document_id = f.recruitment_document_id
    JOIN fact_evidence AS e ON e.fact_id = f.fact_id
    JOIN source_attachments AS a ON a.attachment_id = d.attachment_id
    WHERE f.fact_id = NEW.fact_id
      AND NEW.selected_at_utc >= f.recorded_at_utc
      AND f.review_status IN ('verified', 'missing', 'ambiguous', 'not_applicable')
      AND d.link_status = 'verified' AND a.content_id IS NOT NULL
      AND e.recruitment_document_id = f.recruitment_document_id AND e.evidence_role = 'supports'
)
BEGIN
    SELECT RAISE(ABORT, 'selection needs a reviewed assertion and original evidence');
END;

-- Efficient lookups for content reuse, source observations, fact timelines and evidence.
CREATE INDEX observations_by_listing ON listing_observations (listing_id, observed_at_utc);
CREATE INDEX attachments_by_content ON source_attachments (content_id);
CREATE INDEX recruitment_documents_by_attachment ON recruitment_documents (attachment_id);
CREATE INDEX facts_by_slot ON recruitment_facts (notification_id, post_id, field_code, scope_key);
CREATE INDEX selections_by_fact ON fact_selections (fact_id, selected_at_utc);

-- This view exposes the decisions without picking a clock or discarding versions.
CREATE VIEW reviewed_fact_candidates AS
SELECT f.*, s.selection_id, s.selected_at_utc, s.effective_at_utc, s.effective_date_raw
FROM recruitment_facts AS f
JOIN fact_selections AS s USING (fact_id);

-- The writer treats source observations, assertions, evidence and selections as append-only.
-- A slot's newest reviewed decision wins via ordering by selected_at_utc and selection_id.
-- See the parameterized queries for distinct knowledge/effective time cutoffs.
