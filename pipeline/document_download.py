"""Download and preserve standalone PDFs by SHA-256.

Inputs are a document URL, bounded HTTP opener, content directory and optional
cached metadata. The collector uses the returned hash, path and HTTP validators
for its per-run manifest. The original filename stays in source metadata.
"""

import hashlib  # Compute SHA-256 as bytes arrive.
import os  # Publish a completed document without replacing an existing file.
import re  # Check the PDF header and the cached SHA-256 format.
from http.client import HTTPException  # Report incomplete transfer as a retryable transport error.
from pathlib import Path  # Build paths from a verified hash instead of source filenames.
from tempfile import NamedTemporaryFile  # Allocate an exclusive partial file.

from .collection_http import CollectionError, read_with_retry

CHUNK_SIZE = 65536
PDF_HEADER = re.compile(rb"%PDF-[12]\.[0-9](?:\r|\n|[ \t])")


def content_directory(path):
    """Create and check a collection-owned directory, without following a final symlink."""
    path = Path(path)
    if path.is_symlink():
        raise CollectionError("unsafe_path", f"Collection directory is a symlink: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def file_hash(path):
    """Fingerprint a complete local file when confirming earlier content."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def known_blob(directory, metadata):
    """Return the verified cached blob for a prior response, if it remains on disk."""
    sha256 = (metadata or {}).get("content_sha256")
    if not isinstance(sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", sha256):
        return None
    path = directory / f"{sha256}.pdf"
    if path.is_symlink() or not path.is_file() or file_hash(path) != sha256:
        return None
    return path


def download_document(url, directory, *, opener, max_bytes, previous=None, timeout=10):
    """Stream a PDF into a content-addressed path and report cache/duplicate outcomes."""
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    directory = content_directory(directory)
    cached = known_blob(directory, previous)
    headers = {"Accept": "application/pdf, application/octet-stream"}
    if cached is not None:
        # Only send conditional validators when the referenced bytes still exist and verify.
        if previous.get("etag"):
            headers["If-None-Match"] = previous["etag"]
        if previous.get("last_modified"):
            headers["If-Modified-Since"] = previous["last_modified"]

    def store_response(response):
        """Validate one HTTP response and publish complete PDF bytes atomically."""
        if response.code == 304:
            if cached is None or len(headers) == 1:
                raise CollectionError("invalid_response", "Received 304 without a valid conditional cache")
            return {
                "status": "not_modified", "content_sha256": previous["content_sha256"],
                "local_path": str(cached), "media_type": "application/pdf",
                "file_size": cached.stat().st_size, "etag": response.headers.get("ETag") or previous.get("etag"),
                "last_modified": response.headers.get("Last-Modified") or previous.get("last_modified"),
                "duplicate_content": True,
            }
        if response.code != 200:
            raise CollectionError("invalid_response", f"Expected full HTTP 200 PDF, got {response.code}")
        content_type = response.headers.get_content_type()
        if response.headers.get("Content-Type") and content_type not in {"application/pdf", "application/octet-stream"}:
            raise CollectionError("unsupported_format", f"Expected a PDF, received {content_type}")
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise CollectionError("invalid_response", "Unexpected document content encoding")
        declared = response.headers.get("Content-Length")
        if declared is not None:
            if not declared.isascii() or not declared.isdigit():
                raise CollectionError("invalid_response", "Invalid document Content-Length")
            if int(declared) > max_bytes:
                raise CollectionError("size_limit", "Document exceeds download byte limit")

        temp_path = None
        fingerprint = hashlib.sha256()
        size = 0
        tail = b""
        try:
            with NamedTemporaryFile(dir=directory, prefix=".partial-", delete=False) as temporary:
                temp_path = Path(temporary.name)
                # The first read is small and rejects mislabeled HTML before the full transfer.
                prefix = response.read(min(16, max_bytes))
                if not PDF_HEADER.match(prefix):
                    raise CollectionError("invalid_pdf", "Response does not start with a PDF header")
                chunk = prefix
                while chunk:
                    size += len(chunk)
                    if size > max_bytes:
                        raise CollectionError("size_limit", "Document exceeds download byte limit")
                    fingerprint.update(chunk)
                    temporary.write(chunk)
                    tail = (tail + chunk)[-1024:]
                    chunk = response.read(min(CHUNK_SIZE, max_bytes - size + 1))
                if declared is not None and size != int(declared):
                    raise HTTPException("Incomplete PDF transfer: Content-Length mismatch")
                if not tail.rstrip().endswith(b"%%EOF"):
                    raise CollectionError("invalid_pdf", "PDF is missing its closing marker")
                temporary.flush()
                os.fsync(temporary.fileno())

            sha256 = fingerprint.hexdigest()
            destination = directory / f"{sha256}.pdf"
            try:
                # link() publishes a complete file and fails if another file already owns the name.
                os.link(temp_path, destination)
                duplicate = False
            except FileExistsError:
                if known_blob(directory, {"content_sha256": sha256}) is None:
                    raise CollectionError("content_conflict", "Existing hash path does not contain the expected bytes")
                duplicate = True
            return {
                "status": "downloaded", "local_path": str(destination),
                "content_sha256": sha256, "media_type": "application/pdf", "file_size": size,
                "etag": response.headers.get("ETag"), "last_modified": response.headers.get("Last-Modified"),
                "duplicate_content": duplicate,
            }
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)  # Successful links remain intact after unlinking the temporary name.

    return read_with_retry(url, store_response, opener=opener, headers=headers, timeout=timeout)
