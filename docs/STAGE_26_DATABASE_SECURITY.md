# Stage 26 database migration and multi-user security

Career Compass AI v0.3 has a PostgreSQL-backed authenticated staging mode. The trusted loopback SQLite workflow remains available for development and collection.

## Verification and reproduction

The private checkpoint is in .local-backups/v0.2-stage26-20261210-SUHXhd. It preserves the working tree, staged and unstaged changes, requirements, notebooks, historical documents, SQLite data, vector index, and embedding cache. The default profile database was absent. The checkpoint contains its checksum manifest and verification notes. All 170 active vector records and their top-five retrieval results matched the earlier checkpoint. Chroma had two pre-existing internal metadata foreign-key violations.

Applied numbered migrations to private PostgreSQL 16, compared every copied row with its snapshot and confirmed identical repeat imports. Preserved stable IDs, nullable values, source observations, review selections, effective times and foreign-key relationships. The copy contained 24 reviewed posts, 267 fact rows, 270 evidence rows, 145 fact selections, 15 shared vacancies and their cached vectors, 304 UKRI host-list entries and 131 named funder entries. Three fictional accounts each had a profile, tracker record, government alert, employer subscription and career alert. Legacy browser credentials were excluded.

SQLite and PostgreSQL matched on the source, notice, post, facts, status, amendment history and eligibility reports. All 48 eligibility cases and their recommendation outputs matched exactly. Career result payloads and rankings matched for the subscribed migrated vacancies. The separate 12-job synthetic career evaluation ran with local EmbeddingGemma and reproduced combined average precision and precision at five of 1.00.

Use a fresh PostgreSQL instance with a private Unix socket directory (mode 0700) and peer auth. Create a database owner for migrations and a separate restricted compass_app login for requests. Configure its local peer map without giving it ownership, role escalation or RLS bypass. CHECKPOINT_WORKSPACE means the workspace directory inside the protected checkpoint. FIXTURES must be a new directory. Install requirements-production.txt and requirements-dev.txt, then run these commands.

    python -m database.postgres.fixtures "$CHECKPOINT_WORKSPACE" "$FIXTURES"
    python -m database.postgres.migrate --dsn "$OWNER_DSN" --recruitment "$CHECKPOINT_WORKSPACE/data/recruitment.sqlite3" --profiles "$FIXTURES/profiles.sqlite3" --watchlist "$FIXTURES/career.sqlite3"
    COMPASS_STAGE26_ADMIN_DSN="$OWNER_DSN" COMPASS_STAGE26_APP_DSN="$APP_DSN" COMPASS_STAGE26_FIXTURES="$FIXTURES" COMPASS_STAGE26_RECRUITMENT="$CHECKPOINT_WORKSPACE/data/recruitment.sqlite3" python -m unittest discover -s tests

The importer refuses network connections. It applies versioned schema changes and transfers records in a transaction, where changes succeed or roll back as a unit. An identical repeat preserves rows. A conflicting snapshot rolls back, so use a fresh target when input changes. Validate storage and memory on larger histories before cutover.

## Compatibility and remaining SQLite paths

SQLite uses single-host files and PostgreSQL runs a server with database roles and concurrent connections. Both modes use the existing eligibility, recommendation, evidence resolution and relevance functions. The thin PostgreSQL adapter binds driver parameters. Qualified joins and explicit null ordering keep shared SQL stable. PostgreSQL identities generate future numeric keys while the import keeps original IDs. Existing integer flags, UTC strings and serialized JSON preserve existing comparisons. The session table uses native timestamps. Foreign keys preserve relationships, unique constraints preserve event identity, and upserts apply repeat changes safely.

The runtime uses short-lived database connections and explicit transaction scope. A future connection pool can reuse connections if owner context is set per transaction. The original registry and collection writes, local workspace initialization, local watchlist SQLite worker, Chroma index and stored PDFs still rely on local paths or SQLite. PostgreSQL full-text and vector search require separate parity checks. Imported shared vacancy vectors are stored once. New watchlists can use deterministic relevance pending an approved embedding worker.

