"""Serve the original frontend and thin typed API on one local origin."""

import os
import secrets
import sqlite3
from datetime import date as CalendarDate
from pathlib import Path
from contextlib import closing
from urllib.parse import urlsplit
from threading import BoundedSemaphore
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from assistant_rag.agent import run_agent
from assistant_rag.chat import ask, session_scope
from career_watchlist.fetch import fetch_page
from career_watchlist.routes import router as watchlist_router
from career_watchlist.store import DEFAULT_STORE
from database.query_recruitment import DEFAULT_DATABASE, query
from database.recruitment_store import utc_timestamp
from personalisation.opportunities import connect_read_only, evaluate_job_eligibility, get_job_details, list_reviewed_jobs
from personalisation.profiles import DEFAULT_PROFILES, delete_profile, get_user_profile, read_profile, save_profile, validate_profile, write_profile
from personalisation.recommendations import frontend_matches, get_personalised_recommendations
from pipeline.collection_http import utc_now
from .services import analytics, archive, browse, card, details, effective_amendments, index_health
from .workspace import TRACK_STATES, alerts, bind_profile, bound_profile, mark_read, refresh_alerts, save_tracking, tracking

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
COOKIE = "compass_local"
Mode = Literal["auto", "universal", "personalised", "job"]


class ChatBody(BaseModel):
    """Requests select public job context only; private binding is server-side."""
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1200)
    mode: Mode = "auto"
    engine: Literal["standard", "agent"] = "standard"
    job_id: str | None = Field(None, max_length=220)


class TrackerBody(BaseModel):
    """Only manual application states are saved."""
    model_config = ConfigDict(extra="forbid")
    job_id: str = Field(min_length=1, max_length=220)
    status: Literal[TRACK_STATES]
    notes: str = Field("", max_length=1000)
    date: CalendarDate | None = None
    only_if_new: bool = False


