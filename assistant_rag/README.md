# Stage 15 · Local recruitment assistant

One pipeline supports universal, local personalised and job-specific questions. It routes counts, application status, selected facts and review history to read-only SQLite functions. Personalised answers call the Stage 13–14 tools with an operator-selected profile and strip profile values from the check output. Personalised data never enters the local model context. The assistant serves JSON from the CLI. The existing frontend and archived HTTP API were preserved.

## Run the assistant

Use the project's Python environment and the installed local Ollama models. The active store uses ChromaDB 1.5.9 in the verified environment.

```sh
python -m assistant_rag.audit
python -m assistant_rag.index --documents 12 --pages 12
python -m assistant_rag.chat "How many reviewed recruitment posts exist?"
python -m assistant_rag.chat "How do I complete One Time Registration?" --notification 14/2026
python -m assistant_rag.chat "Am I eligible for post 3270?" --mode personalised --profile-id "$PROFILE_ID"
python -m assistant_rag.chat --mode job --notification 14/2026
python -m assistant_rag.evaluate
python -m unittest discover -s tests -q
```

Use `--at 2026-12-09T18:00:00+05:30` to replay the evaluation time. `--known-at` sets a separate review-knowledge clock. A CLI invocation without a question retains a selected job/notice across a small number of turns, in process memory. A profile is chosen once by the local operator. A question cannot select another profile. Local profile identifiers are lookup keys, so this workflow stays local.

`--retrieval keyword|semantic|hybrid` changes the document route. `--no-model` keeps deterministic answers and can return possible evidence candidates when a document-only question cannot be established. `--model`, `--endpoint`, `--timeout` and `--context-limit` configure local generation; the endpoint must be loopback HTTP. The JSON response includes answer, route, reviewed facts, eligibility, recommendations, citations, warnings, timing and model status. The `sources` and `tool_trace` keys preserve the existing frontend response shape for future wiring.

## Audit and active index

The notebook chain covers source listing, downloads, PDF text and the original vector workflow. The RAG notebook used EmbeddingGemma through Ollama, 1,800 characters per chunk and up to 200 characters of overlap in split long paragraphs. The archived assistant sent explicit vectors to Chroma and used a frontend JSON answer contract. The existing tools and page artifacts were suitable for reuse. The old index lacked model-digest provenance and verified notice/post lineage.

- Legacy Chroma `ssc_hybrid_v1` contains 12,110 chunks and returns 12,110 vectors of dimension 768. Its HNSW metric is L2. Its indexed paths match all 716 saved SSC PDF filenames and represent 5,493 recorded PDF pages. This establishes filename coverage, with page completeness and exact source versions unverified. It has one duplicate path/page/text record. Metadata includes document ID, PDF and TXT paths, physical page and chunk number.
- The separate legacy SQLite index has 1,248 passages in its main file and 1,584 with the WAL applied. The latter represents 70 document keys, 1,583 distinct texts and 1,584 blobs of 3,072 bytes. That byte shape fits 768 float32 values. The model fingerprint and metric are unrecorded. These are different stores and different counting units.
- The active `reviewed_recruitment_v1` collection contains 12 documents, 82 physical pages and 170 chunks. It includes reviewed originals, linked amendments and representative result/vacancy material. It checks the installed EmbeddingGemma digest, records 768 dimensions and uses cosine distance. A repeat run added zero chunks. Original databases were preserved.

`index.py` checks the PDF and canonical derivative hashes, prioritises pages with reviewed facts, and splits each page into up to 2,100 characters with up to 280 characters of line overlap. For example, TNPSC qualifications on physical page 6 remain tied to page 6, even when the table spans chunks. A post code is attached to a chunk only when it contains the relevant reviewed post excerpt. Stable IDs combine source attachment, hash, page, chunk position and recipe. Changes in bytes create new IDs. Reviewed supersession updates searchable metadata, while historical document versions remain available to the amendment route.

`retrieval.py` does keyword ranking and semantic top-K with source, notice, post, language and classification filters. Chroma's HNSW search returns cosine distance, where lower is closer in embedding space. This is a relevance measure. Hybrid mode gives each result a contribution of `1/(60 + rank)` from each list. A result first in keyword and third in vector receives `1/61 + 1/63`. Multiple chunks from the same physical page contribute a single result page.

`chat.py` handles routing, per-turn context, structured decisions and citations. Qwen receives bounded public chunks and generates an extractive answer by choosing exact quotations and their evidence IDs. The validator accepts only IDs in the context and quotes present on the supplied page. Page numbers and URLs come from the index or SQLite. A validated quotation can still omit wider context, so documentary output is labelled as such. Reviewed answers use the structured tools and do not depend on generation. Model failure remains visible and leaves reviewed tools usable.

## Evaluation and limits

Nine retrieval questions used manually specified physical PDF pages. Eight had a relevant page in the active index and one was an unresolved deadline-extension question. At K=5, keyword, semantic and hybrid all had precision 0.20, recall 1.00 and hit rate 1.00 on the eight positive questions. Fixed-K precision divides by five even if a filter yields fewer than five pages. Reciprocal rank measures how early the first relevant page appears. MRR was 0.938 keyword, 0.775 semantic and 0.917 hybrid. Mean local retrieval took about 4, 57 and 52 ms respectively. Keyword is the default for this identifier-heavy sample. The unanswered retrieval case still returned candidate pages, and the answer stage preserved the unresolved status.

Twelve answer cases met their specified checks across the three modes. This included 24 reviewed posts, 16 open as of the fixture date, the reviewed TNPSC deadline, SSC Section Head pay history with unknown official effective date, the unresolved Group IV deadline, a potentially eligible profile and profile isolation. Two actual Qwen responses returned validated quotations. TNPSC 14/2026 registration cited physical page 2 and 11C/2026 Office Automation wording cited page 1. Both answers took about 4–5 seconds on the final local run. The verification included reading the returned excerpts and checking pages. This small evaluation does not measure corpus-wide answer accuracy. Older versions, unreviewed post associations, the Group IV discrepancy and the incomplete eligibility coverage remain limitations.

For Stage 16, expose the existing read-only functions as typed, allow-listed tools. Start with explicit scope resolution, then test bounded multi-step evidence gathering. Keep active-status and eligibility outputs deterministic, preserve consent boundaries, and benchmark abstention before adding more autonomous routing.
