"""Bind PostgreSQL transactions to the independently authenticated owner."""

import os
from contextlib import contextmanager, closing
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import HTTPException

from database.pg_access import PostgresCatalog, connect
from .auth import COOKIE, Principal, SupabaseAuth, expiry, issue, token_digest


@dataclass(frozen=True, repr=False)
class Settings:
    """Validate staging configuration and keep credentials out of object representations."""

    database_url: str
    origin: str
    auth_url: str
    auth_key: str

    def validate(self):
        """Keep cleartext loopback for development and require verified TLS for remote databases."""
        from psycopg.conninfo import conninfo_to_dict
        db = conninfo_to_dict(self.database_url)
        url = urlsplit(self.origin)
        host = db.get("host", "")
        if not host or any(key in db for key in ("service", "hostaddr", "options")) or any(
                os.getenv(name) for name in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS")):
            raise ValueError("Configure an explicit PostgreSQL host or Unix socket.")
        if not host.startswith("/") and host not in {"localhost", "127.0.0.1", "::1"} and db.get("sslmode") != "verify-full":
            raise ValueError("Remote PostgreSQL requires sslmode=verify-full.")
        if (url.scheme not in {"http", "https"} or url.username or url.password or not url.hostname
                or url.path or url.query or url.fragment or (url.scheme == "http" and url.hostname not in {"127.0.0.1", "localhost"})):
            raise ValueError("Configure an exact HTTPS application origin or explicit loopback development origin.")
        return self

    @classmethod
    def from_env(cls):
        """Fail closed if authenticated mode was selected without its configuration."""
        names = ("COMPASS_DATABASE_URL", "COMPASS_ORIGIN", "COMPASS_AUTH_URL", "COMPASS_AUTH_PUBLISHABLE_KEY")
        values = [os.getenv(name, "") for name in names]
        if not all(values):
            raise ValueError("Authenticated mode requires database, origin and Supabase settings.")
        return cls(*values).validate()


@dataclass(frozen=True, repr=False)
class OwnerStore:
    """Existing profile and tracker functions can reuse this scoped database port."""

    runtime: object
    principal: Principal

    def transaction(self):
        return self.runtime.transaction("cc_personal", self.principal)


class Runtime:
    """Use a backend-owned role and set the owner separately within each transaction."""

    def __init__(self, settings, provider=None):
        self.settings = settings.validate()
        self.auth = provider or SupabaseAuth(settings.auth_url, settings.auth_key)
        self.catalog = PostgresCatalog(settings.database_url)
        with closing(connect(settings.database_url, "cc_security")) as db:
            row = db.execute("""SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user""").fetchone()
            owns_tables = db.execute("""SELECT EXISTS(SELECT FROM pg_tables WHERE schemaname IN
                ('cc_security','cc_catalog','cc_personal','cc_career') AND pg_has_role(current_user,tableowner,'USAGE'))""").fetchone()[0]
            if row[0] != "compass_app" or row[1] or row[2] or owns_tables:
                raise ValueError("The runtime requires compass_app without ownership, superuser or RLS bypass.")

    @contextmanager
    def transaction(self, namespace, principal=None):
        """Set tenant identity for one SQL transaction; never carry it across requests."""
        with closing(connect(self.settings.database_url, namespace)) as db:
            with db.raw.transaction():
                if principal:
                    db.execute("SELECT set_config('cc.owner_id',?,true),set_config('cc.admin',?,true)",
                               (principal.user_id, "true" if principal.admin else "false"))
                    active = db.execute("SELECT cc_security.lock_active_owner(?,?)",
                                        (principal.admin, principal.career_access)).fetchone()[0]
                    if not active:
                        raise HTTPException(401, "Account access changed. Retry with a current session.")
                yield db

    def principal(self, request, *, required=True):
        """Resolve an opaque cookie and reload role and entitlement on every request."""
        digest = token_digest(request.cookies.get(COOKIE))
        row = None
        if digest:
            with self.transaction("cc_security") as db:
                row = db.execute("SELECT * FROM cc_security.resolve_session(?)", (digest,)).fetchone()
        if row:
            return Principal(*row)
        if required:
            raise HTTPException(401, "Sign in to continue. Your session may have expired.")
        return None

    def set_session(self, response, subject, seconds):
        """Store a hash in PostgreSQL and send only an HttpOnly SameSite cookie."""
        token = issue()
        with self.transaction("cc_security") as db:
            allowed = db.execute("SELECT cc_security.start_session(?,?,?)",
                                 (subject, token_digest(token), expiry(seconds))).fetchone()[0]
            if not allowed:
                raise HTTPException(403, "This Career Compass account is unavailable.")
        response.set_cookie(COOKIE, token, max_age=seconds, httponly=True, samesite="strict",
                            secure=self.settings.origin.startswith("https://"), path="/")

    def logout(self, request, response):
        """Terminate only the current application's session."""
        digest = token_digest(request.cookies.get(COOKIE))
        if digest:
            with self.transaction("cc_security") as db:
                db.execute("SELECT cc_security.end_session(?)", (digest,))
        response.delete_cookie(COOKIE, path="/", secure=self.settings.origin.startswith("https://"),
                               httponly=True, samesite="strict")

    def erase(self, principal):
        """Delete owned application rows and revoke all application sessions for the account."""
        with self.transaction("cc_security", principal) as db:
            db.execute("SELECT cc_security.erase_account()")

    def personal(self, principal):
        return OwnerStore(self, principal)
