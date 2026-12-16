"""Request security for the IDE server: Host, Origin, token/cookie auth, limits and headers.

The checks are plain functions so they can be tested without a server; `build_middlewares`
wraps them for aiohttp in the order size/headers -> host -> origin -> auth.
"""
from __future__ import annotations

import hmac
import secrets as _secrets
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable

from aiohttp import web

COOKIE = "agent_ide"
TOKEN_REUSE_S = 30.0
FAIL_WINDOW_S = 60.0
FAIL_LIMIT = 10
MAX_FILE_BODY = 5_000_000
MAX_JSON_BODY = 65_536
MAX_WS_BYTES = 1_048_576

Clock = Callable[[], float]


def host_ok(host_header: str | None, port: int) -> bool:
    """True when the Host header names this server on loopback (blocks DNS rebinding)."""
    if not host_header:
        return False
    return host_header.lower() in (f"127.0.0.1:{port}", f"localhost:{port}")


def origin_ok(origin: str | None, host_header: str | None, required: bool) -> bool:
    """True when Origin is acceptable: equal to http://<host>, or absent when not required."""
    if origin is None:
        return not required
    return host_header is not None and bool(host_header) and origin.lower() == f"http://{host_header.lower()}"


def tokens_equal(a: str, b: str) -> bool:
    """Constant-time string comparison."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def csp_header(port: int) -> str:
    """The Content-Security-Policy sent with every response.

    `style-src` keeps 'unsafe-inline' on purpose: Monaco and xterm.js inject <style> elements and set style
    attributes at runtime. Tried and rejected (ui_check, headless Chromium): `style-src 'self'` alone and
    `style-src-elem 'unsafe-inline'` with `style-src-attr 'none'` both produced CSP violations in Monaco.
    Residual risk is CSS injection only; scripts stay `'self'` with no eval. See docs/security.md.
    """
    return ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self'; "
            f"connect-src 'self' ws://127.0.0.1:{port} ws://localhost:{port}; "
            "worker-src 'self' blob:; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'none'; object-src 'none'")


class TokenBucket:
    """Thread-safe token bucket: `rate` tokens per second up to `burst`."""

    def __init__(self, rate: float, burst: float, clock: Clock = time.monotonic) -> None:
        self.rate, self.burst, self.clock = rate, burst, clock
        self._tokens = float(burst)
        self._last = clock()
        self._lock = threading.Lock()

    def allow(self, cost: float = 1.0) -> bool:
        """Take `cost` tokens if available."""
        with self._lock:
            now = self.clock()
            self._tokens = min(self.burst, self._tokens + (now - self._last) * self.rate)
            self._last = now
            if self._tokens >= cost:
                self._tokens -= cost
                return True
            return False


class AuthState:
    """Launch token, session cookie secret, token exchange window and failure throttles.

    Only attempts that present a credential are counted: a wrong launch token, or a wrong session cookie.
    Requests with no credential at all (a stray no-cors request to the loopback port) get a plain 401 and
    never count. Token failures and cookie failures use separate counters, so an old browser tab that keeps
    sending a stale cookie cannot lock out a launch link, and vice versa.
    """
    def __init__(self, token: str, session_secret: str, clock: Clock = time.monotonic) -> None:
        self.token, self.session_secret, self.clock = token, session_secret, clock
        self._first_use: float | None = None
        self._first_peer: str | None = None
        self._failures: dict[str, deque[float]] = {"token": deque(), "cookie": deque()}
        self._lock = threading.Lock()
    def throttled(self, kind: str = "token") -> bool:
        """True when too many failed attempts of this kind (`token` or `cookie`) happened in the window."""
        with self._lock:
            now = self.clock()
            failures = self._failures[kind]
            while failures and now - failures[0] > FAIL_WINDOW_S:
                failures.popleft()
            return len(failures) >= FAIL_LIMIT
    def note_failure(self, kind: str = "token") -> None:
        """Record a failed attempt that carried a credential."""
        with self._lock:
            self._failures[kind].append(self.clock())
    def cookie_ok(self, value: str | None) -> bool:
        """True when the cookie holds the session secret."""
        return value is not None and tokens_equal(value, self.session_secret)
    def exchange(self, candidate: str, peer: str | None) -> bool:
        """Check a launch token. Valid for 30 s after the first use, from the first peer only."""
        match = tokens_equal(candidate, self.token)
        with self._lock:
            if not match:
                return False
            now = self.clock()
            if self._first_use is None:
                self._first_use, self._first_peer = now, peer
                return True
            return now - self._first_use <= TOKEN_REUSE_S and peer == self._first_peer
def new_secret() -> str:
    """A fresh 256-bit URL-safe secret."""
    return _secrets.token_urlsafe(32)


def _json(status: int, error: str, message: str = "") -> web.Response:
    body = {"error": error}
    if message:
        body["message"] = message
    return web.json_response(body, status=status)


def _is_ws(request: web.Request) -> bool:
    return request.headers.get("Upgrade", "").lower() == "websocket"


def build_middlewares(auth: AuthState, port_of: Callable[[], int]) -> list:
    """aiohttp middlewares: headers (outermost), host, origin, auth."""

    @web.middleware
    async def headers_mw(request: web.Request, handler):
        try:
            response = await handler(request)
        except web.HTTPException as exc:
            if exc.status == 413:
                response = _json(413, "too_large", "request body too large")
            elif exc.status in (404, 405):
                response = _json(exc.status, "not_found" if exc.status == 404 else "method_not_allowed")
            else:
                response = _json(exc.status, "error")
        if isinstance(response, web.WebSocketResponse):
            return response
        h = response.headers
        h["Content-Security-Policy"] = csp_header(port_of())
        h["X-Content-Type-Options"] = "nosniff"
        h["Referrer-Policy"] = "no-referrer"
        h["X-Frame-Options"] = "DENY"
        h["Cross-Origin-Resource-Policy"] = "same-origin"
        if request.path.startswith("/api/"):
            h["Cache-Control"] = "no-store"
        return response

    @web.middleware
    async def size_mw(request: web.Request, handler):
        limit = MAX_FILE_BODY if (request.method == "PUT" and request.path == "/api/file") else MAX_JSON_BODY
        length = request.content_length
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and length is not None and length > limit:
            return _json(413, "too_large", "request body too large")
        return await handler(request)

    @web.middleware
    async def host_mw(request: web.Request, handler):
        if not host_ok(request.headers.get("Host"), port_of()):
            return _json(403, "bad_host")
        return await handler(request)

    @web.middleware
    async def origin_mw(request: web.Request, handler):
        if request.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
            return _json(403, "bad_origin")
        required = request.method not in ("GET", "HEAD") or _is_ws(request)
        if not origin_ok(request.headers.get("Origin"), request.headers.get("Host"), required):
            return _json(403, "bad_origin")
        return await handler(request)

    def _limited() -> web.Response:
        resp = _json(429, "rate_limited")
        resp.headers["Retry-After"] = "60"
        return resp
    @web.middleware
    async def auth_mw(request: web.Request, handler):
        cookie = request.cookies.get(COOKIE)
        if auth.cookie_ok(cookie):
            return await handler(request)
        candidate = request.query.get("t")
        if request.method == "GET" and request.path == "/" and candidate is not None:
            if candidate == "":
                return _json(401, "unauthorized")  # empty token is no credential: never counted
            # The exchange runs first so a valid launch token is never locked out by wrong guesses.
            if auth.exchange(candidate, request.remote):
                resp = web.Response(status=302, headers={"Location": "/"})
                resp.set_cookie(COOKIE, auth.session_secret, httponly=True, samesite="Strict", path="/")
                return resp
            if auth.throttled("token"):
                return _limited()
            auth.note_failure("token")
            return _json(401, "unauthorized")
        if cookie is None or cookie == "":
            return _json(401, "unauthorized")  # no credential presented: never counted
        if auth.throttled("cookie"):
            return _limited()
        auth.note_failure("cookie")
        return _json(401, "unauthorized")
    return [headers_mw, size_mw, host_mw, origin_mw, auth_mw]


async def read_json(request: web.Request, limit: int = MAX_JSON_BODY) -> dict:
    """Read a JSON object body, counting bytes so chunked bodies cannot exceed `limit`."""
    size = 0
    chunks: list[bytes] = []
    async for chunk in request.content.iter_chunked(8192):
        size += len(chunk)
        if size > limit:
            raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=size)
        chunks.append(chunk)
    import json
    try:
        data = json.loads(b"".join(chunks).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise web.HTTPBadRequest(text='{"error":"bad_json"}', content_type="application/json")
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text='{"error":"bad_json"}', content_type="application/json")
    return data


Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]
