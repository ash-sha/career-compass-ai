"""Persist vacancy changes, date-based reminders and private daily digests."""

import json
from datetime import date, time, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from database.recruitment_store import encode
from pipeline.scheduling import as_utc
from . import reference, relevance, semantic, store


class Preferences(BaseModel):
    """Watchlist preferences are independent of source activation."""

    model_config = ConfigDict(extra="forbid")
    minimum_score: int = Field(32, ge=0, le=100)
    review_titles: bool = True
    reminders: list[int] = Field(default_factory=lambda: [7, 3, 1], max_length=8)
    timezone: str = Field("Asia/Kolkata", max_length=80)
    digest_time: str = Field("19:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    digest_enabled: bool = True

    def checked(self):
        """Reject invalid timezones and unreasonable reminder durations."""
        try:
            ZoneInfo(self.timezone)
        except (KeyError, ValueError) as error:
            raise ValueError("Use a valid IANA timezone, for example Europe/London.") from error
        if any(not 1 <= delay <= 30 for delay in self.reminders):
            raise ValueError("Reminder days must be between 1 and 30.")
        return self


def settings(db, key):
    """Return explicit preferences or defaults for an existing owner watchlist."""
    store.watchlist(db, key)
    row = db.execute("SELECT payload FROM career_monitor_preferences WHERE watchlist_id=?", (key,)).fetchone()
    return Preferences.model_validate_json(row[0]) if row else Preferences()


def initialise(db):
    """Treat existing imported vacancies as history, without sending retrospective alerts."""
    anchor = db.execute("SELECT COALESCE(MAX(id),0) FROM vacancy_observations").fetchone()[0]
    db.execute("""INSERT INTO career_monitor_baselines
                  SELECT id,? FROM watchlists WHERE owner=? ON CONFLICT(watchlist_id) DO NOTHING""",
               (anchor, store.OWNER))


def notify(db, key, kind, discriminator, message, now, vacancy=None, *, source_url=None):
    """Deduplicate a meaningful event while retaining its original read status."""
    vacancy_id = vacancy["id"] if vacancy else None
    event_key = f"{kind}:{vacancy_id or 0}:{discriminator}"
    payload = {"message": message, "title": vacancy["title"] if vacancy else None,
               "source_url": vacancy["detail_url"] if vacancy else source_url,
               "category": vacancy["category"] if vacancy else None}
    db.execute("""INSERT INTO career_notifications(watchlist_id,event_key,kind,vacancy_id,created,payload)
                  VALUES(?,?,?,?,?,?) ON CONFLICT(watchlist_id,event_key) DO UPDATE SET active=1""",
               (key, event_key, kind, vacancy_id, now, encode(payload)))


def compact(item):
    """Compare only the evidence and relevance needed for future change detection."""
    evidence = item["career_evidence"]
    return {"category": item["category"], "score": item["score"], "coverage": item["coverage"],
            "reasons": item["reasons"], "title": item["title"], "deadline": item.get("deadline"),
            "status": item["status"], "description": sha256((item.get("description") or "").encode()).hexdigest(),
            "sponsor": evidence["sponsorship"], "visa_text": [i["excerpt"] for i in evidence["visa_evidence"]],
            "funding": [i["excerpt"] for i in evidence["funding_evidence"]], "ktp": evidence["ktp"],
            "doctoral": evidence["doctoral"], "family": item["family"]}


def close_date(vacancy, now):
    """Compute calendar days in a known source zone, never assuming a time of day."""
    # A source/home country is usable when a vacancy does not advertise a different country.
    country = (vacancy.get("country") or vacancy.get("employer_country") or "").casefold()
    zones = {"gb": "Europe/London", "uk": "Europe/London", "united kingdom": "Europe/London",
             "in": "Asia/Kolkata", "india": "Asia/Kolkata"}
    timezone = zones.get(country)
    if not timezone or not vacancy.get("deadline") or vacancy["status"] in {"closed", "removed"}:
        return None
    try:
        closing = date.fromisoformat(vacancy["deadline"])
    except ValueError:
        return None
    return (closing - as_utc(now).astimezone(ZoneInfo(timezone)).date()).days


def reconcile(db, now):
    """Update changed matches and reminders without rescoring unchanged evidence."""
    initialise(db)
    versions = reference.latest(db)
    reference_id = [versions[k]["id"] for k in sorted(versions)]
    for entry in db.execute("""SELECT w.*,b.initial_observation FROM watchlists w
                       JOIN career_monitor_baselines b ON b.watchlist_id=w.id WHERE w.owner=?""", (store.OWNER,)).fetchall():
        key = entry["id"]
        preferences = json.loads(entry["preferences"])
        policy = settings(db, key)
        query = semantic.current_vector(db, "watchlist", key, semantic.query_text(preferences))
        db.execute("UPDATE career_notifications SET active=0 WHERE watchlist_id=? AND kind='reminder'", (key,))
        for vacancy in store.vacancy_rows(db, key):
            identifier, observation = vacancy["id"], vacancy["observation_id"]
            previous = db.execute("SELECT * FROM career_match_snapshots WHERE watchlist_id=? AND vacancy_id=?",
                                  (key, identifier)).fetchone()
            document = semantic.current_vector(db, "vacancy", identifier, semantic.vacancy_text(vacancy),
                                               digest=query[0]) if query else None
            signature = sha256(encode([relevance.RANKING_VERSION, entry["preferences"], policy.model_dump(), observation, reference_id,
                                       query[0] if document else None]).encode()).hexdigest()
            old = json.loads(previous["payload"]) if previous else None
            if previous and signature == previous["signature"]:
                current = old
            else:
                current = compact(store.assessment(db, vacancy, preferences, versions, query))
                relevant = current["score"] >= policy.minimum_score or (
                    policy.review_titles and current["category"] == "Review recommended")
                new = old is None and observation > entry["initial_observation"] and vacancy["change"] == "new"
                if new:
                    notify(db, key, "new_opportunity", observation, "New watched vacancy", now, {**vacancy, **current})
                if new and relevant or old and relevant and (old["category"] != current["category"] or
                                                                   old["score"] < policy.minimum_score <= current["score"]):
                    kind = {"Strong match": "strong_match", "Review recommended": "review_recommended"}.get(
                        current["category"], "new_match")
                    notify(db, key, kind, signature, current["category"], now, {**vacancy, **current})
                changes(db, key, now, {**vacancy, **current}, old, current, observation, new)
                db.execute("""INSERT INTO career_match_snapshots VALUES(?,?,?,?,?)
                              ON CONFLICT(watchlist_id,vacancy_id) DO UPDATE SET signature=excluded.signature,
                              observation=excluded.observation,payload=excluded.payload""",
                           (key, identifier, signature, observation, encode(current)))
            relevant = current["score"] >= policy.minimum_score or (
                policy.review_titles and current["category"] == "Review recommended")
            days = close_date(vacancy, now)
            eligible = [threshold for threshold in policy.reminders if days is not None and 0 < days <= threshold]
            if relevant and eligible:
                threshold = min(eligible)
                notify(db, key, "reminder", f"{vacancy['deadline']}:{threshold}",
                       f"Closing date in {days} calendar day(s). Time of day unverified.", now, {**vacancy, **current})


def changes(db, key, now, vacancy, old, current, observation, new):
    """Record new research and meaningful evidence changes by vacancy observation."""
    events = []
    if new and current["family"] == "Academic and Research":
        events.append(("research", "New research opportunity"))
    if current["ktp"] and (new or old and not old["ktp"]):
        events.append(("ktp", "Knowledge Transfer Partnership evidence"))
    if new and current["funding"] or old and old["funding"] != current["funding"]:
        events.append(("funding", "Research funding evidence changed"))
    if new and current["visa_text"] or old and old["visa_text"] != current["visa_text"]:
        events.append(("sponsorship", "Vacancy sponsorship statement changed" if current["visa_text"]
                       else "No current sponsorship statement is available"))
    if old and old["description"] != current["description"]:
        events.append(("description", "Vacancy description changed"))
    if old and old["deadline"] != current["deadline"]:
        events.append(("deadline", "Application deadline changed"))
    if old and old["status"] != current["status"]:
        if current["status"] == "closed":
            events.append(("closed", "Vacancy explicitly closed"))
        elif current["status"] == "removed":
            events.append(("removed", "Vacancy no longer observed in complete scans"))
        elif old["status"] in {"closed", "removed"}:
            events.append(("reopened" if current["status"] == "open" else "reappeared",
                           "Vacancy reopened" if current["status"] == "open" else "Vacancy reappeared"))
    for kind, message in events:
        notify(db, key, kind, observation, message, now, vacancy)


def inbox(db, key):
    """Return active notifications and history, with read state and provenance."""
    store.watchlist(db, key)
    rows = [dict(row) for row in db.execute("""SELECT id,kind,created,is_read,active,payload FROM career_notifications
                     WHERE watchlist_id=? ORDER BY active DESC,id DESC LIMIT 150""", (key,))]
    messages = []
    for row in rows:
        payload = json.loads(row.pop("payload"))
        messages.append({**row, **payload})
    unread = db.execute("SELECT COUNT(*) FROM career_notifications WHERE watchlist_id=? AND active=1 AND is_read=0", (key,)).fetchone()[0]
    return {"items": messages, "unread": unread}


def digest(db, key, now, plan, *, persist=True):
    """Build today's dashboard and save one daily snapshot after the chosen local time."""
    policy = settings(db, key)
    local = as_utc(now).astimezone(ZoneInfo(policy.timezone))
    day = local.date().isoformat()
    start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S")
    source_ids = {str(row[0]) for row in db.execute("""SELECT s.id FROM sources s JOIN watchlist_subscriptions w
                ON w.organisation_id=s.organisation_id WHERE w.watchlist_id=?""", (key,))}
    attempts = [dict(row) for row in db.execute("SELECT * FROM monitor_attempts WHERE started>=? ORDER BY id", (start,))
                if row["kind"] != "employer" or row["source_key"] in source_ids]
    planned = [item for item in plan if item["kind"] != "employer" or item["key"] in source_ids]
    changes_today = [dict(row) for row in db.execute("""SELECT event,COUNT(*) AS count FROM vacancy_observations o
              JOIN source_runs r ON r.id=o.run_id JOIN sources s ON s.id=r.source_id JOIN watchlist_subscriptions w
              ON w.organisation_id=s.organisation_id WHERE r.started_at>=? AND w.watchlist_id=? GROUP BY event""", (start, key))]
    items = inbox(db, key)
    dashboard = {"day": day, "timezone": policy.timezone,
                 "scheduled": sum(item["opted_in"] for item in planned),
                 "succeeded": sum(row["status"] == "succeeded" for row in attempts),
                 "partial": sum(row["status"] == "partial" for row in attempts),
                 "failed": sum(row["status"] in {"failed", "interrupted"} for row in attempts),
                 "changes": {row["event"]: row["count"] for row in changes_today},
                 "signals": [item for item in items["items"] if item["created"] >= start and item["active"]][:30],
                 "unread": items["unread"]}
    snapshot_rows = db.execute("SELECT payload FROM career_match_snapshots WHERE watchlist_id=?", (key,)).fetchall()
    current = [item for row in snapshot_rows if (item := json.loads(row[0]))["status"] not in {"closed", "removed"}]
    dashboard["categories"] = {label: sum(item["category"] == label for item in current) for label in
                               ("Strong match", "Potential match", "Review recommended", "Low relevance")}
    dashboard["signal_counts"] = {row["kind"]: row["total"] for row in db.execute(
        """SELECT kind,COUNT(*) AS total FROM career_notifications WHERE watchlist_id=? AND created>=?
           GROUP BY kind""", (key, start))}
    dashboard["upcoming"] = [{"title": job["title"], "deadline": job["deadline"], "source_url": job["detail_url"]}
                             for job in store.vacancy_rows(db, key)
                             if (days := close_date(job, now)) is not None and 0 <= days <= 14]
    dashboard["upcoming"] = sorted(dashboard["upcoming"], key=lambda job: job["deadline"])[:12]
    dashboard["checked_sources"] = len({(row["kind"], row["source_key"]) for row in attempts
                                        if row["status"] in {"succeeded", "partial"}})
    if persist and policy.digest_enabled and local.time() >= time.fromisoformat(policy.digest_time):
        db.execute("INSERT OR IGNORE INTO career_digests VALUES(?,?,?,?)", (key, day, now, encode(dashboard)))
    latest = db.execute("SELECT payload FROM career_digests WHERE watchlist_id=? ORDER BY local_day DESC LIMIT 1", (key,)).fetchone()
    return {"today": dashboard, "digest": json.loads(latest[0]) if latest else None}
