"""Persist the private owner workspace and source observations in one local SQLite store."""

import csv
import io
import json
import os
import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from database.recruitment_store import encode
from .fetch import https_url
from . import intelligence, reference, relevance, semantic

DEFAULT_STORE = Path(__file__).resolve().parents[1] / "data" / "career_watchlist.sqlite3"
SCHEMA = Path(__file__).with_name("schema.sql").read_text()
OWNER = "local-owner"

KINDS = ("central_government", "state_government", "psu", "company", "university", "research", "autonomous")
PREFERENCES = ("titles", "skills", "countries", "locations", "employment_types", "experience",
               "work_modes", "visa", "qualifications", "notifications", "research_interests", "salary", "funding")


class Employer(BaseModel):
    """An operator-supplied employer and career endpoint, optionally attached to a watchlist."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=140)
    kind: Literal[KINDS]
    country: str = Field(pattern="^[A-Za-z]{2}$")
    homepage: str = Field(max_length=1800)
    career_url: str = Field(max_length=1800)
    interval_hours: Literal[24, 48, 72, 168] = 24
    notes: str = Field("", max_length=500)
    watchlist_id: int | None = None


class Watchlist(BaseModel):
    """Keep matching inputs typed and small. Values never leave the workspace."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    preferences: dict[str, list[str]] = Field(default_factory=dict, max_length=13)
    title_aliases: dict[str, list[str]] = Field(default_factory=dict, max_length=30)
    interest_description: str = Field("", max_length=600)
    weights: dict[str, int] = Field(default_factory=dict, max_length=6)

    def normalized(self):
        """Validate the keys and normalize preference values for read models."""
        result = {}
        for key, values in self.preferences.items():
            if key not in PREFERENCES or len(values) > (40 if key == "titles" else 20) or any(not v.strip() or len(v) > 100 for v in values):
                raise ValueError("Use supported preferences with at most 20 nonempty values per field.")
            result[key] = list(dict.fromkeys(value.strip() for value in values))
        aliases = {}
        for target, alternatives in self.title_aliases.items():
            if (not target.strip() or len(target) > 100 or len(alternatives) > 8
                    or any(not value.strip() or len(value) > 100 for value in alternatives)):
                raise ValueError("Use up to eight nonempty title aliases per target role.")
            aliases[target.strip()] = [value.strip() for value in alternatives]
        if aliases:
            result["title_aliases"] = aliases
        if self.interest_description:
            result["interest_description"] = self.interest_description
        if self.weights:
            if (self.weights.keys() != relevance.WEIGHTS.keys() or sum(self.weights.values()) != 100
                    or any(value < 0 or value > 50 for value in self.weights.values())):
                raise ValueError("Provide all six weights, each 0–50, adding up to 100.")
            result["weights"] = self.weights
        return result


