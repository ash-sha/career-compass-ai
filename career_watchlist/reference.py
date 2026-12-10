"""Import versioned GOV.UK reference snapshots and verify names without fuzzy approval."""

import hashlib
import re
import unicodedata
from difflib import SequenceMatcher

from bs4 import BeautifulSoup

from database.recruitment_store import encode
from pipeline.collection_http import utc_now
from .fetch import https_url

SOURCES = {
    "hosts": "https://www.gov.uk/government/publications/ukri-endorsement-employing-or-hosting-institutions-global-talent-visa/ukri-list-of-approved-research-organisations",
    "funders": "https://www.gov.uk/government/publications/ukri-endorsement-endorsed-funders-global-talent-visa/uk-research-and-innovation-endorsed-funders",
    "guidance": "https://www.gov.uk/global-talent-researcher-academic/uk-research-innovation-endorsement",
}
SPONSOR_REGISTER = "https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers"


def normalize(name):
    """Normalize punctuation, case and a leading article, preserving identity modifiers."""
    text = unicodedata.normalize("NFKC", name).casefold().replace("&", " and ")
    return re.sub(r"^the ", "", " ".join(re.findall(r"[^\W_]+", text)))


def snapshot(kind, html):
    """Read canonical GOV.UK content and reject a broken or mismatched reference download."""
    if len(html) > 800_000 or kind not in SOURCES:
        raise ValueError("Use a bounded, recognized GOV.UK reference snapshot.")
    soup = BeautifulSoup(html, "html.parser")
    canonical = soup.select_one("link[rel=canonical]")
    if not canonical or canonical.get("href") != SOURCES[kind]:
        raise ValueError("The snapshot canonical URL does not match the official source.")
    meta = soup.select_one('meta[name="govuk:public-updated-at"]') or soup.select_one('meta[name="govuk:updated-at"]')
    updated = meta.get("content", "")[:10] or None if meta else None
    if kind == "guidance":
        heading = soup.select_one("main #eligibility")
        if heading is None:
            raise ValueError("The official eligibility section was not found.")
        sections = []
        for node in heading.next_siblings:
            if getattr(node, "name", None) == "h2":
                break
            if getattr(node, "name", None) in {"h3", "p", "ul"}:
                sections.append(node.get_text(" ", strip=True))
        if len(" ".join(sections)) < 200:
            raise ValueError("The official criteria could not be read completely.")
        return updated, [], sections
    selector = "#approved-research-organisations" if kind == "hosts" else "#endorsed-funders"
    if not soup.select_one("main " + selector):
        raise ValueError("The official list heading was not found.")
    names = []
    for item in soup.select("main .govspeak ul > li"):
        # Group rows keep their names, while nested list entries are captured independently.
        name = " ".join(child.get_text(" ", strip=True) if getattr(child, "name", None) else str(child).strip()
                        for child in item.children if getattr(child, "name", None) not in {"ul", "ol", "sup"}).strip()
        if name:
            names.append(" ".join(name.split()))
    if len(names) < 10:
        raise ValueError("The official list is unexpectedly short.")
    return updated, list(dict.fromkeys(names)), None


def import_snapshot(db, kind, html, *, retrieved_at=None):
    """Keep each unique content version and its entries in one transaction."""
    updated, names, guidance = snapshot(kind, html)
    previous = db.execute("""SELECT id FROM official_reference_versions WHERE kind=?
                            ORDER BY COALESCE(updated,'') DESC,id DESC LIMIT 1""", (kind,)).fetchone()
    earlier = {row[0] for row in db.execute("SELECT name FROM official_reference_entries WHERE version_id=?",
                                           (previous[0],))} if previous else set()
    digest = hashlib.sha256(encode([updated, names, guidance]).encode()).hexdigest()
    cursor = db.execute("""INSERT INTO official_reference_versions(kind,url,updated,retrieved_at,digest,guidance)
                         VALUES(?,?,?,?,?,?) ON CONFLICT(kind,digest) DO NOTHING""",
                        (kind, SOURCES[kind], updated, retrieved_at or utc_now(), digest,
                         encode(guidance) if guidance else None))
    if cursor.rowcount:
        db.executemany("INSERT INTO official_reference_entries VALUES(?,?,?)",
                       ((cursor.lastrowid, name, normalize(name)) for name in names))
    added, removed = sorted(set(names) - earlier), sorted(earlier - set(names))
    return {"kind": kind, "entries": len(names), "updated": updated, "inserted": bool(cursor.rowcount),
            "added_count": len(added) if cursor.rowcount else 0,
            "removed_count": len(removed) if cursor.rowcount else 0,
            "added_sample": added[:20] if cursor.rowcount else [], "removed_sample": removed[:20] if cursor.rowcount else []}


def latest(db):
    """Read one provenance-bearing snapshot per type, including reviewed aliases."""
    result = {}
    for row in db.execute("""SELECT * FROM official_reference_versions AS v WHERE id=(
                         SELECT id FROM official_reference_versions AS older WHERE older.kind=v.kind
                         ORDER BY COALESCE(older.updated,'') DESC,older.id DESC LIMIT 1)"""):
        item = dict(row)
        item["entries"] = {}
        for entry in db.execute("SELECT name,name_key FROM official_reference_entries WHERE version_id=?", (row["id"],)):
            item["entries"].setdefault(entry["name_key"], []).append(entry["name"])
        item["aliases"] = {}
        for alias in db.execute("SELECT * FROM official_reference_aliases WHERE kind=?", (row["kind"],)):
            item["aliases"].setdefault(alias["alias_key"], []).append((alias["name_key"], alias["evidence_url"]))
        result[row["kind"]] = item
    return result


def verify_alias(db, kind, official_name, alias, evidence_url):
    """Save an operator-reviewed alias only for a current official list entry."""
    version = latest(db).get(kind)
    name_key, alias_key = normalize(official_name), normalize(alias)
    if kind not in {"hosts", "funders"} or not alias_key or not version or name_key not in version["entries"]:
        raise ValueError("Choose an official name from the current host or funder snapshot.")
    url = https_url(evidence_url)
    db.execute("""INSERT INTO official_reference_aliases VALUES(?,?,?,?)
                  ON CONFLICT(kind,name_key,alias_key) DO UPDATE SET evidence_url=excluded.evidence_url""",
               (kind, name_key, alias_key, url))
    return {"official_name": official_name, "alias": alias, "source_url": url}


def identity(name, version):
    """Verify exact or reviewed aliases, and present similar names only for manual review."""
    if not version:
        return {"status": "unknown"}
    evidence = {key: version[key] for key in ("url", "updated", "retrieved_at")}
    key = normalize(name)
    matches = [(entry, None) for entry in version["entries"].get(key, ())]
    for official, alias_source in version["aliases"].get(key, ()):
        matches.extend((entry, alias_source) for entry in version["entries"].get(official, ()))
    if len({entry for entry, _ in matches}) == 1:
        entry, citation = matches[0]
        return {"status": "verified", "name": entry, "alias_source": citation, **evidence}
    similar = [entry for entry, _ in matches]
    if not similar and len(key) >= 8:
        for value, entries in version["entries"].items():
            if SequenceMatcher(None, key, value).ratio() >= .86:
                similar.extend(entries)
    return {"status": "potential" if similar else "not_found", "candidates": sorted(set(similar))[:5], **evidence}
