"""Request guard (ASGI middleware) for the public-facing parts of the app.

Added after the Aikido security scan (see SECURITY.md):

- Request size: bodies above MAX_REQUEST_BYTES are refused (413), checked from
  Content-Length and enforced while streaming for chunked uploads.
- Rate limits: per client IP on the endpoints that cost Gemini calls (new visits,
  photo uploads, camera frames, call starts), so nobody can burn the API account.
- Access control, secure by default:
  * direct requests from this machine (loopback, no proxy headers) are allowed, so
    local demos and tests work unchanged;
  * anything that reaches the app from outside (a tunnel such as cloudflared, a
    reverse proxy, another machine) is refused unless COPILOT_PASSWORD is set;
  * with COPILOT_PASSWORD set, every page, API call and the call websocket need it:
    HTTP Basic auth (any user name, that password) once, after which an HttpOnly
    session cookie carries it, so websockets work on every browser too.
  COPILOT_ALLOW_REMOTE=1 explicitly opens remote access without a password.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import time
from collections import defaultdict, deque

MAX_REQUEST_BYTES = int(os.getenv("MAX_REQUEST_BYTES", str(60 * 1024 * 1024)))
COOKIE = "copilot_auth"
# Headers a tunnel / reverse proxy adds: their presence means the request came from outside.
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "x-real-ip", "true-client-ip", "cf-ray")

# (method, path pattern, max requests, per seconds) per client IP
DEFAULT_LIMITS = [
    ("POST", r"^/api/visits$", 20, 60),
    ("POST", r"^/api/visits/(empty|sample)$", 20, 60),
    ("PATCH", r"^/api/visits/[^/]+$", 60, 60),
    ("DELETE", r"^/api/visits/[^/]+$", 30, 60),
    ("POST", r"^/api/visits/[^/]+/photos$", 30, 60),
    ("POST", r"^/api/visits/[^/]+/photos/[^/]+/slot$", 60, 60),
    ("DELETE", r"^/api/visits/[^/]+/photos/[^/]+$", 60, 60),
    ("POST", r"^/api/visits/[^/]+/signatures/[^/]+$", 30, 60),
    ("POST", r"^/api/visits/[^/]+/items/[^/]+/not-possible$", 60, 60),
    ("POST", r"^/api/visits/[^/]+/extract-live$", 20, 60),
    ("GET", r"^/api/visits/[^/]+/followup$", 30, 60),
    ("POST", r"^/api/visits/[^/]+/push$", 10, 60),
    ("POST", r"^/api/translate$", 30, 60),
    ("POST", r"^/api/frames/[^/]+$", 120, 60),
    ("POST", r"^/api/live/[^/]+/focus$", 60, 60),
    ("WS", r"^/ws/call$", 10, 60),
]


def _is_local(scope, headers: dict) -> bool:
    """A direct request from this machine: loopback client and no proxy/tunnel headers."""
    if any(h in headers for h in PROXY_HEADERS):
        return False
    host = (scope.get("client") or ("", 0))[0]
    if host == "testclient":  # Starlette's in-process TestClient; a network peer always has an IP
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _cookies(headers: dict) -> dict:
    out = {}
    for part in headers.get("cookie", "").split(";"):
        k, _, v = part.strip().partition("=")
        if k:
            out[k] = v
    return out


class Guard:
    def __init__(self, app, password: str | None = None, max_bytes: int | None = None, limits=None,
                 allow_remote: bool | None = None):
        self.app = app
        self.password = os.getenv("COPILOT_PASSWORD", "") if password is None else password
        self.allow_remote = (os.getenv("COPILOT_ALLOW_REMOTE", "") == "1") if allow_remote is None else allow_remote
        self.max_bytes = MAX_REQUEST_BYTES if max_bytes is None else max_bytes
        self.limits = [(m, re.compile(p), n, s) for m, p, n, s in (DEFAULT_LIMITS if limits is None else limits)]
        self.hits: dict[tuple, deque] = defaultdict(deque)
        # session cookie value: derived from the password, so it changes when the password does
        self.token = hmac.new(self.password.encode(), b"copilot-session", hashlib.sha256).hexdigest() if self.password else ""

    # ── checks ──
    def _password_ok(self, headers: dict) -> bool:
        """True if the request carries the password (Basic auth) or the session cookie."""
        if secrets.compare_digest(_cookies(headers).get(COOKIE, "").encode(), self.token.encode()):
            return True
        auth = headers.get("authorization", "")
        if not auth.lower().startswith("basic "):
            return False
        try:
            _, _, pw = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
        except Exception:
            return False
        return secrets.compare_digest(pw.encode(), self.password.encode())

    def _access(self, scope, headers: dict) -> str:
        """'ok', 'login' (password needed) or 'remote_off' (remote access not enabled)."""
        if self.password:
            return "ok" if self._password_ok(headers) else "login"
        if self.allow_remote or _is_local(scope, headers):
            return "ok"
        return "remote_off"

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

        access = self._access(scope, headers)
        if scope["type"] == "http" and path.startswith("/api/gemini-openai/"):
            access = "ok"  # the Gemini voice relay is called by gradbot inside this process and checks its own token
        if scope["type"] == "websocket":
            if access != "ok" or self._limited("WS", path, ip):
                await receive()                                   # websocket.connect
                await send({"type": "websocket.close", "code": 1008})
                return
            return await self.app(scope, receive, send)

        if access == "remote_off":
            return await _reply(send, 403, "This copilot is being reached from outside this computer. "
                                           "Set COPILOT_PASSWORD in .env to allow remote access (see SECURITY.md).")
        if access == "login":
            return await _reply(send, 401, "Login required",
                                {"www-authenticate": 'Basic realm="Site Visit Copilot", charset="UTF-8"'})
        set_cookie = self.password and not secrets.compare_digest(
            _cookies(headers).get(COOKIE, "").encode(), self.token.encode())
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

        if not set_cookie:
            return await self.app(scope, capped_receive, send)

        secure = "; Secure" if (scope.get("scheme") == "https" or
                                headers.get("x-forwarded-proto", "") == "https") else ""

        async def send_with_cookie(msg):  # after a Basic login: remember it for websockets
            if msg["type"] == "http.response.start":
                cookie = f"{COOKIE}={self.token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200{secure}"
                msg = dict(msg, headers=list(msg.get("headers") or []) + [(b"set-cookie", cookie.encode())])
            await send(msg)

        return await self.app(scope, capped_receive, send_with_cookie)


async def _reply(send, status: int, text: str, extra: dict | None = None) -> None:
    body = text.encode()
    hdrs = [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode())]
    hdrs += [(k.encode(), v.encode()) for k, v in (extra or {}).items()]
    await send({"type": "http.response.start", "status": status, "headers": hdrs})
    await send({"type": "http.response.body", "body": body})
