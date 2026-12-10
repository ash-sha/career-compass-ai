"""Fetch only an operator-approved public HTTPS origin, without executing page code."""

import http.client
import ipaddress
import socket
import ssl
from dataclasses import dataclass, replace
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import BoundedSemaphore, Timer
from time import monotonic
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from pipeline.source_registry import validate_url

USER_AGENT = "CareerCompassWatchlist"
MAX_BYTES = 768 * 1024
MAX_REDIRECTS = 2
RESOLVER = ThreadPoolExecutor(max_workers=2, thread_name_prefix="watchlist-dns")
DNS_SLOTS = BoundedSemaphore(2)


class CollectionFailure(ValueError):
    """A short operator-facing reason and a machine-readable result category."""

    def __init__(self, message, kind="temporary_failure"):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Page:
    url: str
    status: int
    content_type: str
    text: str
    redirects: int = 0
    etag: str | None = None
    last_modified: str | None = None


def https_url(value):
    """Normalize a browser link and disallow credentials, other schemes and custom ports."""
    validate_url(value, "URL")
    parts = urlsplit(value)
    if parts.scheme != "https" or parts.port not in (None, 443):
        raise ValueError("Use a public HTTPS URL on port 443.")
    host = parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith((".local", ".internal", ".localhost", ".test", ".invalid")):
            raise ValueError("Use a public hostname.")
    else:
        if not is_public(address):
            raise ValueError("Private and special-purpose network addresses are blocked.")
        if address.version == 6:
            host = f"[{host}]"
    return urlunsplit(("https", host, parts.path or "/", parts.query, ""))


def is_public(address):
    """Reject non-public and special-purpose destinations, including IPv6 transition ranges."""
    if address.version == 6 and (address.ipv4_mapped or address.sixtofour or address.teredo
                                 or address in ipaddress.ip_network("64:ff9b::/96")
                                 or address in ipaddress.ip_network("64:ff9b:1::/48")):
        return False
    return address.is_global and not (address.is_multicast or address.is_reserved or getattr(address, "is_site_local", False))


def resolve_public(host, deadline):
    """Resolve once and require every answer to be safe before opening a socket."""
    if not DNS_SLOTS.acquire(blocking=False):
        raise CollectionFailure("DNS is busy. Try again shortly.")
    future = RESOLVER.submit(socket.getaddrinfo, host, 443, type=socket.SOCK_STREAM)
    future.add_done_callback(lambda _: DNS_SLOTS.release())
    try:
        addresses = future.result(timeout=remaining(deadline))
    except (TimeoutError, OSError) as error:
        raise CollectionFailure("The source hostname could not be resolved in time.") from error
    if not addresses or any(not is_public(ipaddress.ip_address(item[4][0])) for item in addresses):
        raise CollectionFailure("The source resolves to an unsafe network destination.", "restricted")
    return addresses[0]


def remaining(deadline):
    """Return the time left for the request, subject to a per-operation cap."""
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise CollectionFailure("The source exceeded the request time limit.")
    return min(seconds, 5)