## Account and endpoint boundaries

Authentication verifies identity. Supabase handles passwords and the server verifies confirmed email using the provider user endpoint. A short-lived random cookie is backed by a server-side digest. It uses HttpOnly and SameSite, with Secure on HTTPS. Authorization checks what the verified subject may do. App-side role and entitlement assignments are loaded per request and validated within owned transactions.

PostgreSQL row-level security, or RLS, independently filters private profiles and watchlists to their owner, with linked memberships and records inheriting scope. An administrator cannot use the private endpoints to access another tenant. Only the trusted web backend holds the restricted database credentials. Keep the application schemas out of the browser-facing Supabase Data API and keep remote DB certificate verification enabled.

- **Public** — Named frontend assets, health, reviewed statistics, job browsing and details, and notice browsing. Public statistics exclude private subscription counts and internal processing details.
- **Account** — Session state, registration, sign-in, sign-out, and authenticated deletion under /api/account. State-changing requests require the exact app origin and bounded JSON.
- **User-owned** — Profile, recommendations, eligibility, tracker, government alerts and chat. Job IDs select public recruitment content. Owner identity comes from the session. Assistant conversations are request scoped at the backend and held in the browser page.
- **Career entitlement** — Watchlist page and endpoints, with ownership checked on list, membership, results and inbox operations. Vacancies and vectors are shared by source and shown only to subscribers. Alerts stay private to the owner.
- **Administrator** — Career source proposal, staging and approval with required rights and tested revisions. Pause/resume and review of verified facts require administrator access. Government adapter configuration stays in the operator-managed registry. Live source testing and unattended monitoring are unavailable in authenticated staging.
- **Legacy SQLite only** — Local source inspection and fetching, fixture controls, legacy monitoring controls, daily digest generation and unported worker writes.

The staging API enforces parameterized SQL, same-origin writes, bounded input, no-store headers, content security policy and generic database errors. The staging assistant uses the deterministic source-grounded path. A scripted model response exercised the actual read-only tool dispatcher and owner-bound profile loader without sending profile fields to a model.

## Remaining gates and proposed Stage 27

Live Supabase verification, email delivery and callback configuration, password recovery, provider identity deletion and admin MFA need staging validation. The stage used the real app adapter and session code with fictional provider responses. Profile/account deletion on the application side was verified. Provider identity persists after app deletion. Add account rate limiting, privacy consent and retention workflows, secret rotation and restore testing before onboarding real users.

Two controlled PostgreSQL connections proved same-source mutual exclusion and released the advisory lease after an injected interruption. The PostgreSQL worker still needs atomic job claims, recoverable writes and notification deduplication under retry. Existing opt-ins were preserved in the private checkpoint and unattended monitoring was not activated.

After approval, Stage 27 should prepare role-scoped private object storage, incremental approved-public indexing, hosted AI with a strict public-data boundary, a separate collector role, staging configuration, and verified backup/restore. Require staging evidence for actual authentication, quotas, source freshness, rights, worker recovery and the privacy notice before beta.

[Supabase sessions](https://supabase.com/docs/guides/auth/sessions) · [Supabase Auth configuration](https://supabase.com/docs/guides/auth/general-configuration) · [PostgreSQL row security](https://www.postgresql.org/docs/16/ddl-rowsecurity.html)

## Browser verification

Chrome verified anonymous access to the 24-post catalogue, fictional registration feedback, sign-in with two ordinary users and one administrator, profile and recommendation rendering, entitled watchlist results, denial for the ordinary non-entitled user, the administrator source panel, sign-out and forced session expiry. Checked 1440 px desktop and 390 px mobile layouts. The temporary demonstration server was closed after the check.

[Anonymous desktop](../data/extraction/stage26/desktop-anonymous.png) · [Personalised desktop](../data/extraction/stage26/desktop-personalised.png) · [Watchlist desktop](../data/extraction/stage26/desktop-private-watchlist.png) · [Admin desktop](../data/extraction/stage26/desktop-admin.png) · [Authenticated mobile](../data/extraction/stage26/mobile-authenticated.png)
