"""Validate and store local profiles separately from recruitment and retrieval data."""

import json
import math
import os
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

DEFAULT_PROFILES = Path(__file__).resolve().parents[1] / "data" / "profiles.sqlite3"
LEVELS = {"school", "diploma", "undergraduate", "postgraduate", "doctoral", "professional"}
CATEGORY_LABELS = {
    "central": {"UR", "EWS", "OBC", "SC", "ST"},
    "tamil_nadu": {"Others", "BC(OBCM)", "BCM", "MBC/DC", "SC", "SC(A)", "ST"},
}
PROFILE_FIELDS = {
    "display_name", "date_of_birth", "nationality", "state", "domicile", "category",
    "disability_provision", "ex_serviceman", "destitute_widow", "languages", "registrations",
    "qualifications", "experience", "preferences", "qualifications_complete", "experience_complete",
}
QUALIFICATION_FIELDS = {"level", "name", "degree_type", "specialisation", "institution", "subjects",
                        "percentage", "cgpa", "grading_scale", "completion_date", "status", "certifications",
                        "institution_recognised"}
EXPERIENCE_FIELDS = {"title", "organisation", "industry", "domain", "start_date", "end_date",
                     "status", "type", "skills"}
PREFERENCE_FIELDS = {"government_types", "states", "locations", "departments", "job_categories",
                     "role_types", "employment_types", "minimum_salary", "maximum_salary"}


def clean_object(value, allowed):
    """Reject unsupported keys, including identifiers and document uploads."""
    if not isinstance(value, dict) or set(value) - allowed:
        raise ValueError("Invalid object or unsupported fields")
    return {key: item for key, item in value.items() if item is not None}


