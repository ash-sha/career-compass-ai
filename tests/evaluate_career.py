"""Evaluate four ranking signals against separately specified synthetic career labels."""

import json
from pathlib import Path
from time import perf_counter

from assistant_rag.local_model import embed_texts, model_digest, EMBED_MODEL
from career_watchlist import relevance, semantic

FIXTURES = Path(__file__).with_name("fixtures") / "career_evaluation"


def measure(scores, relevant, cutoff, k=5):
    """Calculate classification metrics, top-k precision and average precision."""
    ranked = sorted(scores, key=lambda key: (-scores[key], key))
    predicted = {key for key in ranked if scores[key] >= cutoff}
    hits = len(predicted & relevant)
    running = 0
    average_precision = 0.0
    for index, key in enumerate(ranked, 1):
        if key in relevant:
            running += 1
            average_precision += running / index
    return {"precision": hits / len(predicted) if predicted else 0, "recall": hits / len(relevant),
            "precision_at_5": len(set(ranked[:k]) & relevant) / k,
            "average_precision": average_precision / len(relevant),
            "false_positives": sorted(predicted - relevant), "false_negatives": sorted(relevant - predicted),
            "ranked_ids": ranked, "cutoff": cutoff}


def evaluate():
    """Run actual loopback semantic inference without putting fixtures into live storage."""
    jobs = json.loads((FIXTURES / "jobs.json").read_text())
    labels = json.loads((FIXTURES / "labels.json").read_text())
    preferences = labels["preferences"]
    relevant = set(labels["relevant"])
    assert relevant | set(labels["irrelevant"]) == {job["id"] for job in jobs}
    assert not relevant & set(labels["irrelevant"])
    model = model_digest(EMBED_MODEL)
    started = perf_counter()
    query, *vectors = embed_texts([semantic.query_text(preferences), *(semantic.vacancy_text(job) for job in jobs)])
    embedded_seconds = perf_counter() - started
    scores = {mode: {} for mode in ("exact", "keyword", "semantic", "combined")}
    coverage = {}
    discovery = set()
    started = perf_counter()
    for job, vector in zip(jobs, vectors, strict=True):
        similarity = semantic.dot_cosine(query, vector)
        rank = relevance.rank(job, preferences, similarity)
        for key, value in (("exact", rank["exact"]), ("keyword", rank["keyword"]), ("semantic", similarity),
                           ("combined", rank["score"])):
            scores[key][job["id"]] = value
        coverage[job["id"]] = rank["coverage"]
        if rank["category"] != "Low relevance":
            discovery.add(job["id"])
    scoring_seconds = perf_counter() - started
    thresholds = {"exact": 1, "keyword": .70, "semantic": .50, "combined": 32}
    result = {key: measure(scores[key], relevant, cutoff) for key, cutoff in thresholds.items()}
    return {"cases": len(jobs), "positive": len(relevant), "model_digest": model,
            "embedding_seconds": embedded_seconds, "scoring_seconds": scoring_seconds,
            "mean_coverage": sum(coverage.values()) / len(jobs), "coverage": coverage, "methods": result,
            "discovery": {"precision": len(discovery & relevant) / len(discovery),
                           "recall": len(discovery & relevant) / len(relevant),
                           "false_positives": sorted(discovery - relevant), "false_negatives": sorted(relevant - discovery)}}


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
