"""Build a bounded, page-cited Chroma collection from reviewed SQLite document links."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from database.query_recruitment import DEFAULT_DATABASE
from personalisation.opportunities import connect_read_only
from pipeline.document_download import file_hash
from pipeline.ssc_snapshot import DATA_ROOT
from .local_model import DIMENSIONS, EMBED_MODEL, LOCAL_ENDPOINT, embed_texts, model_digest

DEFAULT_INDEX = DATA_ROOT / "assistant_index"
COLLECTION = "reviewed_recruitment_v1"
RECIPE = "page-lines-v1"
CHUNK_SIZE = 2100
OVERLAP = 280
FILTERS = {"source_key", "notification_key", "source_listing_key", "classification", "language", "current_document"}


def page_chunks(text, size=CHUNK_SIZE, overlap=OVERLAP):
    """Split one physical page on line breaks with at most one small overlap."""
    if not 0 <= overlap < size:
        raise ValueError("Invalid chunk size or overlap")
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            boundary = text.rfind("\n", start + size // 2, end)
            if boundary > start:
                end = boundary + 1
        excerpt = text[start:end].strip()
        if excerpt:
            yield excerpt
        if end == len(text):
            break
        # Start at a whole line within the overlap when one exists.
        next_line = text.find("\n", max(start, end - overlap - 1), end - 1)
        start = next_line + 1 if next_line >= start else end


def open_index(path=DEFAULT_INDEX, *, digest=None):
    """Use a separate active index and reject an incompatible embedding recipe."""
    path = Path(path).resolve()
    if path == (DATA_ROOT / "chroma_db").resolve() or path.is_relative_to((DATA_ROOT / "chroma_db").resolve()):
        raise ValueError("The historical Chroma store is preserved")
    if digest is None and not (path / "chroma.sqlite3").is_file():
        raise ValueError("Active vector index has not been built")
    try:
        import chromadb  # The reviewed SQLite path also runs without this optional package.
    except ImportError as error:
        raise ValueError("ChromaDB is unavailable") from error
    client = chromadb.PersistentClient(path=str(path))
    if digest is not None:
        collection = client.get_or_create_collection(
            COLLECTION, metadata={"recipe": RECIPE, "model": EMBED_MODEL, "digest": digest, "dimensions": DIMENSIONS},
            configuration={"hnsw": {"space": "cosine"}}, embedding_function=None)
    else:
        try:
            collection = client.get_collection(COLLECTION, embedding_function=None)
        except chromadb.errors.NotFoundError as error:
            raise ValueError("Active vector collection is unavailable") from error
    metadata = collection.metadata or {}
    if (metadata.get("model") != EMBED_MODEL or metadata.get("recipe") != RECIPE
            or metadata.get("dimensions") != DIMENSIONS or (digest is not None and metadata.get("digest") != digest)):
        raise ValueError("The vector collection uses an incompatible embedding or chunk recipe")
    return collection


def reviewed_documents(database):
    """Read verified document associations and selected evidence pages with fixed SQL."""
    with closing(connect_read_only(database)) as db:
        db.execute("BEGIN")
        rows = db.execute("""SELECT r.recruitment_document_id, r.document_role, n.notification_key,
                   s.source_key, s.publisher_name, l.source_listing_key, o.observed_title,
                   a.source_attachment_key, a.observed_url, c.sha256, c.storage_path, a.raw_metadata_json,
                   NOT EXISTS (SELECT 1 FROM recruitment_documents successor
                               WHERE successor.supersedes_document_id=r.recruitment_document_id
                                 AND successor.link_status='verified') AS current_document
            FROM recruitment_documents r JOIN recruitment_notifications n USING(notification_id)
            JOIN source_attachments a USING(attachment_id) JOIN document_contents c USING(content_id)
            JOIN listing_observations o USING(observation_id) JOIN source_listings l USING(listing_id)
            JOIN recruitment_sources s USING(source_id)
            WHERE r.link_status='verified' AND a.observed_url IS NOT NULL
            ORDER BY CASE r.document_role WHEN 'recruitment_notification' THEN 0
                       WHEN 'corrigendum_or_amendment' THEN 1 WHEN 'corrigendum' THEN 1
                       WHEN 'revised_corrigendum' THEN 1 ELSE 2 END,
                     s.source_key, n.notification_key, r.recruitment_document_id""").fetchall()
        evidence = defaultdict(list)
        for row in db.execute("""SELECT DISTINCT f.recruitment_document_id, e.pdf_page, e.excerpt, p.post_key
               FROM recruitment_facts f JOIN fact_selections z USING(fact_id)
               JOIN fact_evidence e USING(fact_id) LEFT JOIN advertised_posts p ON p.post_id=f.post_id
               WHERE f.review_status='verified' ORDER BY e.pdf_page"""):
            evidence[row["recruitment_document_id"]].append(dict(row))
    return [{**dict(row), "citations": evidence[row["recruitment_document_id"]]} for row in rows]


def read_pages(document):
    """Verify original and derivative hashes before extracting physical pages."""
    info = json.loads(document["raw_metadata_json"])
    processing = info["processing"]
    path = Path(processing["page_artifact_path"]).resolve()
    pdf = (DATA_ROOT.parent / document["storage_path"]).resolve()
    if (not pdf.is_relative_to(DATA_ROOT) or not path.is_relative_to(DATA_ROOT / "processing")
            or file_hash(pdf) != document["sha256"] or file_hash(path) != processing["page_artifact_sha256"]):
        raise ValueError("PDF or derivative lineage mismatch")
    pages = json.loads(path.read_text())
    if [page["pdf_page"] for page in pages] != list(range(1, len(pages) + 1)):
        raise ValueError("Invalid physical page sequence")
    return pages, info


def document_chunks(document, *, page_limit):
    """Produce stable chunks and only attach reviewed post relationships to supporting excerpts."""
    pages, info = read_pages(document)
    reference_pages = {item["pdf_page"] for item in document["citations"]}
    priority = sorted(pages, key=lambda page: (page["pdf_page"] not in reference_pages, page["pdf_page"]))
    language = (info.get("metadata") or {}).get("language") or ("en" if document["source_key"] == "ssc" else "unknown")
    chunks = []
    for page in sorted(priority[:page_limit], key=lambda item: item["pdf_page"]):
        number = page["pdf_page"]
        for position, text in enumerate(page_chunks(page["text"])):
            material = [RECIPE, document["source_key"], document["source_attachment_key"], document["sha256"],
                        number, position, text]
            key = hashlib.sha256(json.dumps(material).encode()).hexdigest()
            folded = " ".join(text.casefold().split())
            posts = sorted({row["post_key"] for row in document["citations"]
                            if row["post_key"] and row["pdf_page"] == number
                            and " ".join(row["excerpt"].casefold().split()) in folded})
            heading = next((line.strip()[:140] for line in text.splitlines()
                            if re.match(r"^\s*(?:\d+(?:\.\d+)*\.\s+|ANNEXURE\b)", line, re.I)), "")
            metadata = {field: document[field] for field in ("source_key", "publisher_name", "notification_key",
                         "source_listing_key", "observed_title", "source_attachment_key", "observed_url", "sha256")}
            metadata.update(page=number, printed_page=str(page.get("printed_page") or ""), section=heading,
                            position=position, classification=document["document_role"], language=language,
                            post_keys=json.dumps(posts), recipe=RECIPE, current_document=bool(document["current_document"]),
                            processing_version="stage6-poppler-v2", embedding_model=EMBED_MODEL)
            chunks.append({"id": key, "text": text, "metadata": metadata})
    return chunks


def build_index(database=DEFAULT_DATABASE, path=DEFAULT_INDEX, *, documents=12, pages=12,
                endpoint=LOCAL_ENDPOINT):
    """Build or resume a bounded snapshot without removing historical document versions."""
    if not 1 <= documents <= 20 or not 1 <= pages <= 20:
        raise ValueError("Use 1–20 documents and 1–20 pages per document")
    digest = model_digest(EMBED_MODEL, endpoint=endpoint)
    collection = open_index(path, digest=digest)
    rows = reviewed_documents(database)[:documents]
    prepared = [chunk for row in rows for chunk in document_chunks(row, page_limit=pages)]
    added = 0
    for start in range(0, len(prepared), 24):
        batch = prepared[start:start + 24]
        prior = collection.get(ids=[row["id"] for row in batch], include=["metadatas"])
        existing = dict(zip(prior["ids"], prior["metadatas"]))
        changed = [row for row in batch if row["id"] in existing and row["metadata"] != existing[row["id"]]]
        if changed:
            collection.update(ids=[row["id"] for row in changed], metadatas=[row["metadata"] for row in changed])
        missing = [row for row in batch if row["id"] not in existing]
        if not missing:
            continue
        texts = [row["text"] for row in missing]
        collection.upsert(ids=[row["id"] for row in missing], documents=texts,
                          metadatas=[row["metadata"] for row in missing],
                          embeddings=embed_texts(texts, endpoint=endpoint))
        added += len(missing)
    return {**index_stats(collection), "added": added, "requested_documents": len(rows), "model_digest": digest}


def index_stats(collection):
    """Count actual indexed documents, physical pages and stored chunks."""
    data = collection.get(include=["metadatas"])
    rows = data["metadatas"]
    return {"chunks": collection.count(), "documents": len({row["sha256"] for row in rows}),
            "pages": len({(row["sha256"], row["page"]) for row in rows}),
            "collection": COLLECTION, "metric": "cosine", "model": EMBED_MODEL, "dimensions": DIMENSIONS}


def main():
    """Create a bounded local index and print actual counts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--documents", type=int, default=12)
    parser.add_argument("--pages", type=int, default=12)
    parser.add_argument("--endpoint", default=LOCAL_ENDPOINT)
    args = parser.parse_args()
    print(json.dumps(build_index(args.database, args.index, documents=args.documents, pages=args.pages,
                                 endpoint=args.endpoint), indent=2))


if __name__ == "__main__":
    main()