def local_today():
    """Return the current date for the initial Indian recruitment sources."""
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def clean_date(value, today):
    """Validate an ISO calendar day and rule out future profile events."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Use dates in YYYY-MM-DD format")
    parsed = date.fromisoformat(value)
    if parsed > today:
        raise ValueError("A completed profile event cannot be in the future")
    return parsed.isoformat()


def clean_value(value):
    """Bound optional text, flags, numbers and simple string lists."""
    if isinstance(value, str):
        if not value.strip() or len(value) > 160:
            raise ValueError("Profile text must be 1–160 characters")
        return " ".join(value.split())
    if isinstance(value, list) and len(value) <= 40 and all(isinstance(item, str) for item in value):
        return [clean_value(item) for item in value]
    if type(value) is bool or type(value) in {int, float} and math.isfinite(value):
        return value
    raise ValueError("Invalid profile value")


def clean_record(value, allowed):
    """Normalize individual child records without inferring missing information."""
    return {key: clean_value(item) for key, item in clean_object(value, allowed).items()}


def number(value):
    """Distinguish a numeric mark or salary from a Boolean flag."""
    return type(value) in {int, float}


def validate_profile(payload, *, today=None):
    """Normalize optional profile information and validate each supplied record."""
    today = today or local_today()
    data = clean_object(payload, PROFILE_FIELDS)
    profile = {}
    for key in sorted(PROFILE_FIELDS - {"category", "qualifications", "experience", "preferences"}):
        if key not in data:
            continue
        value = data[key]
        if key in {"disability_provision", "ex_serviceman", "destitute_widow",
                   "qualifications_complete", "experience_complete"}:
            if type(value) is not bool:
                raise ValueError(f"{key} requires a Boolean")
        elif key in {"languages", "registrations"}:
            if not isinstance(value, list):
                raise ValueError(f"{key} requires a list")
        elif not isinstance(value, str):
            raise ValueError(f"{key} requires text")
        profile[key] = clean_date(value, today) if key == "date_of_birth" else clean_value(value)

    if "category" in data:
        category = clean_record(data["category"], {"label", "jurisdiction", "certified"})
        jurisdiction = category.get("jurisdiction")
        label = category.get("label")
        if not isinstance(jurisdiction, str) or not isinstance(label, str) or label not in CATEGORY_LABELS.get(jurisdiction, set()):
            raise ValueError("Provide a supported category and its issuing jurisdiction")
        if "certified" in category and type(category["certified"]) is not bool:
            raise ValueError("Category certification requires a Boolean")
        profile["category"] = category

    for collection, allowed in (("qualifications", QUALIFICATION_FIELDS), ("experience", EXPERIENCE_FIELDS)):
        input_rows = data.get(collection, [])
        if not isinstance(input_rows, list) or len(input_rows) > 50:
            raise ValueError(f"{collection} must be a list with at most 50 records")
        rows = []
        for item in input_rows:
            row = clean_record(item, allowed)
            if not row:
                raise ValueError(f"{collection} records must contain information")
            if collection == "qualifications":
                validate_qualification(row, today)
            else:
                validate_experience(row, today)
            if row in rows:
                raise ValueError(f"Duplicate {collection} record")
            rows.append(row)
        profile[collection] = rows

    preferences = clean_record(data.get("preferences", {}), PREFERENCE_FIELDS)
    for key, value in preferences.items():
        if key.endswith("_salary"):
            if not number(value) or value < 0:
                raise ValueError("Salary preferences must be nonnegative numbers")
        elif not isinstance(value, list):
            raise ValueError("Preference values must be lists of text")
    if preferences.get("minimum_salary", 0) > preferences.get("maximum_salary", math.inf):
        raise ValueError("Minimum preferred salary exceeds maximum")
    if set(preferences.get("government_types", [])) - {"central", "state"}:
        raise ValueError("Government preferences must be central or state")
    profile["preferences"] = preferences
    return profile


def validate_qualification(row, today):
    """Validate achievement, grading and completion independently."""
    fields = {"subjects", "certifications", "percentage", "cgpa", "grading_scale", "institution_recognised"}
    if any(not isinstance(row[key], str) for key in row.keys() - fields):
        raise ValueError("Qualification descriptors require text")
    if row.get("level") not in LEVELS or row.get("status", "completed") not in {"completed", "in_progress", "pending_results"}:
        raise ValueError("Provide a supported education level and qualification status")
    for key in ("subjects", "certifications"):
        if key in row and not isinstance(row[key], list):
            raise ValueError(f"{key} requires a list")
    if "institution_recognised" in row and type(row["institution_recognised"]) is not bool:
        raise ValueError("Institution recognition requires a Boolean")
    if "percentage" in row and (not number(row["percentage"]) or not 0 <= row["percentage"] <= 100):
        raise ValueError("Percentage must be within 0–100")
    scale, cgpa = row.get("grading_scale"), row.get("cgpa")
    if scale is not None and (not number(scale) or scale <= 0):
        raise ValueError("Grading scale must be positive")
    if cgpa is not None and (not number(cgpa) or scale is None or not 0 <= cgpa <= scale):
        raise ValueError("CGPA must be within its stated scale")
    if "completion_date" in row:
        row["completion_date"] = clean_date(row["completion_date"], today)


def validate_experience(row, today):
    """Validate employment intervals while allowing unknown dates."""
    if any(not isinstance(row[key], str) for key in row.keys() - {"skills"}):
        raise ValueError("Experience descriptors require text")
    if "skills" in row and not isinstance(row["skills"], list):
        raise ValueError("Skills require a list")
    if row.get("status", "ended") not in {"ongoing", "ended"}:
        raise ValueError("Experience status must be ongoing or ended")
    for key in ("start_date", "end_date"):
        if key in row:
            row[key] = clean_date(row[key], today)
    if row.get("start_date", "") > row.get("end_date", "9999-12-31"):
        raise ValueError("Experience end precedes its start")
    if row.get("status") == "ongoing" and "end_date" in row:
        raise ValueError("An ongoing experience cannot have an end date")


TABLES = {"qualifications": "user_qualifications", "experience": "user_experiences"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS user_profiles(
    user_id TEXT PRIMARY KEY, profile_json TEXT NOT NULL CHECK(json_valid(profile_json))
) STRICT;
CREATE TABLE IF NOT EXISTS user_qualifications(
    user_id TEXT NOT NULL REFERENCES user_profiles ON DELETE CASCADE,
    position INTEGER NOT NULL, record_json TEXT NOT NULL CHECK(json_valid(record_json)),
    PRIMARY KEY(user_id, position)
) STRICT;
CREATE TABLE IF NOT EXISTS user_experiences(
    user_id TEXT NOT NULL REFERENCES user_profiles ON DELETE CASCADE,
    position INTEGER NOT NULL, record_json TEXT NOT NULL CHECK(json_valid(record_json)),
    PRIMARY KEY(user_id, position)
) STRICT;
CREATE TABLE IF NOT EXISTS user_preferences(
    user_id TEXT PRIMARY KEY REFERENCES user_profiles ON DELETE CASCADE,
    preferences_json TEXT NOT NULL CHECK(json_valid(preferences_json))
) STRICT;
"""


