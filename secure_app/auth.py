"""Delegate passwords to Supabase and keep short-lived app sessions server-side."""

import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import UUID

from fastapi import HTTPException

from pipeline.collection_http import NoRedirect

COOKIE = "compass_session"


@dataclass(frozen=True, repr=False)
class Principal:
    """An app assignment resolved after a verified provider sign-in."""

    user_id: str
    admin: bool
    career_access: bool


class SupabaseAuth:
    """Use the provider's HTTPS user endpoint to verify tokens and confirmed email."""

    def __init__(self, url, publishable_key, *, transport=None):
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.port not in {None, 443}
                or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
                or not (parsed.hostname.endswith(".supabase.co") or parsed.hostname.endswith(".supabase.in"))
                or not publishable_key.startswith("sb_publishable_")):
            raise ValueError("Configure a Supabase HTTPS project origin and a publishable key.")
        self.origin = url.rstrip("/") + "/auth/v1"
        self.key = publishable_key
        self.transport = transport or self.http

    def http(self, endpoint, *, payload=None, access=None):
        """Send bounded requests directly to the configured provider without following redirects."""
        headers = {"apikey": self.key, "Content-Type": "application/json", "Accept": "application/json"}
        if access:
            headers["Authorization"] = "Bearer " + access
        data = json.dumps(payload).encode() if payload is not None else None
        query = Request(self.origin + endpoint, headers=headers, data=data)
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(query, timeout=8) as response:
                body = response.read(64 * 1024 + 1)
                if len(body) > 64 * 1024:
                    raise HTTPException(503, "Authentication provider response exceeded the limit.")
                result = json.loads(body)
                if not isinstance(result, dict):
                    raise HTTPException(503, "Invalid authentication provider response.")
                return result
        except HTTPError as error:
            status = 429 if error.code == 429 else 401 if error.code in {400, 401, 403, 422} else 503
            message = {429:"Too many sign-in requests. Try again later.", 401:"Sign-in failed or email is unverified.",
                       503:"Authentication is temporarily unavailable."}[status]
            raise HTTPException(status, message) from None
        except (OSError, URLError, ValueError):
            raise HTTPException(503, "Authentication is temporarily unavailable.") from None

    def register(self, email, password, callback):
        """Request provider-managed registration; issue no application session."""
        self.transport("/signup?" + urlencode({"redirect_to": callback}), payload={"email": email, "password": password})

    def signin(self, email, password):
        """Obtain a verified provider identity. Provider role claims grant no privileges."""
        result = self.transport("/token?grant_type=password", payload={"email": email, "password": password})
        token, lifetime = result.get("access_token"), result.get("expires_in")
        if (not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._-]{20,8192}", token)
                or type(lifetime) is not int or lifetime < 1):
            raise HTTPException(401, "The provider did not issue a usable session.")
        account = self.transport("/user", access=token)
        if not account.get("email_confirmed_at") or account.get("is_anonymous") is True or account.get("aud") != "authenticated":
            raise HTTPException(401, "Verify your email before signing in.")
        try:
            subject = str(UUID(account["id"]))
        except (TypeError, ValueError, AttributeError, KeyError):
            raise HTTPException(401, "Invalid authenticated identity.") from None
        return subject, min(lifetime, 1800)


def issue():
    """Generate a fresh, unguessable local browser token."""
    return secrets.token_hex(32)


def token_digest(token):
    """Derive a lookup key without storing recoverable browser credentials."""
    return sha256(token.encode()).hexdigest() if token and re.fullmatch(r"[0-9a-f]{64}", token) else None


def expiry(seconds):
    """Align local expiry with a bounded provider session lifetime."""
    return datetime.now(timezone.utc) + timedelta(seconds=seconds)