class PinnedConnection(http.client.HTTPSConnection):
    """Use the validated numeric address while verifying TLS for the original hostname."""

    def __init__(self, host, address, deadline):
        super().__init__(host, timeout=remaining(deadline), context=ssl.create_default_context())
        self.address = address
        self.deadline = deadline

    def connect(self):
        family, kind, protocol, _, destination = self.address
        with socket.socket(family, kind, protocol) as raw:
            raw.settimeout(remaining(self.deadline))
            raw.connect(destination)
            raw.settimeout(remaining(self.deadline))
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def interrupt_read(transport):
    """Break a slow-dripping socket when the total response deadline expires."""
    try:
        transport.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def request(url, deadline, headers=None):
    """Read one bounded response using direct HTTPS and no cookies, proxies or retries."""
    parts = urlsplit(url)
    connection = PinnedConnection(parts.hostname, resolve_public(parts.hostname, deadline), deadline)
    watchdog = None
    try:
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        connection.request("GET", target, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity",
                                                    "Connection": "close", "Accept": "text/html,text/plain",
                                                    **(headers or {})})
        # Keep a reference to the socket for responses that close the HTTP connection.
        transport = connection.sock
        transport.settimeout(remaining(deadline))
        watchdog = Timer(deadline - monotonic(), interrupt_read, args=(transport,))
        watchdog.daemon = True
        watchdog.start()
        with connection.getresponse() as response:
            content_type = response.headers.get_content_type()
            location = response.getheader("Location")
            if response.status != 200:
                return Page(url, response.status, content_type, ""), location
            length = response.getheader("Content-Length")
            if (length and (not length.isdecimal() or len(length) > 10 or int(length) > MAX_BYTES)
                    or response.getheader("Content-Encoding", "identity").lower() != "identity"):
                raise CollectionFailure("The response is oversized or uses unsupported encoding.", "unsupported")
            chunks = bytearray()
            while len(chunks) <= MAX_BYTES and not response.isclosed():
                transport.settimeout(remaining(deadline))
                chunk = response.read1(min(16384, MAX_BYTES + 1 - len(chunks)))
                if not chunk:
                    break
                chunks.extend(chunk)
            remaining(deadline)
            if len(chunks) > MAX_BYTES:
                raise CollectionFailure("The response exceeded the size limit.", "unsupported")
            charset = response.headers.get_content_charset() or "utf-8"
            try:
                content = chunks.decode(charset, errors="replace")
            except LookupError:
                content = chunks.decode("utf-8", errors="replace")
            return Page(url, response.status, content_type, content, etag=response.getheader("ETag"),
                        last_modified=response.getheader("Last-Modified")), location
    except (OSError, UnicodeError, http.client.HTTPException) as error:
        raise CollectionFailure("HTTPS connection or response failed.") from error
    finally:
        if watchdog:
            watchdog.cancel()
        connection.close()


def follow(url, origin, deadline, send=request):
    """Follow only bounded, same-origin HTTPS redirects and validate each hop."""
    for redirects in range(MAX_REDIRECTS + 1):
        try:
            url = https_url(url)
        except ValueError as error:
            raise CollectionFailure("An unsafe redirect was blocked.", "restricted") from error
        if urlsplit(url).netloc != origin:
            raise CollectionFailure("A redirect to an unapproved host was blocked.", "restricted")
        page, location = send(url, deadline)
        if page.status not in {301, 302, 303, 307, 308}:
            return replace(page, redirects=redirects)
        if not location:
            raise CollectionFailure("The source returned an invalid redirect.")
        url = urljoin(url, location)
    raise CollectionFailure("The source exceeded the redirect limit.", "restricted")


def check_page(page):
    """Classify an unsuccessful response without equating it to an empty listing."""
    if page.status in {401, 403, 407, 429, 451}:
        raise CollectionFailure(f"The source restricted access (HTTP {page.status}).", "restricted")
    if page.status != 200:
        raise CollectionFailure(f"The source returned HTTP {page.status}.")
    if page.content_type not in {"text/html", "application/xhtml+xml"}:
        raise CollectionFailure(f"The source returned {page.content_type}, outside the HTML adapter's scope.",
                                "unsupported")
    return page


def validation_headers(page):
    """Reuse bounded valid HTTP validators from a previously permitted page."""
    return {header: value for header, value in (
        ("If-None-Match", page.etag), ("If-Modified-Since", page.last_modified),
    ) if value and len(value) <= 256 and all(32 <= ord(character) < 127 for character in value)}


def fetch_page(url, previous=None, *, timeout=12):
    """Recheck robots and revalidate matching cached detail pages when validators exist."""
    url = https_url(url)
    origin = urlsplit(url).netloc
    deadline = monotonic() + min(12, max(2, timeout))
    robots = follow(f"https://{origin}/robots.txt", origin, deadline)
    if robots.status not in {200, 404, 410} or (robots.status == 200 and robots.content_type != "text/plain"):
        raise CollectionFailure("The site's robots policy could not be verified.", "restricted")
    policy = None
    if robots.status == 200:
        policy = RobotFileParser()
        policy.parse(robots.text.splitlines())

    def permitted(target, limit):
        if policy is not None:
            if not policy.can_fetch(USER_AGENT, target):
                raise CollectionFailure("The site's robots policy disallows this path.", "restricted")
            if policy.crawl_delay(USER_AGENT) is not None or policy.request_rate(USER_AGENT) is not None:
                raise CollectionFailure("This site's robots rate directives require a custom collector.", "restricted")
        # Match the exact prior final URL before sharing a validator across requests.
        headers = validation_headers(previous) if previous and previous.url == target else {}
        if not headers:
            return request(target, limit)
        response, location = request(target, limit, headers=headers)
        return (previous if response.status == 304 else response), location

    return check_page(follow(url, origin, deadline, send=permitted))