def connect_profiles(path=DEFAULT_PROFILES):
    """Open a private local profile database. The identifier is not authentication."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
            raise ValueError("Profile database must be a private regular file with mode 0600")
    else:
        os.close(fd)
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        db.executescript(SCHEMA)
    except BaseException:
        db.close()
        raise
    return db


def write_profile(db, user_id, profile, *, create=False):
    """Persist a validated profile and its children using one owned transaction."""
    basic = {key: value for key, value in profile.items() if key not in {*TABLES, "preferences"}}
    if create:
        db.execute("""INSERT INTO user_profiles VALUES (?,?) ON CONFLICT(user_id)
                      DO UPDATE SET profile_json=excluded.profile_json""", (user_id, json.dumps(basic)))
    elif not db.execute("UPDATE user_profiles SET profile_json=? WHERE user_id=?",
                        (json.dumps(basic), user_id)).rowcount:
        raise KeyError("Unknown profile")
    for key, table in TABLES.items():
        db.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
        db.executemany(f"INSERT INTO {table} VALUES (?,?,?)",
                       [(user_id, index, json.dumps(row)) for index, row in enumerate(profile[key])])
    db.execute("""INSERT INTO user_preferences VALUES (?,?) ON CONFLICT(user_id)
                  DO UPDATE SET preferences_json=excluded.preferences_json""",
               (user_id, json.dumps(profile["preferences"])))
    return {"user_id": user_id, **profile}


def save_profile(payload, *, user_id=None, path=DEFAULT_PROFILES):
    """Create or atomically replace a local profile and its child records."""
    profile = validate_profile(payload)
    with closing(connect_profiles(path)) as db, db:
        return write_profile(db, user_id or uuid4().hex, profile, create=user_id is None)


def read_profile(db, user_id):
    """Read one profile and preserve child-record input order."""
    row = db.execute("SELECT profile_json FROM user_profiles WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        raise KeyError("Unknown profile")
    profile = {"user_id": user_id, **json.loads(row[0])}
    for key, table in TABLES.items():
        profile[key] = [json.loads(row[0]) for row in db.execute(
            f"SELECT record_json FROM {table} WHERE user_id=? ORDER BY position", (user_id,))]
    preferences = db.execute("SELECT preferences_json FROM user_preferences WHERE user_id=?", (user_id,)).fetchone()
    profile["preferences"] = json.loads(preferences[0]) if preferences else {}
    return profile


def get_user_profile(user_id, *, path=DEFAULT_PROFILES, read_only=False):
    """Read a consistent profile snapshot and preserve input order."""
    if read_only:
        location = Path(path)
        if location.is_symlink() or not location.is_file() or location.stat().st_mode & 0o077:
            raise ValueError("A private profile database is required")
        connection = sqlite3.connect(location.resolve().as_uri() + "?mode=ro", uri=True)
    else:
        connection = connect_profiles(path)
    with closing(connection) as db:
        db.execute("BEGIN")
        return read_profile(db, user_id)


def delete_profile(user_id, *, path=DEFAULT_PROFILES):
    """Delete the local profile and its dependent records."""
    with closing(connect_profiles(path)) as db, db:
        return bool(db.execute("DELETE FROM user_profiles WHERE user_id=?", (user_id,)).rowcount)