def create_app(database=DEFAULT_DATABASE, profiles=DEFAULT_PROFILES, *, clock=utc_now, demo_at=None,
               model_enabled=True, thresholds=(7, 3, 1), watchlist_path=DEFAULT_STORE,
               watchlist_fetch=fetch_page, watchlist_fixture=False, secure=None):
    """Configure local paths and a single coherent clock for each request."""
    api = FastAPI(title="Career Compass AI", docs_url=None, redoc_url=None, openapi_url=None)
    hosts = ["127.0.0.1", "localhost"] if secure is None else [urlsplit(secure.settings.origin).hostname]
    api.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    if secure:
        from psycopg import Error as PostgreSQLError
        from secure_app.boundary import RequestBoundary
        api.add_middleware(RequestBoundary, origin=secure.settings.origin)

        @api.exception_handler(PostgreSQLError)
        async def postgres_unavailable(_request, _error):
            return JSONResponse({"detail": "Staging storage is temporarily unavailable."}, status_code=503)
    model_lock = BoundedSemaphore(1)

    @api.middleware("http")
    async def local_boundary(request, call_next):
        """Reject cross-site state changes and set script/content restrictions."""
        if not secure and request.method not in {"GET", "HEAD"}:
            origin = request.headers.get("origin")
            if (request.headers.get("sec-fetch-site") == "cross-site"
                    or origin and origin != request.url.scheme + "://" + request.headers.get("host", "")):
                return JSONResponse({"detail": "Only same-origin local requests are allowed."}, status_code=403)
            if request.method in {"POST", "PUT"} and request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "Use an application/json request."}, status_code=415)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; "
            "style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return response

    @api.exception_handler(RequestValidationError)
    async def invalid_input(_request, _error):
        """Return a clean validation response without echoing private request values."""
        return JSONResponse({"detail": "Check the required fields and use valid values."}, status_code=422)

    @api.exception_handler(sqlite3.Error)
    async def storage_unavailable(_request, _error):
        """Keep SQLite errors and private paths out of the browser response."""
        return JSONResponse({"detail": "Local storage is temporarily unavailable."}, status_code=503)

    def now():
        """Use a visibly labelled operator-set fixture time only when configured."""
        return utc_timestamp(demo_at or clock())

    def owned_store(request):
        """Select only the session-bound tenant in authenticated mode."""
        if secure:
            if not hasattr(request.state, "owner_store"):
                request.state.owner_store = secure.personal(secure.principal(request))
            return request.state.owner_store
        return profiles

    def profile_id(request, required=True):
        """Require the cookie's private profile binding for personal data."""
        if secure:
            access = owned_store(request)
            with access.transaction() as db:
                exists = db.execute("SELECT 1 FROM user_profiles WHERE user_id=?", (access.principal.user_id,)).fetchone()
            value = access.principal.user_id if exists else None
        else:
            value = bound_profile(profiles, request.cookies.get(COOKIE))
        if required and not value:
            raise HTTPException(404, "Save a local profile first.")
        return value

    def owned_profile(request, key):
        """Read only the verified owner; redact its internal ID at the HTTP boundary."""
        if secure:
            with owned_store(request).transaction() as db:
                return read_profile(db, key)
        return get_user_profile(key, path=profiles, read_only=True)

    def public_profile(request, key):
        return {name: value for name, value in owned_profile(request, key).items() if name != "user_id"}

    def job(job_id, instant):
        """Resolve a stable reviewed job or return a safe error."""
        try:
            return get_job_details(job_id, database, include_rules=True, at=instant)
        except KeyError:
            raise HTTPException(404, "Reviewed job was not found.") from None

    @api.get("/")
    def page():
        return FileResponse(FRONTEND / "index.html")

    @api.get("/app.js")
    def script():
        return FileResponse(FRONTEND / "app.js", media_type="text/javascript")

    @api.get("/account.js")
    def account_script():
        return FileResponse(FRONTEND / "account.js", media_type="text/javascript")

    @api.get("/styles.css")
    def stylesheet():
        return FileResponse(FRONTEND / "styles.css", media_type="text/css")

    @api.get("/api/health")
    def health():
        instant = now()
        list_reviewed_jobs(database, at=instant)
        return {"status": "ok", "as_of": instant, "demo": bool(demo_at), "index": index_health()}

    @api.get("/api/analytics")
    def dashboard():
        instant = now()
        result = {**analytics(database, instant, list_reviewed_jobs(database, at=instant)), "demo": bool(demo_at)}
        if secure:
            for key in ("draft_assertions", "pending_attachments", "freshness"):
                result.pop(key, None)
        return result

    @api.get("/api/jobs")
    def jobs(q: str = Query("", max_length=120), source: Literal["", "ssc", "tnpsc"] = "",
             status: Literal["", "open", "upcoming", "closed", "unknown", "cancelled"] = "",
             government: Literal["", "central", "state"] = "", state: str = Query("", max_length=100),
             department: str = Query("", max_length=120), qualification: str = Query("", max_length=100),
             deadline: CalendarDate | None = None):
        return browse(list_reviewed_jobs(database, at=now()), {"q": q, "source": source, "status": status,
            "government": government, "state": state, "department": department, "qualification": qualification,
            "deadline": deadline.isoformat() if deadline else ""})

    @api.get("/api/job")
    def job_details(id: str = Query(min_length=1, max_length=220)):
        instant = now()
        result = details(job(id, instant), database, instant)
        if secure:
            for entry in result["history"]:
                entry.pop("observed_local_path", None)
        return result

    @api.get("/api/notices")
    def notices(source: Literal["", "ssc", "tnpsc"] = "", q: str = Query("", max_length=120)):
        if secure:
            with closing(connect_read_only(database)) as db:
                reviewed = query(db, "notifications", source=source or None)
            return {"documents": [{"title": row["observed_title"], "source_url": row["official_notification_url"],
                                    "document_type": "reviewed notice"} for row in reviewed
                                   if q.casefold() in (row["observed_title"] or "").casefold()]}
        return {"documents": archive(source, q, database)}

    @api.get("/api/profile")
    def get_profile(request: Request):
        key = profile_id(request, required=False)
        return {"profile": public_profile(request, key) if key else None}

    @api.put("/api/profile")
    def put_profile(request: Request, response: Response, payload: dict):
        key = profile_id(request, required=False)
        try:
            if secure:
                access = owned_store(request)
                with access.transaction() as db:
                    saved = write_profile(db, access.principal.user_id, validate_profile(payload), create=True)
            else:
                saved = save_profile(payload, user_id=key, path=profiles)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        if key is None and not secure:
            token = secrets.token_hex(32)
            bind_profile(profiles, token, saved["user_id"])
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=60*60*24*90)
        return {"profile": {k: v for k,v in saved.items() if k != "user_id"}}

    @api.delete("/api/profile")
    def remove_profile(request: Request, response: Response):
        key = profile_id(request)
        # Opening the local workspace through profile_id ensures the FK tables exist.
        if secure:
            with owned_store(request).transaction() as db:
                db.execute("DELETE FROM user_profiles WHERE user_id=?", (key,))
        else:
            delete_profile(key, path=profiles)
            response.delete_cookie(COOKIE)
        return {"deleted": True}

    @api.get("/api/recommendations")
    def recommendations(request: Request):
        profile = public_profile(request, profile_id(request))
        return get_personalised_recommendations(profile, database, at=now())

    @api.get("/api/eligibility")
    def eligibility(request: Request, id: str = Query(min_length=1, max_length=220)):
        return evaluate_job_eligibility(job(id, now()), public_profile(request, profile_id(request)))

    @api.post("/api/chat")
    def chat(request: Request, body: ChatBody):
        if secure:
            owned_store(request)
        if not body.question.strip():
            raise HTTPException(422, "Enter a recruitment question.")
        instant = now()
        if body.job_id:
            job(body.job_id, instant)
        key = profile_id(request, required=body.mode == "personalised") if body.mode in {"auto", "personalised"} else None
        session = session_scope(profile_id=key, profiles_path=profiles,
                                profile_loader=(lambda: owned_profile(request, key)) if secure and key else None)
        if not model_enabled:
            result = ask(body.question, mode=body.mode, job_id=body.job_id, session=session,
                         database=database, at=instant, model=None)
            if body.engine == "agent":
                result.update(execution_mode="deterministic_fallback", completion_status="fallback")
                result["warnings"].append("Local model execution is disabled for this server.")
            return result
        if not model_lock.acquire(blocking=False):
            raise HTTPException(429, "The local model is already working. Try again shortly.")
        try:
            if body.engine == "agent":
                return run_agent(body.question, mode=body.mode, job_id=body.job_id, session=session,
                                 database=database, at=instant, limits={"seconds": 55})
            return ask(body.question, mode=body.mode, job_id=body.job_id, session=session,
                       database=database, at=instant, timeout=35)
        finally:
            model_lock.release()

    @api.get("/api/notifications")
    def get_notifications(request: Request):
        key = profile_id(request, required=False)
        return alerts(owned_store(request), key) if key else {"notifications": [], "unread": 0}

    @api.post("/api/notifications/refresh")
    def notify(request: Request):
        key = profile_id(request)
        instant = now()
        matching = frontend_matches(get_personalised_recommendations(public_profile(request, key), database, at=instant))
        return refresh_alerts(owned_store(request), key, list_reviewed_jobs(database, at=instant), matching, instant, thresholds,
                              amendments=effective_amendments(database, instant))

    @api.put("/api/notifications/{id}")
    def read_notification(request: Request, id: str):
        if len(id) != 32 or not mark_read(owned_store(request), profile_id(request), id):
            raise HTTPException(404, "Notification was not found.")
        return {"read": True}

    @api.get("/api/tracker")
    def tracker(request: Request):
        key = profile_id(request, required=False)
        catalogue = {item["job_id"]: card(item) for item in list_reviewed_jobs(database, at=now())}
        return {"items": [{**item, "job": catalogue.get(item["job_id"])} for item in tracking(owned_store(request), key)] if key else []}

    @api.put("/api/tracker")
    def track(request: Request, body: TrackerBody):
        key = profile_id(request)
        job(body.job_id, now())
        save_tracking(owned_store(request), key, body.job_id, body.model_dump(mode="json"))
        return {"saved": True}

    if secure:
        from secure_app.routes import router as authenticated_router
        api.include_router(authenticated_router(secure, FRONTEND))
    else:
        api.include_router(watchlist_router(watchlist_path, FRONTEND, fetcher=watchlist_fetch, fixture=watchlist_fixture))
    return api


def app_from_environment():
    """Read operator-only demo, storage and reminder configuration."""
    mode = os.getenv("COMPASS_MODE", "local")
    if mode == "authenticated":
        from secure_app.runtime import Runtime, Settings
        runtime = Runtime(Settings.from_env())
        return create_app(database=runtime.catalog, secure=runtime, model_enabled=False)
    if mode != "local":
        raise ValueError("COMPASS_MODE must be local or authenticated.")
    at = os.getenv("COMPASS_DEMO_AT")
    thresholds = tuple(int(value) for value in os.getenv("COMPASS_REMINDER_DAYS", "7,3,1").split(","))
    return create_app(profiles=Path(os.getenv("COMPASS_PROFILES", str(DEFAULT_PROFILES))),
                      demo_at=utc_timestamp(at) if at else None,
                      model_enabled=os.getenv("COMPASS_NO_MODEL") != "1", thresholds=thresholds,
                      watchlist_path=Path(os.getenv("COMPASS_WATCHLIST", str(DEFAULT_STORE))))


app = app_from_environment()
