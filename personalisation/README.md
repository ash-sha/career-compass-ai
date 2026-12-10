# Stages 13 and 14 · Local profile matching

Career Compass AI stores profiles in `data/profiles.sqlite3` and opens `data/recruitment.sqlite3` read-only. The profile database is created with mode 0600 and kept under Git-ignored `data/`. It holds one basic profile and separate ordered qualification, experience and preferences records. Updating a profile replaces its supplied record set in one transaction. Deletion cascades to the dependent records. A local profile identifier is a lookup key and provides no authentication. Keep input JSON under `data/` when it contains personal information. The MVP does not accept identity numbers, scans or certificate identifiers.

## Run locally

The project requires the SQLite-enabled Python environment used by the recruitment pipeline. Run from the repository root.

```sh
python -m personalisation.demo
python -m unittest discover -s tests -q

python -m personalisation create data/my-profile.json
python -m personalisation get "$PROFILE_ID"
python -m personalisation update "$PROFILE_ID" data/my-revised-profile.json
python -m personalisation recommend "$PROFILE_ID"
python -m personalisation recommend "$PROFILE_ID" --at 2026-12-09T18:00:00+05:30 --frontend
python -m personalisation evaluate "$PROFILE_ID" "$JOB_ID"
python -m personalisation deadlines --at 2026-12-09T18:00:00+05:30
python -m personalisation delete "$PROFILE_ID"
```

The create command returns `user_id`. A recommendation or deadline card returns `job_id`. Supply `--profiles /path/to/private.sqlite3` before a subcommand to isolate a local test. Missing details are allowed. Mark `qualifications_complete` or `experience_complete` true only if the matching history is complete. A qualification used in a positive check needs its completion status and any completion date required by the notice. Use exact names such as `B.E.` and `Civil Engineering` for the reviewed TNPSC routes. An `institution_recognised` flag records the profile holder's assertion. Source matching does not certify the institution. The [fictional fixture](fixtures/demo.json) has examples of the full input format.

## Components

- `profiles.py` validates personal fields and performs parameterized SQLite CRUD. Optional fields and jurisdiction-specific categories are kept as supplied. Marks and CGPA are distinct.
- `eligibility.py` evaluates typed predicates and AND/OR groups. It calculates age at the reviewed reference date, uses explicit DOB windows when present, and counts the union of relevant experience intervals. The generic birthday convention reaches a leap-day birthday on 1 March in a non-leap year. Source-specific DOB windows take precedence. An explicitly ended experience interval includes its last day. When two relaxations could apply without reviewed precedence, the result is unknown.
- `opportunities.py` reads the existing as-of queries and links each checked fact to the source URL, physical page, exact excerpt, file hash and review time. `--at` determines the effective instant and, by default, the available review knowledge. `--known-at` can set the latter independently for historical analysis. A selected fact with an unknown official effective instant carries a warning. The stricter existing application-status view decides what is open.
- `recommendations.py` groups cards by application status and assessment before ranking them. Edit `PREFERENCE_WEIGHTS` and `FIT_WEIGHTS` independently from the eligibility rules. Score explanations name the contribution from each matched preference or supported fit. A known deadline within seven days adds one point to an open opportunity. Salary preferences are monthly INR and contribute only when a comparable reviewed range exists. The `--frontend` projection emits the array and keys read by the existing match cards. Frontend wiring to these new functions remains a future integration.
- `demo.py` uses disposable storage and compares fictional profiles against hand-specified outcomes for the six real TNPSC posts. It exercises insufficient experience separately with a synthetic rule.

## Decision rules

An individual check returns `PASS` for a matching applicable condition, `FAIL` for a confirmed mandatory failure, `UNKNOWN` when evidence or scope is unresolved, or `NOT_APPLICABLE` for a reviewed inapplicable condition. The real sample's experience checks use the reviewed post qualification row. An inapplicable mandatory-experience check leaves prior-service and special-category conditions in separate unresolved dimensions.

A confirmed failure makes the overall assessment **not eligible**. When a relevant relaxation or alternative could change a failure, the affected check stays **unknown**. When the supported core age, education and experience checks resolve and the applicable ones pass, additional incomplete dimensions yield **potentially eligible**. An unresolved core check yields **insufficient information**. **Eligible** requires explicitly reviewed complete coverage plus successful applicable checks. No post in the current recruitment dataset meets that coverage standard.

Recommendations provide separate sections for confirmed eligible open, potentially eligible open, upcoming, missing profile data, required recruitment verification, closed or historical, and not eligible. An unresolved published deadline stays unresolved. Group IV does not enter confirmed open results. A manual check of a closed job still produces its historical personal assessment.

## Evaluation and Stage 15 scope

At 6:00 pm IST on 9 December 2026, 8 fictional profiles × 6 reviewed TNPSC posts produced 48 expected overall outcomes and 24 additional expected check outcomes, all matched. Of 480 checks, 48 passed, 6 failed, 48 were not applicable, and 378 were unknown. Among those unknown checks, 336 were on incomplete rule dimensions. The 48 overall outcomes included 0 eligible, 10 potentially eligible, 6 not eligible and 32 insufficient information. The fictional civil graduate got three active potentially eligible cards, for 3270, 3273 and 3859. After the deadline, all 16 TNPSC posts moved out of the active results. These figures describe the fixture cases.

For Stage 15, give the chatbot read-only functions for job details, current status, deadlines, requirement evidence and the deterministic results. Let the model explain returned reasons and source excerpts. Ask a user for missing profile facts only when the check needs them. Keep the profile store separate from retrieval chunks and preserve unknown or unsupported outcomes in chatbot responses.
