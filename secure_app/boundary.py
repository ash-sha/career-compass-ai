"""Bound private HTTP bodies and enforce the exact configured browser origin."""

from starlette.responses import JSONResponse


class RequestBoundary:
    """Reject oversized writes, including streamed bodies, before parsing JSON."""

    def __init__(self, app, *, origin, max_bytes=120_000):
        self.app, self.origin, self.max_bytes = app, origin.encode(), max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD"}:
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        origin = headers.get(b"origin")
        # Every browser write includes Origin or Fetch Metadata. CLI callers may also send the exact origin.
        if origin != self.origin or headers.get(b"sec-fetch-site") == b"cross-site":
            return await JSONResponse({"detail": "Use the configured same-origin application."}, 403)(scope, receive, send)
        if scope["method"] in {"POST", "PUT", "PATCH"} and headers.get(b"content-type", b"").split(b";")[0] != b"application/json":
            return await JSONResponse({"detail": "Use application/json."}, 415)(scope, receive, send)
        chunks = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            chunk = event.get("body", b"")
            if len(chunks) + len(chunk) > self.max_bytes:
                return await JSONResponse({"detail": "Request body exceeds the limit."}, 413)(scope, receive, send)
            chunks.extend(chunk)
            if not event.get("more_body", False):
                break
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(chunks), "more_body": False}

        return await self.app(scope, replay, send)
