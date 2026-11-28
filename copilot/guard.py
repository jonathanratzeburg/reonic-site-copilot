"""Request guard (ASGI middleware) for the public-facing parts of the app.

Added after the Aikido security scan (see SECURITY.md):

- Request size: bodies above MAX_REQUEST_BYTES are refused (413), checked from
  Content-Length and enforced while streaming for chunked uploads.
- Rate limits: per client IP on the endpoints that cost Gemini calls (new visits,
  photo uploads, camera frames, call starts), so nobody can burn the API account.
- Optional password: set COPILOT_PASSWORD and every page, API call and the call
  websocket require HTTP Basic auth (any user name, that password). Off by default
  so local demos work unchanged; turn it on whenever the app is reachable from the
  internet (e.g. through a tunnel for the phone camera).
"""

from __future__ import annotations

import base64
import os
import re
import secrets
import time
from collections import defaultdict, deque

MAX_REQUEST_BYTES = int(os.getenv("MAX_REQUEST_BYTES", str(60 * 1024 * 1024)))

# (method, path pattern, max requests, per seconds) per client IP
DEFAULT_LIMITS = [
    ("POST", r"^/api/visits$", 20, 60),
    ("POST", r"^/api/visits/(empty|sample)$", 20, 60),
    ("POST", r"^/api/visits/[^/]+/photos$", 30, 60),
    ("POST", r"^/api/visits/[^/]+/push$", 10, 60),
    ("POST", r"^/api/frames/[^/]+$", 120, 60),
    ("WS", r"^/ws/call$", 10, 60),
]


class Guard:
    def __init__(self, app, password: str | None = None, max_bytes: int | None = None, limits=None):
        self.app = app
        self.password = os.getenv("COPILOT_PASSWORD", "") if password is None else password
        self.max_bytes = MAX_REQUEST_BYTES if max_bytes is None else max_bytes
        self.limits = [(m, re.compile(p), n, s) for m, p, n, s in (DEFAULT_LIMITS if limits is None else limits)]
        self.hits: dict[tuple, deque] = defaultdict(deque)

    # ── checks ──
    def _authorized(self, headers: dict) -> bool:
        if not self.password:
            return True
        auth = headers.get("authorization", "")
        if not auth.lower().startswith("basic "):
            return False
        try:
            _, _, pw = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
        except Exception:
            return False
        return secrets.compare_digest(pw.encode(), self.password.encode())

    def _limited(self, method: str, path: str, ip: str) -> int | None:
        """Seconds to wait if this request is over its limit, else None (and count it)."""
        now = time.monotonic()
        for i, (m, pat, n, per) in enumerate(self.limits):
            if m == method and pat.match(path):
                q = self.hits[(i, ip)]
                while q and now - q[0] > per:
                    q.popleft()
                if len(q) >= n:
                    return max(1, int(per - (now - q[0])) + 1)
                q.append(now)
        return None

    # ── ASGI ──
    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        ip = (scope.get("client") or ("?", 0))[0]
        path = scope.get("path", "")

        if scope["type"] == "websocket":
            if not self._authorized(headers) or self._limited("WS", path, ip):
                await receive()                                   # websocket.connect
                await send({"type": "websocket.close", "code": 1008})
                return
            return await self.app(scope, receive, send)

        # the Gemini voice relay is called by gradbot inside this process and checks its own token
        if not path.startswith("/api/gemini-openai/") and not self._authorized(headers):
            return await _reply(send, 401, "Login required",
                                {"www-authenticate": 'Basic realm="Site Visit Copilot", charset="UTF-8"'})
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > self.max_bytes:
            return await _reply(send, 413, f"Request larger than {self.max_bytes // (1024 * 1024)} MB")
        wait = self._limited(scope.get("method", "GET"), path, ip)
        if wait:
            return await _reply(send, 429, "Too many requests, slow down", {"retry-after": str(wait)})

        seen = 0

        async def capped_receive():  # chunked bodies without Content-Length
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > self.max_bytes:
                    return {"type": "http.disconnect"}
            return msg

        return await self.app(scope, capped_receive, send)


async def _reply(send, status: int, text: str, extra: dict | None = None) -> None:
    body = text.encode()
    hdrs = [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode())]
    hdrs += [(k.encode(), v.encode()) for k, v in (extra or {}).items()]
    await send({"type": "http.response.start", "status": status, "headers": hdrs})
    await send({"type": "http.response.body", "body": body})
