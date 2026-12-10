"""Inspect copies of the historical Chroma and SQLite index without changing either original."""

import hashlib
import json
import shutil
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from pipeline.ssc_snapshot import DATA_ROOT


def audit_legacy(root=DATA_ROOT):
    """Reconcile stored passages, document identifiers and real vector shapes."""
    import chromadb

    corpus_names = {path.name for path in (root / "raw_pdfs" / "ssc").glob("*.pdf")}
    with TemporaryDirectory() as temporary:
        copy = Path(temporary)
        shutil.copytree(root / "chroma_db", copy / "chroma_db")
        for path in root.glob("rag_index.sqlite3*"):
            shutil.copy2(path, copy / path.name)
        client = chromadb.PersistentClient(path=str(copy / "chroma_db"))
        results = []
        for listed in client.list_collections():
            collection = client.get_collection(listed.name, embedding_function=None)
            count = collection.count()
            documents, pages, signatures, shape = set(), set(), set(), Counter()
            keys = set()
            for start in range(0, count, 512):
                batch = collection.get(limit=512, offset=start, include=["embeddings", "documents", "metadatas"])
                if batch["embeddings"] is not None:
                    shape.update(len(row) for row in batch["embeddings"])
                for text, metadata in zip(batch["documents"], batch["metadatas"]):
                    pdf, page = metadata["pdf_file"], metadata["page_number"]
                    documents.add(pdf)
                    pages.add((pdf, page))
                    signatures.add((pdf, page, hashlib.sha256(text.encode()).hexdigest()))
                    keys.update(metadata)
            indexed_names = {Path(path).name for path in documents}
            results.append({"collection": listed.name, "stored_chunks": count, "unique_pdf_paths": len(documents),
                            "current_historical_pdf_filenames_seen": len(indexed_names & corpus_names),
                            "historical_pdf_filenames_missing": len(corpus_names - indexed_names),
                            "indexed_pdf_filenames_outside_snapshot": len(indexed_names - corpus_names),
                            "unique_pdf_pages": len(pages), "duplicate_same_path_page_text": count - len(signatures),
                            "retrievable_vectors_by_dimensions": dict(shape), "metric": collection.configuration["hnsw"]["space"],
                            "metadata_fields": sorted(keys)})
        database = copy / "rag_index.sqlite3"
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            count, documents, text = db.execute(
                "SELECT count(*),count(DISTINCT document_key),count(DISTINCT chunk_text) FROM rag_chunks"
            ).fetchone()
            blobs = db.execute("SELECT length(embedding),count(*) FROM rag_chunks GROUP BY 1").fetchall()
            meta = db.execute("SELECT key,value FROM rag_meta").fetchall()
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            main_only = db.execute("SELECT count(*) FROM rag_chunks").fetchone()[0]
        return {"legacy_chroma": results, "legacy_sqlite": {"passages_with_wal": count,
                "passages_main_file_only": main_only, "unique_document_keys": documents,
                "unique_passage_texts": text, "stored_blobs_by_byte_size": blobs, "configured_metadata": meta}}


if __name__ == "__main__":
    print(json.dumps(audit_legacy(), indent=2))
