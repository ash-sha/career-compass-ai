"""Read physical PDF pages and optionally OCR a bounded subset.

Uses installed Poppler commands for page count, layout-aware text and images.
The processor calls these functions for local PDFs only. Tesseract is used
only when an explicit OCR attempt budget is available.
"""

import os  # Use a stable locale for parsing tool output.
import re  # Extract the physical count and explicit printed footer labels.
import subprocess  # Run local PDF tools with timeouts and no shell.
import tempfile  # Keep rasterized pages out of the preserved corpus.
from pathlib import Path

# Existing notebook wrappers use full-width separator lines around physical markers.
LEGACY_MARKER = re.compile(
    r"(?m)^={60,}\nPAGE ([0-9]+)\n(?:TEXT SOURCE: ([^\n]+)\n)?={60,}(?:\n|\Z)"
)
PRINTED_FOOTER = re.compile(r"\s*Page\s+([0-9]+|[ivxlcdm]+)(?:\s+of\s+[0-9]+)?\s*", re.IGNORECASE)
CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Preserve tabs, repeated interior spaces, blank lines and Unicode punctuation.


def run_tool(arguments, *, timeout=60):
    """Run one local command and turn failures into readable processing errors."""
    try:
        return subprocess.run(arguments, capture_output=True, check=True, timeout=timeout,
                              env={**os.environ, "LC_ALL": "C"})
    except FileNotFoundError as error:
        raise ValueError(f"Missing local command: {arguments[0]}") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"{arguments[0]} exceeded {timeout} seconds") from error
    except subprocess.CalledProcessError as error:
        details = error.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"{arguments[0]} failed: {details[:500]}") from error


def physical_page_count(path):
    """Ask Poppler for the physical count, independent of printed page numbers."""
    result = run_tool(["pdfinfo", str(path)])
    match = re.search(rb"(?m)^Pages:\s+([1-9][0-9]*)\s*$", result.stdout)
    if not match:
        raise ValueError("pdfinfo did not return a positive physical page count")
    return int(match.group(1))


def extract_layout(path, expected_pages):
    """Extract embedded text with spatial spacing and preserve empty physical pages."""
    result = run_tool(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"])
    parts = result.stdout.decode("utf-8").split("\f")
    if parts[-1] == "":
        parts.pop()  # Poppler emits a final form feed after the last physical page.
    if len(parts) != expected_pages:
        raise ValueError("embedded text page boundaries differ from the physical PDF count")
    return parts, bool(result.stderr.strip())


def image_pages(path):
    """Return physical pages containing images, as reported by Poppler."""
    result = run_tool(["pdfimages", "-list", str(path)])
    pages = set()
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        match = re.match(r"\s*([1-9][0-9]*)\s+\d+\s+(?:image|mask|smask|stencil)\b", line)
        if match:
            pages.add(int(match.group(1)))
    return pages


def read_legacy_pages(raw, expected_pages):
    """Read historical PAGE blocks and require exact one-based page coverage."""
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    markers = list(LEGACY_MARKER.finditer(normalized))
    if [int(match.group(1)) for match in markers] != list(range(1, expected_pages + 1)):
        raise ValueError("historical text markers do not match physical page numbers")
    if normalized[:markers[0].start()].strip():
        raise ValueError("historical text has data outside its page blocks")
    pages = []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(normalized)
        pages.append({"method": marker.group(2), "raw_text": normalized[marker.end():end]})
    return pages


def clean_text(text):
    """Remove control characters and trailing padding without collapsing table spacing."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = CONTROLS.sub("", text)
    return "\n".join(line.rstrip(" \t") for line in text.split("\n")).strip("\n")


def needs_ocr(text):
    """Use the historical notebook's rough 80-character and 0.25 alphanumeric checks."""
    characters = [character for character in text if not character.isspace()]
    return (
        len(characters) < 80 or text.count("\ufffd") > 0
        or sum(character.isalnum() for character in characters) / len(characters) < 0.25
    )


def printed_page(text):
    """Read an explicit trailing 'Page n' label without guessing from a lone number."""
    lines = [line for line in text.split("\n") if line.strip()]
    if not lines:
        return None
    match = PRINTED_FOOTER.fullmatch(lines[-1])
    return match.group(1) if match else None


def ocr_page(path, page, language):
    """Render one page at 300 DPI, then run Tesseract without editing the PDF."""
    with tempfile.TemporaryDirectory(prefix="career-compass-ocr-") as directory:
        prefix = Path(directory) / "page"
        run_tool(["pdftoppm", "-f", str(page), "-l", str(page), "-r", "300",
                  "-png", "-singlefile", str(path), str(prefix)])
        result = run_tool(["tesseract", str(prefix.with_suffix(".png")), "stdout", "-l", language,
                           "--oem", "3", "--psm", "3"])
    return result.stdout.decode("utf-8")
