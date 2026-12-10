"""Small loopback-only Ollama client shared by indexing and assistant generation."""

import json
from math import isfinite
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from pipeline.collection_http import NoRedirect

EMBED_MODEL = "embeddinggemma:latest"
CHAT_MODEL = "qwen2.5:7b"
DIMENSIONS = 768
LOCAL_ENDPOINT = "http://127.0.0.1:11434"


def ollama(path, payload=None, *, endpoint=LOCAL_ENDPOINT, timeout=60):
    """Send bounded JSON over loopback with redirects disabled."""
    url = urlsplit(endpoint)
    if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or url.username or url.path not in {"", "/"} or url.query or url.fragment):
        raise ValueError("Ollama endpoint must be local loopback HTTP")
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(endpoint.rstrip("/") + path, data=body, headers={"Content-Type": "application/json"})
    # Private loopback input must never be routed through an environment HTTP proxy.
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
        output = response.read(16 * 1024 * 1024 + 1)
    if len(output) > 16 * 1024 * 1024:
        raise ValueError("Ollama response exceeded the byte limit")
    return json.loads(output)


def model_digest(model, *, endpoint=LOCAL_ENDPOINT):
    """Read the installed model identity without downloading anything."""
    tags = ollama("/api/tags", endpoint=endpoint, timeout=5)
    for entry in tags["models"]:
        if entry.get("name") == model and entry.get("digest"):
            return entry["digest"]
    raise ValueError(f"Local Ollama model is unavailable: {model}")


def embed_texts(texts, *, endpoint=LOCAL_ENDPOINT):
    """Embed a small batch and verify dimensions before any vector is stored."""
    if not 1 <= len(texts) <= 24:
        raise ValueError("Use 1–24 inputs per embedding request")
    response = ollama("/api/embed", {"model": EMBED_MODEL, "input": texts, "truncate": False},
                      endpoint=endpoint, timeout=150)
    vectors = response["embeddings"]
    if len(vectors) != len(texts) or any(
        len(vector) != DIMENSIONS or not all(isfinite(value) for value in vector) for vector in vectors
    ):
        raise ValueError("Unexpected embedding dimensions or batch size")
    return vectors
