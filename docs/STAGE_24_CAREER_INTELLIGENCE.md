# Stage 24 career intelligence and evidence

Open the [private Career Watchlist](http://127.0.0.1:8775/watchlist) and select **Research and AI pilot**. It uses the 15 previously collected vacancies, with five persisted detail-page samples. Strathclyde remains partial and the other five Stage 22 employer vacancy counts remain unknown. The Stage 23 live previews are separate from the persisted catalog.

## Relevance and local semantics

Use **Watchlist name and preferences** to edit titles, aliases, skills, interests, qualifications, experience, countries, locations, work mode, employment type, salary terms, funding and sponsorship preferences. **Add starter role families** inserts editable Data Science, AI/ML, research, KTP and doctoral targets. Salary preference matching uses explicit text. Funding and visa preferences can be reviewed using the independent evidence filters.

The score uses fixed weights out of 100. The defaults are title 25, semantic/description 25, technical skills 20, qualifications 15, experience 10 and location/preferences 5. Missing inputs receive no points and do not increase the other weights. Coverage is the weight of factors for which both vacancy and profile information are available. Compared terms and evidence links are displayed with each result. Missing skills or a missing qualification statement indicate uncertainty. A literal mismatch between two supplied terms remains a relevance signal. It does not adjudicate a requirement.

**Refresh local semantic matching** embeds vacancy titles and available descriptions, responsibilities, essential qualifications and technical skills using installed EmbeddingGemma. The owner query uses the explicit career interest description and selected titles, interests and skills. The model runs on loopback with proxying and redirects disabled. The private SQLite vector table stores model digest, content hash and numeric vectors. An edited query or vacancy invalidates its own cache entry. The government Chroma index is separate. Without vectors the app uses normalized role phrases, aliases and lexical evidence.

The actual pilot embedded **15 vacancies and one watchlist query**. The repeat generated zero embeddings and reused all 16. The unmodified pilot preferences produced two Potential matches, two Limited evidence results and eleven Low relevance results. Those categories reflect the available preferences and evidence. No Strong match was established from this sample.

## Official UKRI and vacancy evidence

The 10 December 2026 retrieval imported **304 host-list entries** and **131 named funder entries** from the publisher snapshots dated 1 December 2026. It also saved the current UKRI endorsement guidance and its content version. The service uses the latest dated snapshot of each type and retains historical versions. The named-funder import does not automatically expand the guidance's additional umbrella categories. [Official host list](https://www.gov.uk/government/publications/ukri-endorsement-employing-or-hosting-institutions-global-talent-visa/ukri-list-of-approved-research-organisations) · [Official endorsed funders](https://www.gov.uk/government/publications/ukri-endorsement-endorsed-funders-global-talent-visa/uk-research-and-innovation-endorsed-funders) · [UKRI endorsement guidance](https://www.gov.uk/global-talent-researcher-academic/uk-research-innovation-endorsement)

Alan Turing Institute matched the official host name. EMBL-EBI matched through an operator-reviewed alias. Potential names stay marked for review. A name absent from this imported list can require other official evidence, including evidence for a different route or institution type.  [EMBL-EBI identity source](https://www.ebi.ac.uk/about/faq/)

Visa evidence comes from collected vacancy statements with a source URL and observation date. All 15 existing vacancies returned **sponsorship not stated in the collected material**. One Strathclyde detail mentions grant-linked funding but provided insufficient named award evidence for an endorsement assessment. Fourteen vacancies returned insufficient Global Talent evidence and one requires further verification. The application displays separate KTP and doctoral tags only when the vacancy makes the relevant signal explicit. The evidence panel keeps contract, right to work, grant, funding, supervision and related statements separate when available.

The current guidance requires more than a host or funder match, including award, duration, contribution and documentary evidence. The app lists unresolved checks and links to the guidance. It makes no visa or endorsement decisions. The GOV.UK register of licensed sponsors is a separate, larger CSV. A future import would need versioned legal-entity and route matching. Employer licence information alone leaves vacancy sponsorship unknown. [Licensed sponsors register](https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers)

For a manual reference refresh, retrieve the same three reviewed GOV.UK pages as `hosts.html`, `funders.html` and `guidance.html` into a private directory. Then run:

```sh
.venv/bin/python -m career_watchlist import-references /path/to/private-snapshots
.venv/bin/python -m career_watchlist verify-alias hosts 'Official name' 'Known alias' 'https://publisher.example.org/official-evidence'
.venv/bin/python -m career_watchlist embed 2
```

Replace the illustrative alias values with verified names and a source you reviewed. The importer checks canonical URLs and expected page structure. It does not enroll employers or trigger collection.

## Reproducible evaluation

The separately authored [labels](../tests/fixtures/career_evaluation/labels.json) cover six relevant and six irrelevant synthetic vacancies. They include unconventional titles, relevance expressed in descriptions, incidental data terms, missing descriptions and explicit qualification differences. The semantic comparison used the actual local model. The methods use fixed thresholds and rank the same cases.

- **Exact title.** Precision .80, recall .67, precision@5 .80 and average precision .755. It incorrectly included the unrelated textile research scientist and missed two relevant roles with unconventional titles.
- **Keyword.** Precision .86, recall 1.00, precision@5 .80 and average precision .818. It recovered the two relevant roles and still included the misleading title.
- **Semantic.** Precision 1.00, recall .83, precision@5 1.00 and average precision .976. It missed the title-only Data Analyst at the chosen threshold.
- **Combined.** Precision 1.00, recall .83, precision@5 1.00 and average precision 1.000. It ranked all six relevant roles first and kept the title-only role below the Potential threshold. Lexical and exact title evidence stay available for sparse listings.

Mean weighted evidence coverage was 74.2%. The fixture embedding batch took about 0.39 seconds and scoring took about 0.003 seconds on the observed local run. These results measure a small synthetic dataset, with no real-world performance guarantee.

```sh
.venv/bin/python -m tests.evaluate_career
.venv/bin/python -m unittest discover -s tests -q
```

Synthetic visa tests cover explicit offers and denials, conditional statements, conflicts, employer-only licence evidence, KTP without a pathway decision and unverified funding. They check exact excerpts and source locators. Real GOV.UK reference checks and the stored vacancy review are separate evidence.

## Browser and baseline verification

Chrome loaded the government dashboard with 24 reviewed posts, then exercised the private ranking, sponsor and UKRI filters, one funding result, and the original application link using a disposable copy of the 15 live records. It saved a changed interest description in the copy and rendered the dashboard at 390 px with zero runtime exceptions. [Desktop ranking](../data/extraction/stage24/career-ranking-live.png) · [UKRI evidence panel](../data/extraction/stage24/career-ukri-evidence-live.png) · [Mobile](../data/extraction/stage24/career-mobile-live.png)

All **128 automated tests** passed. Government, private watchlist and browser-copy databases passed SQLite integrity and foreign-key checks. The reviewed government database matched its checkpoint byte-for-byte. All 170 existing government embedding records and their tested top-five retrieval orders matched.

A deterministic private evidence endpoint supports the six structured topics under `/api/watchlist/lists/{id}/evidence/{topic}`. The watchlist filters and evidence panels cover the same facts directly. The existing government assistant and agent retain their government scope. Vacancy evidence, private preferences and raw profile values are outside their model context.

## Stage 25 proposal

Implement opt-in scheduled monitoring for individually approved sources, incremental vacancy and vector updates, and deduplicated local notifications. Start with a dry run and fixtures for changed, withdrawn, failed and partial scans. Review the notification rules and frequency before enabling any real schedule.
