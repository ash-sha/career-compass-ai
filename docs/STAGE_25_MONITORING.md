# Stage 25 local monitoring and v0.2 completion

Open the [private Career Watchlist](http://127.0.0.1:8776/watchlist) and select **Research and AI pilot**. Expand **Daily monitoring and notifications** to review results, upcoming application dates and alerts. **Source monitoring and health** shows the shared due plan, current coverage, last attempt, last complete run and next due or retry time. All collected vacancies remain available below the daily overview.

## Turn on local monitoring

1. For an employer source, inspect its official URL, test and approve a configuration, and enable the source. Open its **Monitoring settings**. Confirm the terms allow periodic access, set the interval and retry limits, and opt in. Acknowledge partial coverage only when it is acceptable. An approval revision change requires a new monitoring opt-in.
2. Use **Preview due sources** before starting the worker. **Run due sources now** dispatches one bounded tick without overriding source eligibility, retry or overlap rules. Use the existing per-source manual collection action for a single eligible employer.
3. Run the local scheduler in a terminal. Stop it with **Ctrl+C** or send SIGTERM to that process.

   ```sh
   .venv/bin/python -m career_watchlist monitor dry-run
   .venv/bin/python -m career_watchlist monitor once
   .venv/bin/python -m career_watchlist monitor loop --poll-seconds 60
   ```

The foreground worker and web server are independent. If you close the browser or stop only the web server, a running worker still uses the local SQLite workspace. It stops making requests while the machine is asleep or off. On resumption the next tick checks each overdue source once and does not replay all missed intervals. The worker releases its lock on exit and finishes bounded work already in progress before a graceful stop. No operating-system startup service is installed.

The equivalent reviewed command for a source in the pilot is:

```sh
.venv/bin/python -m career_watchlist schedule employer 2 enable --hours 24 --retry-hours 6 --confirm-terms
.venv/bin/python -m career_watchlist schedule employer 2 disable
```

Get the IDs from your own dry-run plan. Add `--allow-partial` only after reviewing incomplete coverage. An optional `--initial-check` permits one initial scheduled check at least one hour after the previous usable collection. The recurring interval still applies afterward. A weekly official reference opt-in uses `schedule reference ukri enable --hours 168 --confirm-terms`. Government sources use the existing registry and draft-ingestion pipeline through `schedule government <key> …`. Review rights and support for the specific source first. Government scheduling was not enabled during this stage. A PSU, university or research employer uses its compatible government or employer adapter and its own approval.

## Incremental work and recovery

The common dispatcher uses the existing due-time and filesystem lock primitives. The scheduler claims a workspace while employer and government collectors retain their source-level locks. It dispatches at most three due sources per tick. Employer and reference attempts store start and completion state. On restart an unfinished attempt becomes interrupted and is subject to retry policy. Transport failures back off. The failure limit stops recurring access until the source is reviewed and recovered. A successful bounded manual collection clears a transient failure streak. Selector drift and restrictions put an employer source in review. Pause and disable keep prior vacancy and alert history.

Vacancies reuse stable source identifiers, canonical URLs and content hashes. Record revisions retain notices of changed data, explicit closure, reappearance and removal after repeated complete absence. An incomplete result does not establish absence. The scheduled detail pass compares listing plus configuration fingerprints. It retains recent unchanged details, prioritises relevant candidates and revalidates within seven days or on a listing/configuration change. The existing conditional HTTP client can reuse valid detail responses. Employer JSON, facts and logs remain local.

Embeddings are refreshed for changed content, changed career query input, missing vectors and changed model digests. The local batch is bounded, and cached vectors remain separate from government Chroma. Matching snapshots are keyed by vacancy observation, preference inputs, model identity and official-reference versions. A keyword fallback remains available while the local model is unavailable.

Alerts use watchlist, vacancy, event type and revision identities. Existing imported vacancies establish a baseline without receiving new-vacancy alerts. New and changed opportunities, evidence and source errors can generate notifications. Changes in score or category can produce a match alert without claiming a listing is new. Reminders use the employer/source calendar for UK and India dates, with defaults of seven, three and one day. Missing or unverified closing times remain unknown. A changed deadline or confirmed closure retires the old reminder into history. No external delivery is configured.

The dashboard updates the current day's totals as new results arrive. The saved digest captures one snapshot per local date after the configured publication time. If no source returned results today, the overview says so. A completed or partial check with zero new known vacancies is displayed separately.

## Evaluation

### Actual live pilot

The pilot used a private copy of the real watchlist and explicit opt-in for the two approved employer revisions. The foreground worker ran **two ticks** on 10 December 2026. The first collected one bounded Turing listing page and one bounded Strathclyde listing page. Turing completed with five known vacancies and three detail pages. Strathclyde remained partial with ten known vacancies, two detail pages and a further page indicated. There were **zero new, changed, removed or duplicate vacancy rows**. The worker reused **all 16 career vectors**. The second tick found neither employer due and issued no collection requests.

A separate weekly-reference tick fetched the three official GOV.UK UKRI pages within the same copy. It recognized the unchanged 304 host entries, 131 named funders and guidance version. The reference copy kept its earlier versions. The employer pilot saved a daily digest and two initial date reminders. After the new review category was reconciled against the same held data, the copy showed four date reminders and three review-category alerts. These were reminders and ranking changes for existing records, with no live new vacancies, sponsorship changes or closures observed.

The primary workspace retained **zero monitoring opt-ins**. The five other Stage 22 employer vacancy counts remain unknown. Only the prior two employer adapters have been verified live. Strathclyde's unsupported continuation remains partial.

### Matching and controlled fixtures

The existing 12-case synthetic evaluation used actual local EmbeddingGemma. The fixed combined score still placed five relevant roles at the top five positions and classified five of six above the Potential threshold. Under the discovery policy, the title-only Data Analyst now appears as **Review recommended** at its unchanged score. Combined discovery flagged all six labelled relevant cases and no irrelevant cases in this fixture. This is a small synthetic result. The 15 stored live records now show two Potential matches, three Review recommended and ten Low relevance under the existing pilot preferences.

Controlled fixtures cover overlapping workers and source locks, disabled sources, partial opt-in, failed collection, retry and interruption recovery, changed descriptions and deadlines, explicit closure, incremental detail skipping, preference-only embedding refresh, notification read states, digest creation and official snapshot rollback. Fixture changes are distinct from the live results above.

### Browser and baseline checks

Actual Chrome rendered the 24-post government dashboard and the 15-vacancy private pilot. It verified Review recommended opportunities, date reminders, the saved digest, marking alerts read, due timestamps, partial coverage and monitoring activation, pause and resume in a disposable copy. The 390 px view rendered without horizontal overflow or runtime exceptions. [Notifications and digest](../data/extraction/stage25/monitor-notifications.png) · [Source health](../data/extraction/stage25/monitor-source-health.png) · [Mobile](../data/extraction/stage25/monitor-mobile.png)

All **136 automated tests** passed, including the previous 128 with the intended title-only category updated. The main local watchlist, pilot copy and government database passed SQLite integrity and foreign-key checks. The government SQLite file matched its checkpoint byte-for-byte. All 170 government embedding records, exact vectors and tested top-five retrieval orders matched.

## Final v0.2 assessment and production migration

v0.2 is a usable local daily recruitment monitoring platform. The government workspace and private watchlist coexist, with opt-in monitoring, incremental updates, decision evidence and local notifications. Source coverage remains intentionally bounded, estimates and relevance are fixture-limited, and immigration evidence remains observational.

Before public infrastructure, review tenant isolation and source licensing, migrate persistence to PostgreSQL, and use durable job claims and storage in place of local file locks. Add production identity and reviewer authorization, scoped secrets, rate and budget controls, backups and verified restore, policy review and a staged public beta. Preserve deterministic government eligibility and keep sensitive personal information inside the application boundary. [Production roadmap](../PRODUCTION_ROADMAP.md)
