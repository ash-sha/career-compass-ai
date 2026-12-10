"""Bound public HTTP requests for Stage 5 discovery and document collection.

Inputs are URLs, request options and response readers. Successful reads return
reader results. Live callers use the scoped opener; tests inject a local fake.
"""

import time  # Space requests and bound retry delays.
from datetime import datetime, timezone  # Record observation times as UTC.
from email.utils import parsedate_to_datetime  # Parse HTTP-date Retry-After headers.
from http.client import HTTPException  # Detect truncated or interrupted HTTP bodies.
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

from .source_registry import validate_url

USER_AGENT = "CareerCompassAI/0.1"
TRANSIENT_STATUS = {408, 500, 502, 503, 504}


class CollectionError(ValueError):
    """An expected collection problem with a stable summary code."""

    def __init__(self, code, message):
        """Keep the code available for manifests while preserving a readable exception."""
        super().__init__(message)
        self.code = code


class NoRedirect(HTTPRedirectHandler):
    """Prevent implicit requests outside the scoped URL and request limits."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Leave redirects to the caller as ordinary HTTP errors."""
        return None


def utc_now():
    """Return a UTC timestamp compatible with the collection schema."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def retry_delay(header):
    """Interpret Retry-After seconds or a date. Invalid values defer to the default delay."""
    if not header:
        return None
    try:
        return max(0, int(header))
    except ValueError:
        try:
            deadline = parsedate_to_datetime(header)
            return max(0, (deadline - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None


def read_with_retry(url, reader, *, opener, timeout=10, retries=1, headers=None, sleep=time.sleep):
    """GET and read one response, repeating only bounded transient failures."""
    validate_url(url, "request URL")
    request_headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    request_headers.update(headers or {})
    for attempt in range(retries + 1):
        delay = 1
        try:
            request = Request(url, headers=request_headers, method="GET")
            with opener(request, timeout=timeout) as response:
                return reader(response)
        except HTTPError as error:
            with error:
                if error.code == 304:
                    return reader(error)  # A conditional request may legitimately have no body.
                code = "access_restricted" if error.code in {401, 403, 429} else "http_error"
                if error.code not in TRANSIENT_STATUS or attempt == retries:
                    raise CollectionError(code, f"HTTP {error.code} for {url}") from error
                requested_delay = retry_delay(error.headers.get("Retry-After"))
                if requested_delay is not None and requested_delay > 5:
                    raise CollectionError("retry_later", f"Server requested a later retry for {url}") from error
                delay = max(delay, requested_delay or 0)
        except (URLError, TimeoutError, ConnectionError, HTTPException) as error:
            if attempt == retries:
                raise CollectionError("transport_error", f"Network transfer failed for {url}: {error}") from error
        sleep(delay)


def live_opener(host, *, request_limit):
    """Return an HTTPS opener confined to one publisher and checked robots policy."""
    opener = build_opener(NoRedirect())
    robots_url = f"https://{host}/robots.txt"
    last_request = None
    request_count = 0
    minimum_interval = 1.0  # Project default for public sources.
    halted = False

    def open_url(request, timeout):
        """Check the actual URL before each GET and apply the per-run request budget."""
        nonlocal last_request, request_count, halted
        parts = urlsplit(request.full_url)
        if parts.scheme != "https" or parts.netloc != host:
            raise CollectionError("outside_source", f"URL outside the approved source: {request.full_url}")
        if halted:
            raise CollectionError("access_restricted", "The source returned an access or rate-limit response")
        if request_count >= request_limit:
            raise CollectionError("request_limit", "Live request limit reached")
        if parts.path != "/robots.txt" and not robots.can_fetch(USER_AGENT, request.full_url):
            raise CollectionError("robots_denied", f"robots.txt disallows {request.full_url}")
        if last_request is not None:
            time.sleep(max(0.0, minimum_interval - (time.monotonic() - last_request)))
        last_request = time.monotonic()
        request_count += 1
        try:
            return opener.open(request, timeout=timeout)
        except HTTPError as error:
            delay = retry_delay(error.headers.get("Retry-After"))
            halted = error.code in {401, 403, 429} or (error.code == 503 and delay is not None and delay > 5)
            raise

    robots = RobotFileParser(robots_url)
    request = Request(robots_url, headers={"User-Agent": USER_AGENT})
    try:
        with open_url(request, timeout=10) as response:
            body = response.read(65537)
            if len(body) > 65536 or response.headers.get_content_type() == "text/html":
                raise CollectionError("robots_unavailable", "robots.txt could not be validated")
            robots.parse(body.decode("utf-8-sig").splitlines())
    except HTTPError as error:
        with error:
            if error.code != 404:
                raise CollectionError("robots_unavailable", f"robots.txt returned HTTP {error.code}") from error
            robots.parse([])  # A 404 means the site publishes no robots file at this path.
    except (URLError, OSError, HTTPException, UnicodeError) as error:
        raise CollectionError("robots_unavailable", f"Could not read robots.txt: {error}") from error
    minimum_interval = max(minimum_interval, robots.crawl_delay(USER_AGENT) or 0)
    rate = robots.request_rate(USER_AGENT)
    if rate and rate.requests > 0:
        minimum_interval = max(minimum_interval, rate.seconds / rate.requests)
    return open_url
