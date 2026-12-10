# Career Watchlist v0.2

Install the current dependencies and run the local app from the project folder.

```sh
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m local_app
```

Open [Career Watchlist](http://127.0.0.1:8000/watchlist), or choose **Career Watchlist** in the sidebar. The app binds to loopback. The watchlist uses one local owner workspace at `data/career_watchlist.sqlite3`. Keep that database private. Set `COMPASS_WATCHLIST` to use a separate local file.

## Add and collect an employer

1. Choose **New watchlist**. Add target titles, skills and locations, then save. For example, enter `Data Scientist, Research Fellow, KTP Associate` as target titles.
2. Open **Add employer or another career page**. Enter the official homepage and careers URL you researched. Use the same name, country, employer type and homepage to attach another careers URL to the same employer. Check **Add to active watchlist** or subscribe later.
3. Confirm that the URL belongs to the employer or its official recruitment provider and that its terms permit inspection. Click **Inspect source**. Review its response, page hints and suggested static HTML selectors. Registration alone sends no requests.
4. Open **Configure static HTML adapter**. Save a revision with a selector for repeated listings, a title selector and a detail-link selector. Inspect the browser's page HTML to identify selectors. Use optional field selectors to map fields already on the same page. For example, this JSON maps the optional fields of the saved fixture.

   ```json
   {
     "identifier": ".identity",
     "location": ".location",
     "description": ".description",
     "deadline": ".deadline",
     "application": ".apply"
   }
   ```

   Optional keys include `department`, `country`, `work_mode`, `employment_type`, `required_skills`, `required_qualifications`, `preferred_qualifications`, `experience`, `publication_date`, `salary`, `sponsorship`, `research_funding`, `global_talent`, `closed`, `open`, `empty` and `pagination`. Row fields use selectors relative to a repeated listing. Empty-result and pagination selectors are relative to the page. A stable ID comes from the selected element's `data-job-id` or visible text. An unambiguous ISO date or HTML `datetime` supplies the normalized date, while the visible source text remains in evidence.
5. Click **Preview vacancies**, inspect the sample details, then **Approve configuration** and **Enable source**. Saving a revision requires a new preview and approval. Enable permits manual collection. **Pause source** keeps its records and approval history.
6. Click **Collect now**. Inspect relevant items under **Vacancies**, their source evidence, and the official links. Each source is collected once for all its subscribers. Unsubscribing changes only that watchlist. Relevance points reflect observed text and preferences. Visa statements appear as evidence, with **unknown** when none was collected.

## Import

Download the [CSV header template](../frontend/watchlist-employers.csv) from the dashboard and supply your own official HTTPS URLs. The required columns are `name`, `kind`, `country`, `homepage` and `career_url`. Accepted kinds are `central_government`, `state_government`, `psu`, `company`, `university`, `research` and `autonomous`. Enter country codes such as `GB` or `IN`. Optional interval values are 24, 48, 72 and 168 hours. `notes` and an existing numeric `watchlist_id` are optional. JSON uses an array of objects with the same field names. A batch accepts up to 50 rows and rolls back on an invalid or duplicate row. Imported sources start registered and require their own inspection and approval.

## Inspect failures and run limits

**Recent runs** shows status, time and diagnostic. When collection is restricted or selectors stop matching, review the source. An unexpectedly empty scan preserves old vacancies. Removal requires absence from two complete scans with the current configuration. The source can mark a vacancy closed directly with an explicit mapped statement. The original one-page mode yields up to 40 vacancies. Unvisited pagination or incomplete rows produce a partial result. The manual collector respects the configured due time between actual collections.

The fetcher uses direct HTTPS, validates and pins a public address, verifies TLS, checks robots.txt and enforces time, link and body limits. Redirects must remain on the registered host. It does not execute site scripts, sign in or bypass access restrictions. Stage 21 uses static HTML lists, tables and cards. Stage 22 adds detail pages, bounded pagination and a JSON-LD mode as described below. PDF and provider-specific interfaces for Greenhouse, Lever, Ashby, Workday and SmartRecruiters remain unsupported. Some ATS pages may still work when the registered page provides static HTML and permits access.

```sh
.venv/bin/python -m career_watchlist due
.venv/bin/python -m career_watchlist collect 1
```

The first command is a no-network dry run. The second uses the numeric source ID, with the same approval, bounds and locking as the dashboard. There is no unattended dispatcher. The CSS parser pins are Beautiful Soup 4.13.4 and Soup Sieve 2.7, both MIT.

## Verified fixture demonstration

No new employer URLs were supplied during Stage 21. The actual Chrome demo used explicitly labelled saved HTML fixtures and reserved example-domain links. It registered an employer, configured and approved its career page, collected two vacancies, repeated collection with two known results, and showed evidence, ranking and application links. Chrome checked empty, unsupported and unreachable source states, mobile layout at 390 px, and persistence of the existing government profile with 24 reviewed posts. Chrome reported zero runtime and API HTTP errors. The application link target was verified in the browser. No fixture link or employer site was fetched.

[Desktop fixture screenshot](screenshots/watchlist-fixture.png)

Run the repeatable fixture browser check with a fresh temporary workspace. Leave the fixture server running in the first terminal while executing the browser check in the second one.

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m tests.watchlist_demo --workspace "$(mktemp -d)"
```

```sh
.venv/bin/python -m tests.browser_watchlist
.venv/bin/python -m unittest discover -s tests -q
```

All 108 automated checks passed, including the 94 prior tests. Watchlist and government SQLite integrity and foreign-key checks passed. The government file was byte-identical to the checkpoint, and all 170 Chroma embeddings and tested top-five result orders matched.

The next milestone is to import your preferred list, then pilot a small set of those official sources. Prioritize a second adapter only after seeing the real list. Keep immigration decisions, public access and outbound alerts outside that pilot.

## Stage 22 adapters and live sources

The [live pilot report](STAGE_22_LIVE_PILOT.md) describes the seven registered sources and the two collected employers. The saved pilot configurations are readable examples in [pilot_sources.json](../career_watchlist/pilot_sources.json). Use them as selector references. The file also contains the initial watchlist preferences.

- **Static HTML.** Select this adapter, then fill the row, title and detail selectors. Under **Detail fields and limits**, supply a `detail_fields` object and set `max_details` to 1–5. Use `max_pages` for up to three listing pages and `max_vacancies` for up to 40 records. Add a CSS selector for the specific next-page anchor in the optional fields, or use the default `a[rel=next]`. Details and pagination stay on the registered HTTPS origin. Separately verify and register additional official origins.
- **JobPosting JSON-LD.** Select this adapter when inspection detects standalone JobPosting data or a JSON-LD graph. Leave HTML row, title and detail selectors empty. Preview the records, check the explicit field evidence and approve the revision only if the sample makes sense. JSON-LD was verified with saved test data. The live pilot used HTML.
- **Website-specific mappings.** The advanced JSON supports `date_format`, `detail_attribute`, `identifier_attribute` and `application_attribute`. This lets the HTML adapter read a safe link directly from rendered Engage ATS markup without executing its scripts. Results can capture a short explicit sponsorship, right-to-work or research-funding statement from the selected detail text. Inspect the evidence before interpreting it.
- **Unsupported sources.** A landing page may point to a different platform, or pagination may require JavaScript. Treat it as configuration required or unsupported, and verify the provider relationship and access terms before registering another origin. Restricted site policies stay visible in **Recent runs**. A successful HTTP response alone does not establish vacancy coverage.

Detail pages use a bounded in-memory cache. Later visits can revalidate expired entries using ETag or Last-Modified when the server supplied them. The explicit one-off pilot repeat was available through `collect <id> --pilot-repeat` after an initial usable collection, with the short per-source cooldown still enforced. It does not enable scheduled runs.

## Stage 23 onboarding and pagination

1. Register the employer's official careers URL and inspect it. Review linked platforms separately. A linked domain is a lead for verification and must be registered and approved separately before fetching.
2. Open **Configure adapter**. Choose static HTML or JobPosting JSON-LD and review the proposed selectors. In advanced JSON, `listing_url` may select a different path on the same approved origin. `request_timeout` is capped at 12 seconds. Keep the existing URL if it already contains the listings.
3. Use **Preview candidate** to see the sample without changing the active configuration. Check completeness, source evidence, counts and remaining pages. Save a revision, preview it and approve manually when satisfied. **Restore approved revision** restores an earlier approved configuration for explicit re-enabling when a trial fails.
4. For static next-page URLs, map the specific next anchor with the optional `pagination` selector, or leave it blank for `a[rel=next]`. Set `max_pages` to 1–3. If a public GET interface documents page, offset or cursor parameters, choose that `pagination_mode`, set `pagination_parameter` and select its rendered control. Use `pagination_attribute` to read the token. The collector validates the token, stops on repeats and follows only same-origin URLs. Leave script-only controls such as the sampled Strathclyde button unsupported.
5. For detail sampling, set `prioritize_details` to `true` and supply `detail_fields` and a small `max_details`. The private watchlist preferences rank which details to fetch first. Listing rows remain visible when their details are outside the budget. Evidence reports which page supplied each field.
6. Edit **Title aliases (JSON)** in watchlist preferences. For example, map `{"AI Engineer":["Artificial Intelligence Engineer"]}`. An alias applies only to a selected target role. The results distinguish title evidence from description or skill evidence.

[Stage 23 live previews and pagination evaluation](STAGE_23_ONBOARDING.md)

## Stage 24 career intelligence

Use **Refresh local semantic matching** after changing your career interests. Filter vacancies by relevance, funding, sponsorship or UKRI host-list evidence. Open **Vacancy details** for weighted factors and independent research and visa evidence. [Stage 24 guide and evaluation](STAGE_24_CAREER_INTELLIGENCE.md)

## Stage 25 monitoring

Opt in only approved sources under **Source monitoring and health**. Use **Daily monitoring and notifications** for local alerts, date reminders and the saved digest. [Exact scheduler commands and verification](STAGE_25_MONITORING.md)
