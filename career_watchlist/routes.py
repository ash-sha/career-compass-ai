"""Serve the private watchlist UI and thin same-origin API through the local application."""

from pathlib import Path
from threading import Lock
from urllib.error import URLError
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from database.recruitment_store import encode
from pipeline.collection_http import utc_now
from . import adapter, fetch, monitoring, notifications, relevance, service, store


class ImportBody(BaseModel):
    """Bound the uploaded text before parsing it inside a single transaction."""

    model_config = ConfigDict(extra="forbid")
    format: Literal["csv", "json"]
    text: str = Field(min_length=1, max_length=100_000)


class InspectionBody(BaseModel):
    """The operator confirms the source is official and inspection is permitted."""

    model_config = ConfigDict(extra="forbid")
    confirmed: bool = False


class SubscriptionBody(BaseModel):
    """Toggle one organization without changing shared data."""

    model_config = ConfigDict(extra="forbid")
    subscribed: bool


def action(function, *args, **kwargs):
    """Translate local validation and missing records into readable HTTP responses."""
    try:
        return function(*args, **kwargs)
    except KeyError as error:
        raise HTTPException(404, error.args[0]) from None
    except (ValueError, OverflowError) as error:
        message = str(error) if isinstance(error, ValueError) else "Use a valid local record ID."
        raise HTTPException(422, message) from None


