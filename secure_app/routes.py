"""Same-origin accounts, owner-scoped watchlists and explicit staging administration."""

import json
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from career_watchlist import adapter, fetch, notifications, store
from database.recruitment_store import encode, stable_key, utc_timestamp
from pipeline.collection_http import utc_now


class Credentials(BaseModel):
    """Only provider sign-in data may cross the configured authentication boundary."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=8, max_length=256)


class Subscription(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subscribed: bool


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    note: str = Field(min_length=1, max_length=500)
    effective_at: str | None = Field(None, max_length=40)


def router(runtime, frontend):
    """Register only explicitly supported authenticated routes in staging mode."""
    api = APIRouter()

    def entitled(request):
        principal = runtime.principal(request)
        if not principal.career_access:
            raise HTTPException(403, "Career Watchlist access is required.")
        return principal

    def administrator(request):
        principal = runtime.principal(request)
        if not principal.admin:
            raise HTTPException(403, "Administrator access is required.")
        return principal

    def own_list(db, key, principal):
        try:
            return store.watchlist(db, key, principal.user_id)
        except KeyError:
            raise HTTPException(404, "Watchlist was not found.") from None

    @api.get("/api/account")
    def account(request: Request):
        actor = runtime.principal(request, required=False)
        return {"authenticated": bool(actor), "admin": bool(actor and actor.admin),
                "career_access": bool(actor and actor.career_access)}

    @api.post("/api/account/register")
    def register(body: Credentials):
        runtime.auth.register(body.email, body.password, runtime.settings.origin + "/")
        return {"message": "Check your email for verification, then sign in."}

    @api.post("/api/account/sign-in")
    def sign_in(body: Credentials, response: Response):
        subject, seconds = runtime.auth.signin(body.email, body.password)
        runtime.set_session(response, subject, seconds)
        return {"signed_in": True}

    @api.post("/api/account/sign-out")
    def sign_out(request: Request, response: Response):
        runtime.logout(request, response)
        return {"signed_out": True}

    @api.delete("/api/account")
    def delete_account(request: Request, response: Response):
        runtime.erase(runtime.principal(request))
        runtime.logout(request, response)
        return {"application_account_deleted": True}

    @api.get("/watchlist")
    def watchlist_page(request: Request):
        entitled(request)
        return FileResponse(frontend / "watchlist.html")

    @api.get("/watchlist.js")
    def watchlist_script():
        return FileResponse(frontend / "watchlist.js", media_type="text/javascript")

    @api.get("/api/watchlist")
    def watchlist_workspace(request: Request):
        actor = entitled(request)
        with runtime.transaction("cc_career", actor) as db:
            employers = [dict(row) for row in db.execute("""SELECT id,name,kind,country,homepage FROM organisations
                         WHERE EXISTS(SELECT 1 FROM sources s WHERE s.organisation_id=organisations.id
                         AND s.state IN ('approved','enabled','paused','needs_review')) ORDER BY name""")]
            rows = db.execute("SELECT id,name,preferences FROM watchlists WHERE owner=? ORDER BY id", (actor.user_id,)).fetchall()
            lists = [{"id": row[0], "name": row[1], "preferences": json.loads(row[2]),
                      "members": [member[0] for member in db.execute(
                          "SELECT organisation_id FROM watchlist_subscriptions WHERE watchlist_id=?", (row[0],))]} for row in rows]
            from career_watchlist.relevance import ROLE_FAMILIES, WEIGHTS
            return {"organisations": employers, "sources": [], "watchlists": lists, "authenticated_mode": True,
                    "admin": actor.admin, "fixture": False, "role_families": ROLE_FAMILIES, "default_weights": WEIGHTS}

    @api.put("/api/watchlist/lists/{key}")
    def save_watchlist(key: int, body: store.Watchlist, request: Request):
        actor = entitled(request)
        try:
            preferences = encode(body.normalized())
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        with runtime.transaction("cc_career", actor) as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('watchlist:' || ?,0))", (actor.user_id,))
            if key:
                own_list(db, key, actor)
            if db.execute("SELECT 1 FROM watchlists WHERE owner=? AND name_key=? AND id<>?",
                          (actor.user_id, body.name.casefold(), key)).fetchone():
                raise HTTPException(422, "That watchlist name is already in use.")
            if key:
                db.execute("UPDATE watchlists SET name=?,name_key=?,preferences=? WHERE id=? AND owner=?",
                           (body.name,body.name.casefold(),preferences,key,actor.user_id))
            else:
                key = db.execute("INSERT INTO watchlists(owner,name,name_key,preferences) VALUES(?,?,?,?) RETURNING id",
                                 (actor.user_id,body.name,body.name.casefold(),preferences)).fetchone()[0]
            return {"id": key}

    @api.delete("/api/watchlist/lists/{key}")
    def remove_watchlist(key: int, request: Request):
        actor = entitled(request)
        with runtime.transaction("cc_career", actor) as db:
            own_list(db, key, actor)
            db.execute("DELETE FROM watchlists WHERE id=? AND owner=?", (key, actor.user_id))
        return {"deleted": True}

    @api.put("/api/watchlist/lists/{key}/employers/{organisation}")
    def subscribe(key: int, organisation: int, body: Subscription, request: Request):
        actor = entitled(request)
        with runtime.transaction("cc_career", actor) as db:
            own_list(db, key, actor)
            if body.subscribed:
                if not db.execute("""SELECT 1 FROM sources WHERE organisation_id=?
                                   AND state IN ('approved','enabled','paused','needs_review')""", (organisation,)).fetchone():
                    raise HTTPException(404, "Approved employer was not found.")
                db.execute("INSERT INTO watchlist_subscriptions VALUES (?,?) ON CONFLICT DO NOTHING", (key, organisation))
            else:
                db.execute("DELETE FROM watchlist_subscriptions WHERE watchlist_id=? AND organisation_id=?", (key,organisation))
            return {"subscribed": body.subscribed}

    @api.get("/api/watchlist/lists/{key}/results")
    def vacancies(key: int, request: Request):
        actor = entitled(request)
        with runtime.transaction("cc_career", actor) as db:
            own_list(db, key, actor)
            return {"vacancies": store.results(db, key, owner=actor.user_id)}

    @api.get("/api/watchlist/lists/{key}/notifications")
    def inbox(key: int, request: Request):
        actor = entitled(request)
        with runtime.transaction("cc_career", actor) as db:
            own_list(db, key, actor)
            rows = db.execute("""SELECT id,kind,payload,created,is_read,active FROM career_notifications
                                WHERE watchlist_id=? ORDER BY active DESC,id DESC LIMIT 100""", (key,)).fetchall()
            return {"items": [{"id": r[0], "kind": r[1], **json.loads(r[2]), "created": r[3],
                               "is_read": bool(r[4]), "active": bool(r[5])} for r in rows]}

    @api.put("/api/watchlist/lists/{key}/notifications/{selection}")
    def read_notice(key: int, selection: str, request: Request):
        actor = entitled(request)
        with runtime.transaction("cc_career", actor) as db:
            own_list(db, key, actor)
            if selection == "all":
                db.execute("UPDATE career_notifications SET is_read=1 WHERE watchlist_id=?", (key,))
            elif re.fullmatch(r"[0-9]{1,18}", selection):
                if not db.execute("UPDATE career_notifications SET is_read=1 WHERE watchlist_id=? AND id=?",
                                  (key, int(selection))).rowcount:
                    raise HTTPException(404, "Notification was not found.")
            else:
                raise HTTPException(422, "Use a notification ID or all.")
        return {"saved": True}

    @api.get("/api/admin/sources")
    def sources(request: Request):
        actor = administrator(request)
        with runtime.transaction("cc_career", actor) as db:
            return {"sources": [dict(row) for row in db.execute("""SELECT s.id,o.name,s.url,s.state,s.revision,s.interval_hours,
                (SELECT MAX(finished_at) FROM source_runs r WHERE r.source_id=s.id AND r.status='succeeded') AS last_success
                FROM sources s JOIN organisations o ON o.id=s.organisation_id ORDER BY s.id""")]}

    @api.post("/api/admin/sources")
    def propose_source(body: store.Employer, request: Request):
        actor = administrator(request)
        if body.watchlist_id is not None:
            raise HTTPException(422, "Source proposals cannot change memberships.")
        try:
            homepage, url = fetch.https_url(body.homepage), fetch.https_url(body.career_url)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        with runtime.transaction("cc_career", actor) as db:
            name_key = " ".join(body.name.casefold().split())
            db.execute("""INSERT INTO organisations(name,name_key,kind,country,homepage,notes)
                          VALUES (?,?,?,?,?,?) ON CONFLICT (name_key,country) DO NOTHING""",
                       (body.name,name_key,body.kind,body.country.upper(),homepage,body.notes))
            org = db.execute("SELECT id,homepage,kind FROM organisations WHERE name_key=? AND country=?",
                             (name_key,body.country.upper())).fetchone()
            if org[1] != homepage or org[2] != body.kind:
                raise HTTPException(422, "The employer identity conflicts with its stored record.")
            source = db.execute("""INSERT INTO sources(organisation_id,url,interval_hours,rights_confirmed)
                                VALUES(?,?,?,0) ON CONFLICT(url) DO NOTHING RETURNING id""",
                                (org[0],url,body.interval_hours)).fetchone()
            if not source:
                raise HTTPException(422, "That career URL is already registered.")
            return {"id": source[0], "state": "registered"}

    @api.put("/api/admin/sources/{key}/configuration")
    def stage_configuration(key: int, body: adapter.Selectors, request: Request):
        actor = administrator(request)
        with runtime.transaction("cc_career", actor) as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('source:' || (?::text),0))", (key,))
            source = db.execute("SELECT url FROM sources WHERE id=?", (key,)).fetchone()
            if not source:
                raise HTTPException(404, "Source was not found.")
            from career_watchlist.service import validate_configuration
            try:
                config = validate_configuration(body, source[0])
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
            revision = db.execute("SELECT COALESCE(MAX(revision),0)+1 FROM source_configs WHERE source_id=?", (key,)).fetchone()[0]
            db.execute("""INSERT INTO source_configs(source_id,revision,selectors,adapter_key,created_at)
                          VALUES (?,?,?,?,?)""", (key,revision,encode(config.model_dump()),config.adapter_type,utc_now()))
            return {"revision": revision, "state": "pending_test"}

    @api.post("/api/admin/sources/{key}/state/{action}")
    def set_state(key: int, action: Literal["pause", "resume"], request: Request):
        actor = administrator(request)
        with runtime.transaction("cc_career", actor) as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('source:' || (?::text),0))", (key,))
            row = db.execute("""SELECT s.state,s.rights_confirmed,c.approved_at FROM sources s LEFT JOIN source_configs c
                             ON c.source_id=s.id AND c.revision=s.revision WHERE s.id=?""", (key,)).fetchone()
            if not row:
                raise HTTPException(404, "Source was not found.")
            if action == "pause" and row[0] in {"enabled", "approved"}:
                state = "paused"
            elif action == "resume" and row[0] == "paused" and row[1] and row[2]:
                state = "enabled"
            else:
                raise HTTPException(422, "This action is unavailable for the current approval state.")
            db.execute("UPDATE sources SET state=? WHERE id=?", (state,key))
            return {"state": state}

    @api.post("/api/admin/sources/{key}/approve/{revision}")
    def approve_source(key: int, revision: int, request: Request):
        actor = administrator(request)
        with runtime.transaction("cc_career", actor) as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('source:' || (?::text),0))", (key,))
            row = db.execute("""SELECT c.tested_at,s.rights_confirmed,c.approved_at
                FROM source_configs c JOIN sources s ON s.id=c.source_id
                WHERE c.source_id=? AND c.revision=?""", (key,revision)).fetchone()
            if not row or not row[0] or not row[1]:
                raise HTTPException(422, "A rights-confirmed source and a tested revision are required.")
            db.execute("UPDATE source_configs SET approved_at=COALESCE(approved_at,?) WHERE source_id=? AND revision=?",
                       (utc_now(),key,revision))
            db.execute("UPDATE sources SET revision=?,state='approved' WHERE id=?", (revision,key))
            return {"state": "approved", "revision": revision}

    @api.get("/api/admin/review")
    def review_queue(request: Request):
        actor = administrator(request)
        with runtime.transaction("cc_catalog", actor) as db:
            return {"facts": [dict(row) for row in db.execute("""SELECT fact_id,field_code,raw_value,review_status
                FROM recruitment_facts WHERE review_status IN ('unverified','ambiguous','missing','verified')
                ORDER BY fact_id DESC LIMIT 60""")]}

    @api.post("/api/admin/review/{fact_id}/select")
    def select_fact(fact_id: int, body: Review, request: Request):
        actor = administrator(request)
        try:
            effective = utc_timestamp(body.effective_at)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        with runtime.transaction("cc_catalog", actor) as db:
            fact = db.execute("SELECT review_status FROM recruitment_facts WHERE fact_id=?", (fact_id,)).fetchone()
            if not fact or fact[0] != "verified":
                raise HTTPException(422, "Only an independently verified fact can be selected here.")
            now = utc_timestamp(utc_now())
            key = stable_key("staging-review", str(fact_id), effective or "", body.note)
            saved = db.execute("""INSERT INTO fact_selections(fact_id,selection_key,selected_at_utc,effective_at_utc,decision_note)
                VALUES (?,?,?,?,?) ON CONFLICT(selection_key) DO NOTHING RETURNING selection_id""",
                (fact_id,key,now,effective,body.note)).fetchone()
            if saved:
                db.execute("INSERT INTO review_audit(selection_id,reviewer_id) VALUES (?,?)", (saved[0],actor.user_id))
            return {"selected": bool(saved)}

    return api
