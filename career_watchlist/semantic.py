"""Build and reuse private vacancy vectors with the existing loopback EmbeddingGemma client."""

import hashlib
import json
from math import isfinite, sqrt

from assistant_rag.local_model import DIMENSIONS, EMBED_MODEL, embed_texts, model_digest
from database.recruitment_store import encode

from . import relevance


def text_digest(text):
    """Include the career recipe version in stable content hashes."""
    return hashlib.sha256(("career-v1\n" + text).encode()).hexdigest()


def vacancy_text(vacancy):
    """Bound each document before sending it to the local embedding endpoint."""
    return (vacancy["title"] + "\n" + relevance.context(vacancy))[:2200]


def query_text(preferences):
    """Use user-selected career interests only, with no identity or sensitive profile data."""
    return " ".join([preferences.get("interest_description", ""), *preferences.get("titles", []),
                     *preferences.get("research_interests", []), *preferences.get("skills", [])]).strip()[:1200]


def dot_cosine(left, right):
    """Calculate cosine similarity on compatible nonzero vectors."""
    norms = sqrt(sum(x*x for x in left)) * sqrt(sum(y*y for y in right))
    return sum(x*y for x, y in zip(left, right, strict=True)) / norms if norms else 0.0


def current_vector(db, kind, key, text, *, digest=None):
    """Reject stale text, missing records and incompatible model revisions."""
    row = db.execute("SELECT * FROM career_embeddings WHERE kind=? AND subject_id=?", (kind, key)).fetchone()
    if row and row["content_digest"] == text_digest(text) and (digest is None or row["model_digest"] == digest):
        return row["model_digest"], json.loads(row["vector"])
    return None


def refresh(db, watchlist_id, preferences, vacancies, *, embed=embed_texts, identity=model_digest, max_new=64):
    """Generate only missing or changed vectors, in validated bounded batches."""
    query = query_text(preferences)
    if not query:
        raise ValueError("Add career titles, interests or skills first.")
    digest = identity(EMBED_MODEL)
    if not digest:
        raise ValueError("The installed embedding model identity is unavailable.")
    inputs = [("watchlist", watchlist_id, query)] + [
        ("vacancy", vacancy["id"], vacancy_text(vacancy)) for vacancy in vacancies]
    stale = [(kind, key, text) for kind, key, text in inputs if not current_vector(db, kind, key, text, digest=digest)]
    missing = stale[:max_new]
    records = []
    for start in range(0, len(missing), 16):
        batch = missing[start:start+16]
        vectors = embed([text for _, _, text in batch])
        if len(vectors) != len(batch) or any(len(vector) != DIMENSIONS or not all(isfinite(x) for x in vector)
                                              or not any(vector) for vector in vectors):
            raise ValueError("The local model returned invalid career vectors.")
        for (kind, key, text), vector in zip(batch, vectors, strict=True):
            records.append((kind, key, digest, text_digest(text), encode(vector)))
    db.executemany("""INSERT INTO career_embeddings VALUES(?,?,?,?,?)
                   ON CONFLICT(kind,subject_id) DO UPDATE SET model_digest=excluded.model_digest,
                   content_digest=excluded.content_digest,vector=excluded.vector""", records)
    return {"embedded": len(missing), "reused": len(inputs) - len(stale), "pending": len(stale) - len(missing), "vacancies": len(inputs)-1,
            "model": EMBED_MODEL, "model_digest": digest}