def router(path, frontend, *, fetcher=fetch.fetch_page, fixture=False):
    """Build an isolated router with an injectable fetch boundary for fixture tests."""
    path, frontend = Path(path), Path(frontend)
    api = APIRouter()
    embedding_lock = Lock()

    @api.get("/watchlist")
    def page():
        return FileResponse(frontend / "watchlist.html")

    @api.get("/watchlist.js")
    def script():
        return FileResponse(frontend / "watchlist.js", media_type="text/javascript")

    @api.get("/watchlist-employers.csv")
    def template():
        return FileResponse(frontend / "watchlist-employers.csv", filename="watchlist-employers.csv")

    @api.get("/api/watchlist")
    def workspace():
        with store.connect(path) as db:
            return {**store.latest_state(db), "fixture": fixture, "role_families": relevance.ROLE_FAMILIES,
                    "default_weights": relevance.WEIGHTS}

    @api.get("/api/watchlist/due")
    def due():
        with store.connect(path) as db:
            return {"sources": [service.due_state(db, path, item, utc_now())
                                for item in db.execute("SELECT * FROM sources")]}

    @api.post("/api/watchlist/employers")
    def register(body: store.Employer):
        with store.connect(path) as db:
            return action(store.register, db, body)

    @api.post("/api/watchlist/import")
    def upload(body: ImportBody):
        with store.connect(path) as db:
            return {"registered": action(store.import_employers, db, body.text, body.format)}

    @api.post("/api/watchlist/sources/{key}/inspect")
    def inspect(key: int, body: InspectionBody):
        return action(service.execute, path, key, "inspection", confirm=body.confirmed, fetcher=fetcher, fixture=fixture)

    @api.put("/api/watchlist/sources/{key}/config")
    def configure(key: int, body: adapter.Selectors):
        return action(service.configure, path, key, body)

    @api.post("/api/watchlist/sources/{key}/run/{mode}")
    def run(key: int, mode: Literal["preview", "collection"]):
        return action(service.execute, path, key, mode, fetcher=fetcher, fixture=fixture)

    @api.post("/api/watchlist/sources/{key}/preview-candidate")
    def preview_candidate(key: int, body: adapter.Selectors):
        """Test a draft without changing which revision is approved."""
        return action(service.execute, path, key, "preview", candidate=body, fetcher=fetcher, fixture=fixture)

    @api.post("/api/watchlist/sources/{key}/state/{transition}")
    def state(key: int, transition: Literal["approve", "enable", "pause", "restore"]):
        return action(service.change_state, path, key, transition)

    @api.put("/api/watchlist/lists/{key}")
    def save_watchlist(key: int, body: store.Watchlist):
        preferences = encode(action(body.normalized))
        with store.connect(path) as db:
            if key:
                action(store.watchlist, db, key)
            name_key = body.name.casefold()
            duplicate = db.execute("SELECT id FROM watchlists WHERE owner=? AND name_key=? AND id<>?",
                                   (store.OWNER, name_key, key)).fetchone()
            if duplicate:
                raise HTTPException(422, "That watchlist name is already in use.")
            if key:
                db.execute("UPDATE watchlists SET name=?, name_key=?, preferences=? WHERE id=? AND owner=?",
                           (body.name, name_key, preferences, key, store.OWNER))
            else:
                key = db.execute("INSERT INTO watchlists(owner,name,name_key,preferences) VALUES(?,?,?,?)",
                                 (store.OWNER, body.name, name_key, preferences)).lastrowid
            return {"id": key}

    @api.put("/api/watchlist/lists/{key}/employers/{organisation}")
    def subscribe(key: int, organisation: int, body: SubscriptionBody):
        with store.connect(path) as db:
            action(store.subscription, db, key, organisation, body.subscribed)
            return {"subscribed": body.subscribed}

    @api.get("/api/watchlist/lists/{key}/results")
    def results(key: int):
        with store.connect(path) as db:
            return {"vacancies": action(store.results, db, key)}

    @api.get("/api/watchlist/lists/{key}/evidence/{topic}")
    def lookup(key: int, topic: Literal["data_science", "ukri_funding", "sponsorship", "ktp", "explain", "global_talent"]):
        """Answer a supported private question directly from collected evidence."""
        with store.connect(path) as db:
            vacancies = action(store.results, db, key)
        findings = []
        for item in vacancies:
            evidence = item["career_evidence"]
            matches = {
                "data_science": item["family"] == "Data Science and Analytics" and item["score"] > 0,
                "ukri_funding": any("uk research and innovation" in f["name"].casefold() for f in evidence["endorsed_funders"]),
                "sponsorship": evidence["sponsorship"] == "offered",
                "ktp": evidence["ktp"],
                "explain": item["category"] in {"Strong match", "Potential match"},
                "global_talent": item["family"] != "Other or unspecified" or bool(evidence["funding_evidence"]),
            }
            if matches[topic]:
                findings.append({"title": item["title"], "url": item["detail_url"], "category": item["category"],
                                 "reasons": item["reasons"], "evidence": evidence})
        return {"topic": topic, "count": len(findings), "matches": findings[:12]}

    @api.post("/api/watchlist/lists/{key}/embeddings")
    def refresh_embeddings(key: int):
        """Run an explicit bounded local refresh without blocking ordinary reads."""
        if not embedding_lock.acquire(blocking=False):
            raise HTTPException(429, "A local career embedding refresh is already running.")
        try:
            with store.connect(path) as db:
                return action(store.refresh_semantics, db, key)
        except (URLError, OSError) as error:
            raise HTTPException(503, "Local EmbeddingGemma is unavailable. Keyword matching still works.") from error
        finally:
            embedding_lock.release()

    @api.get("/api/watchlist/monitoring")
    def monitor_plan():
        """Inspect all due-time and health decisions without contacting any site."""
        with store.connect(path) as db:
            return {"sources": monitoring.plan(db, path, utc_now())}

    @api.put("/api/watchlist/monitoring/{kind}/{key}")
    def monitor_source(kind: Literal["employer", "government", "reference"], key: str, body: monitoring.Schedule):
        return action(monitoring.configure, path, kind, key, body)

    @api.post("/api/watchlist/monitoring/run")
    def monitor_now():
        """Run due sources at most once; a foreground worker may already own the lock."""
        return monitoring.run_tick(path, fetcher=fetcher)

    @api.get("/api/watchlist/lists/{key}/monitoring")
    def daily(key: int):
        with store.connect(path) as db:
            now = utc_now()
            return {"preferences": action(notifications.settings, db, key).model_dump(),
                    **action(notifications.inbox, db, key),
                    **action(notifications.digest, db, key, now, monitoring.plan(db, path, now), persist=False)}

    @api.put("/api/watchlist/lists/{key}/monitor-preferences")
    def monitor_preferences(key: int, body: notifications.Preferences):
        config = action(body.checked)
        with store.connect(path) as db:
            action(store.watchlist, db, key)
            db.execute("""INSERT INTO career_monitor_preferences VALUES(?,?) ON CONFLICT(watchlist_id)
                          DO UPDATE SET payload=excluded.payload""", (key, encode(config.model_dump())))
        return {"saved": True}

    @api.post("/api/watchlist/lists/{key}/monitor-refresh")
    def refresh_daily(key: int):
        with store.connect(path) as db:
            action(store.watchlist, db, key)
            now = utc_now()
            notifications.reconcile(db, now)
            return notifications.digest(db, key, now, monitoring.plan(db, path, now))

    @api.put("/api/watchlist/lists/{key}/notifications/{selection}")
    def read_career_notifications(key: int, selection: str):
        with store.connect(path) as db:
            action(store.watchlist, db, key)
            if selection == "all":
                db.execute("UPDATE career_notifications SET is_read=1 WHERE watchlist_id=?", (key,))
            elif selection.isascii() and selection.isdecimal() and len(selection) <= 18:
                db.execute("UPDATE career_notifications SET is_read=1 WHERE watchlist_id=? AND id=?", (key, int(selection)))
            else:
                raise HTTPException(422, "Use a notification ID or all.")
        return {"saved": True}

    return api
