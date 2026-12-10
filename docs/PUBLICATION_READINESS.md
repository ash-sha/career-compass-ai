# Source publication readiness

**Status on 10 December 2026.** The local workspace remains private. Publication requires explicit approval and a separate source-only export with its own reviewed history.

## Audit findings

- Two named-ref commit trees contained no paths under `data/` or backup directories. A local reflog snapshot at `2eb3da9d` contained 3,730 files, including 3,717 paths under `data/` and seven IDE paths. The local Git pack was approximately 676 MiB. Treat the existing Git directory and history as private, including unreachable objects and reflogs.
- The preliminary source, test, documentation and screenshot candidate is about 1.3 MB across 96 files before final rights and secret review. The working directory with local artifacts, environment and Git metadata occupies approximately 4.3 GB. A source distribution could regenerate caches and indexes from authorized inputs and use synthetic fixtures for examples.
- The local data directory was approximately 1.0 GB and Stage 1 backups approximately 2.1 GB. Keep raw notices, scraped pages, OCR output, excerpts, vector data, backups, private profiles and databases out of the source export. The public-interest origin of the documents is not permission to redistribute them.
- The four preserved historical notebooks contained machine paths in outputs. Clear or omit notebooks in a separate export after reviewing text, metadata and outputs. Keep the originals in the local archive. Exclude legacy artifacts that contain local paths or duplicate earlier code unless separately reviewed.
- A narrow inspection for common token, AWS key and private-key patterns returned no hits in inspected non-data Git blobs and candidate source. The check covered selected credential patterns and files. Scan the final exported tree and all exported Git objects again.
- Local screenshot exclusions cover evidence-heavy views. Review the remaining UI screenshots, captions, links and source attribution when preparing an export. Retain only scenes that are cleared for redistribution. The demo uses fictional personal inputs, but this does not authorize distribution of source excerpts.

## Approval checklist for a future export

1. Confirm ownership, intended repository licence and third-party notices. Resolve SSC and TNPSC conditions for attribution, linking and redistribution. Keep a rights decision for each artifact class. [TNPSC Web Policy](https://www.tnpsc.gov.in/English/privacy_policy.html) · [SSC official site](https://ssc.gov.in/)
2. Prepare an allow-listed copy of reviewed source and selected documentation outside the existing Git directory. Exclude env files, local state, notebooks pending review, original documents and derived corpora. Provide synthetic or authorized fixtures where a public test needs data.
3. Review total size, all file types, notebook metadata, screenshots, dependency licences and links. Run a broader secret scanner on the exact export and its history once created. Verify approved installation and tests from that tree.
4. Obtain explicit publication approval. Confirm the destination, visibility and access separately from approval to deploy the app.