@contextmanager
def connect(path):
    """Open, commit or roll back, then close one foreign-key enforcing connection."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Database creation uses owner-only permissions without changing an existing file.
    handle = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(handle)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.executescript(SCHEMA)
        with db:
            yield db
    finally:
        db.close()


def required(db, query, parameters):
    """Return a row or signal a missing workspace record."""
    row = db.execute(query, parameters).fetchone()
    if row is None:
        raise KeyError("Record was not found.")
    return row


def watchlist(db, key, owner=OWNER):
    """Scope a watchlist to the local owner."""
    return required(db, "SELECT * FROM watchlists WHERE id=? AND owner=?", (key, owner))


def subscription(db, key, organisation, subscribed):
    """Change membership without modifying shared source or vacancy records."""
    watchlist(db, key)
    required(db, "SELECT id FROM organisations WHERE id=?", (organisation,))
    if subscribed:
        db.execute("INSERT OR IGNORE INTO watchlist_subscriptions VALUES (?, ?)", (key, organisation))
    else:
        db.execute("DELETE FROM watchlist_subscriptions WHERE watchlist_id=? AND organisation_id=?", (key, organisation))


def register(db, employer):
    """Reuse the exact matching employer for another source, rejecting conflicting identities."""
    name_key = " ".join(employer.name.casefold().split())
    homepage = https_url(employer.homepage)
    url = https_url(employer.career_url)
    country = employer.country.upper()
    db.execute("""INSERT INTO organisations(name,name_key,kind,country,homepage,notes) VALUES(?,?,?,?,?,?)
                  ON CONFLICT(name_key,country) DO NOTHING""",
               (employer.name, name_key, employer.kind, country, homepage, employer.notes))
    organisation = required(db, "SELECT * FROM organisations WHERE name_key=? AND country=?", (name_key, country))
    if organisation["homepage"] != homepage or organisation["kind"] != employer.kind:
        raise ValueError("An employer with that name and country already has different registration details.")
    cursor = db.execute("""INSERT INTO sources(organisation_id,url,interval_hours,rights_confirmed)
                           VALUES(?,?,?,0) ON CONFLICT(url) DO NOTHING""",
                        (organisation["id"], url, employer.interval_hours))
    if cursor.rowcount != 1:
        raise ValueError("This career URL is already registered.")
    if employer.watchlist_id is not None:
        subscription(db, employer.watchlist_id, organisation["id"], True)
    return {"organisation_id": organisation["id"], "source_id": cursor.lastrowid}


def import_employers(db, text, format_name):
    """Validate the batch before writing and let the caller roll back on any row error."""
    if format_name == "csv":
        reader = csv.DictReader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
        headers = reader.fieldnames or []
        if len(headers) != len(set(headers)) or not set(headers) <= Employer.model_fields.keys():
            raise ValueError("Use unique column names from the import template.")
        try:
            rows = [{key: value for key, value in row.items() if value not in (None, "")} for row in reader]
        except csv.Error as error:
            raise ValueError("The CSV contains malformed rows.") from error
        for row in rows:
            try:
                for key in ("interval_hours", "watchlist_id"):
                    if key in row:
                        row[key] = int(row[key])
            except (TypeError, ValueError) as error:
                raise ValueError("Use whole numbers for frequency and watchlist ID.") from error
    else:
        try:
            rows = json.loads(text)
        except (json.JSONDecodeError, RecursionError) as error:
            raise ValueError("Use a valid JSON array of employer records.") from error
    if not isinstance(rows, list) or not 1 <= len(rows) <= 50:
        raise ValueError("Import between 1 and 50 employer rows.")
    results = []
    for index, row in enumerate(rows, 1):
        try:
            results.append(register(db, Employer.model_validate(row)))
        except ValidationError as error:
            raise ValueError(f"Row {index} has invalid employer fields.") from error
        except (ValueError, KeyError) as error:
            raise ValueError(f"Row {index}: {error.args[0]}") from error
    return results


def latest_state(db):
    """Load local organization and source status without exposing it to government routes."""
    sources = []
    for row in db.execute("""SELECT s.*, c.adapter_key, c.selectors, c.tested_at, c.approved_at FROM sources s
                           LEFT JOIN source_configs c ON c.source_id=s.id AND c.revision=s.revision ORDER BY s.id"""):
        item = dict(row)
        for key in ("selectors", "inspection"):
            item[key] = json.loads(item[key]) if item[key] else None
        if item["selectors"]:
            item["adapter_key"] = item["selectors"].get("adapter_type", "static_html")
        runs = db.execute("""SELECT r.mode,r.status,r.message,r.finished_at,r.vacancy_count,
                             m.listings_observed,m.listing_pages,m.detail_pages,m.detail_reuses,c.payload AS coverage
                             FROM source_runs r LEFT JOIN source_run_metrics m ON r.id=m.run_id
                             LEFT JOIN source_run_coverage c ON r.id=c.run_id
                             WHERE r.source_id=? ORDER BY r.id DESC LIMIT 6""", (row["id"],)).fetchall()
        item["runs"] = [{**dict(run), "coverage": json.loads(run["coverage"]) if run["coverage"] else None} for run in runs]
        item["can_restore"] = bool(db.execute("""SELECT 1 FROM source_configs WHERE source_id=?
                                 AND revision<>? AND approved_at IS NOT NULL LIMIT 1""",
                                 (row["id"], row["revision"] or 0)).fetchone())
        success = db.execute("""SELECT MAX(finished_at) FROM source_runs
                       WHERE source_id=? AND mode='collection' AND status='succeeded'""", (row["id"],)).fetchone()
        item["last_success"] = success[0]
        sources.append(item)
    lists = []
    for row in db.execute("SELECT id,name,preferences FROM watchlists WHERE owner=? ORDER BY id", (OWNER,)):
        members = db.execute("SELECT organisation_id FROM watchlist_subscriptions WHERE watchlist_id=?", (row["id"],))
        lists.append({**dict(row), "preferences": json.loads(row["preferences"]),
                      "members": [member[0] for member in members]})
    hosts = reference.latest(db).get("hosts")
    return {"organisations": [{**dict(row), "ukri": reference.identity(row["name"], hosts)}
                              for row in db.execute("SELECT * FROM organisations ORDER BY name")],
            "sources": sources, "watchlists": lists}


def preserve_detail_fields(current, previous):
    """Keep the last detail evidence when this observation covered only the listing."""
    new_fields = current["evidence"]["fields"]
    old_fields = previous["evidence"]["fields"]
    current_has_detail = any(item.get("url") and item["url"] != current["evidence"]["url"]
                             for item in new_fields.values())
    if current_has_detail:
        return
    for name, item in old_fields.items():
        if item.get("url") and item["url"] != previous["evidence"]["url"] and name in previous:
            current[name] = previous[name]
            new_fields[name] = item


def save_vacancies(db, source_id, run_id, observed_at, result):
    """Upsert by stable ID or detail URL and append evidence for meaningful changes."""
    counts = dict(new=0, changed=0, known=0, removed=0)
    seen = set()
    for vacancy in result["vacancies"]:
        candidates = db.execute("""SELECT * FROM vacancies WHERE source_id=? AND
                                  (vacancy_key=? OR detail_url=?)""",
                                (source_id, vacancy["key"], vacancy["detail_url"])).fetchall()
        if len(candidates) > 1 or (candidates and candidates[0]["id"] in seen):
            result["status"] = "partial"
            result["message"] = "Conflicting vacancy identifiers require source review."
            continue
        previous = candidates[0] if candidates else None
        if (previous and previous["vacancy_key"].startswith("id:") and vacancy["external_id"]
                and previous["vacancy_key"] != vacancy["key"]):
            result["status"] = "partial"
            result["message"] = "A vacancy URL changed its external identifier and requires review."
            continue
        if previous and vacancy["detail_url"] == previous["detail_url"]:
            preserve_detail_fields(vacancy, json.loads(previous["payload"]))
        payload = encode(vacancy)
        digest = sha256(payload.encode()).hexdigest()
        if previous:
            key = previous["id"]
            event = "changed" if (previous["digest"], previous["status"]) != (digest, vacancy["status"]) else "known"
            stable_key = vacancy["key"] if vacancy["external_id"] else previous["vacancy_key"]
            db.execute("""UPDATE vacancies SET last_seen=?, status=?, misses=0, digest=?, payload=?,
                          detail_url=?, vacancy_key=? WHERE id=?""",
                       (observed_at, vacancy["status"], digest, payload, vacancy["detail_url"], stable_key, key))
        else:
            cursor = db.execute("""INSERT INTO vacancies(source_id,vacancy_key,detail_url,first_seen,last_seen,status,digest,payload)
                                   VALUES(?,?,?,?,?,?,?,?)""",
                                (source_id, vacancy["key"], vacancy["detail_url"], observed_at, observed_at,
                                 vacancy["status"], digest, payload))
            key, event = cursor.lastrowid, "new"
        seen.add(key)
        counts[event] += 1
        if event != "known":
            db.execute("INSERT INTO vacancy_observations(vacancy_id,run_id,event,payload) VALUES(?,?,?,?)",
                       (key, run_id, event, payload))
    if result["status"] == "succeeded":
        for row in db.execute("SELECT id,misses,status FROM vacancies WHERE source_id=?", (source_id,)).fetchall():
            if row["id"] in seen or row["status"] in {"closed", "removed"}:
                continue
            misses = row["misses"] + 1
            if misses < 2:
                db.execute("UPDATE vacancies SET misses=? WHERE id=?", (misses, row["id"]))
                continue
            db.execute("UPDATE vacancies SET misses=?,status='removed' WHERE id=?", (misses, row["id"]))
            db.execute("INSERT INTO vacancy_observations(vacancy_id,run_id,event,payload) VALUES(?,?,'removed',?)",
                       (row["id"], run_id, encode({"reason": "Absent from two complete scans"})))
            counts["removed"] += 1
    return counts


def match(vacancy, preferences):
    """Expose the deterministic factor score to detail sampling."""
    result = relevance.rank(vacancy, preferences)
    return result["score"], result["reasons"]


def vacancy_rows(db, watchlist_id, *, owner=OWNER):
    """Read subscribed private vacancies in stable order without a model call."""
    watchlist(db, watchlist_id, owner)
    rows = db.execute("""SELECT v.*,o.name,o.country AS employer_country,
                         (SELECT MAX(id) FROM vacancy_observations WHERE vacancy_id=v.id) AS observation_id,
                         (SELECT event FROM vacancy_observations WHERE vacancy_id=v.id ORDER BY run_id DESC LIMIT 1) AS change,
                         (SELECT r.finished_at FROM vacancy_observations ob JOIN source_runs r ON r.id=ob.run_id
                          WHERE ob.vacancy_id=v.id AND ob.event IN ('new','changed') ORDER BY ob.run_id DESC LIMIT 1) AS observed
                         FROM vacancies v JOIN sources s ON s.id=v.source_id
                         JOIN organisations o ON o.id=s.organisation_id JOIN watchlist_subscriptions w
                         ON w.organisation_id=o.id WHERE w.watchlist_id=? ORDER BY v.id""", (watchlist_id,))
    return [{**json.loads(row["payload"]), "id": row["id"], "employer": row["name"],
             "first_seen": row["first_seen"], "last_seen": row["last_seen"], "evidence_observed_at": row["observed"],
             "employer_country": row["employer_country"], "observation_id": row["observation_id"] or 0,
             "new": row["first_seen"] == row["last_seen"], "status": row["status"], "change": row["change"]} for row in rows]


def results(db, watchlist_id, *, owner=OWNER):
    """Combine private preference vectors and independent official/vacancy evidence."""
    preferences = json.loads(watchlist(db, watchlist_id, owner)["preferences"])
    query = semantic.current_vector(db, "watchlist", watchlist_id, semantic.query_text(preferences))
    versions = reference.latest(db)
    ranked = [assessment(db, vacancy, preferences, versions, query) for vacancy in vacancy_rows(db, watchlist_id, owner=owner)]
    ranked.sort(key=lambda item: (item["status"] not in {"unknown", "open"}, -item["score"], item["title"], item["id"]))
    return ranked


def assessment(db, vacancy, preferences, versions, query):
    """Build one watchlist assessment from cached vectors and evidence."""
    similarity = None
    if query:
        document = semantic.current_vector(db, "vacancy", vacancy["id"], semantic.vacancy_text(vacancy), digest=query[0])
        if document:
            similarity = semantic.dot_cosine(query[1], document[1])
    rank = relevance.rank(vacancy, preferences, similarity)
    return {**vacancy, **rank, "career_evidence": intelligence.assess(vacancy, versions)}


def refresh_semantics(db, watchlist_id):
    """Build a selected watchlist's private vectors and leave the government index untouched."""
    preferences = json.loads(watchlist(db, watchlist_id)["preferences"])
    return semantic.refresh(db, watchlist_id, preferences, vacancy_rows(db, watchlist_id))
