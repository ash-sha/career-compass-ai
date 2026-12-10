"""Keyword and semantic retrieval over one bounded, verified Chroma collection."""

import json
import math
import re
from collections import Counter

from .index import FILTERS
from .local_model import EMBED_MODEL, LOCAL_ENDPOINT, embed_texts, model_digest

WORD = re.compile(r"[a-z0-9]+(?:[/.-][a-z0-9]+)*")
STOP = set("a an the are is of for to how in what when do does which was were and on about me".split())


def tokens(text):
    """Keep exact numerical codes and split other terms into case-folded tokens."""
    return [term for term in WORD.findall(text.casefold()) if term not in STOP]


def filter_expression(filters):
    """Construct exact metadata filters using a small allow-list."""
    if set(filters) - (FILTERS | {"post_key"}):
        raise ValueError("Unknown index filter")
    clauses = [{key: value} for key, value in filters.items() if key != "post_key" and value]
    return {"$and": clauses} if len(clauses) > 1 else clauses[0] if clauses else None


def source_rows(collection, filters):
    """Load only the requested scope. Post filters require a reviewed post association."""
    where = filter_expression(filters)
    data = collection.get(where=where, include=["documents", "metadatas"])
    post = filters.get("post_key")
    return {key: {"chunk_id": key, "text": text, **metadata}
            for key, text, metadata in zip(data["ids"], data["documents"], data["metadatas"])
            if not post or post in json.loads(metadata["post_keys"])}


def keyword_rank(question, rows):
    """Rank term frequency by its observed rarity, weighting exact identifiers."""
    terms = set(tokens(question))
    vocabulary = {key: Counter(tokens(row["text"] + " " + row["observed_title"] + " "
                                      + row["publisher_name"] + " " + row["source_listing_key"]))
                  for key, row in rows.items()}
    frequency = Counter(term for counts in vocabulary.values() for term in terms & counts.keys())
    ranked = []
    for key, counts in vocabulary.items():
        score = sum((1 + math.log(counts[term])) * math.log(1 + len(rows) / frequency[term])
                    * (2 if any(char.isdigit() for char in term) else 1)
                    for term in terms & counts.keys())
        if score:
            ranked.append((key, score))
    return sorted(ranked, key=lambda pair: (-pair[1], pair[0]))


def semantic_rank(question, collection, rows, limit, *, endpoint=LOCAL_ENDPOINT):
    """Get cosine distance from the same model recipe used on the documents."""
    if not rows:
        return []
    if collection.metadata["digest"] != model_digest(EMBED_MODEL, endpoint=endpoint):
        raise ValueError("Installed embedding model does not match the index digest")
    embedding, = embed_texts([question], endpoint=endpoint)
    results = collection.query(ids=list(rows), query_embeddings=[embedding], n_results=min(limit, len(rows)),
                               include=["distances"])
    return list(zip(results["ids"][0], results["distances"][0]))


def retrieve(question, collection, *, limit=5, method="hybrid", filters=None, endpoint=LOCAL_ENDPOINT):
    """Return keyword, semantic or fused top-K results and preserve both score types."""
    if not 1 <= limit <= 12 or not question.strip() or len(question) > 1200:
        raise ValueError("Use a question of 1–1,200 characters and a top-K of 1–12")
    if method not in {"keyword", "semantic", "hybrid"}:
        raise ValueError("Unknown retrieval method")
    rows = source_rows(collection, filters or {})
    keyword = keyword_rank(question, rows)[:limit * 4] if method != "semantic" else []
    semantic = semantic_rank(question, collection, rows, limit * 4, endpoint=endpoint) if method != "keyword" else []
    fusion = Counter()
    for ranking in (keyword, semantic):
        for position, (key, _) in enumerate(ranking, start=1):
            fusion[key] += 1 / (60 + position)
    keyword_scores, semantic_scores = dict(keyword), dict(semantic)
    keys = (sorted(fusion, key=lambda key: (-fusion[key], key)) if method == "hybrid"
            else [key for key, _ in keyword or semantic])
    results, evidence_pages = [], set()
    for key in keys:
        row = rows[key]
        page = (row["sha256"], row["page"])
        if page in evidence_pages:
            continue  # Repeated portions of the same physical page consume just one result.
        evidence_pages.add(page)
        results.append({**row, "keyword_score": keyword_scores.get(key),
                        "cosine_distance": semantic_scores.get(key), "fusion_score": fusion[key]})
        if len(results) == limit:
            break
    return results
