import socket

import aiohttp

from agent.ide import security
from tests.ide_helpers import run, running


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_pure_checks():
    assert security.host_ok("127.0.0.1:80", 80) and security.host_ok("LOCALHOST:80", 80)
    assert not security.host_ok("evil.com:80", 80) and not security.host_ok(None, 80)
    assert security.origin_ok("http://127.0.0.1:80", "127.0.0.1:80", True)
    assert not security.origin_ok("http://evil.com", "127.0.0.1:80", True)
    assert not security.origin_ok(None, "127.0.0.1:80", True)
    assert security.origin_ok(None, "127.0.0.1:80", False)
    assert security.tokens_equal("abc", "abc") and not security.tokens_equal("abc", "abd")
    clock = Clock()
    bucket = security.TokenBucket(1, 2, clock)
    assert bucket.allow() and bucket.allow() and not bucket.allow()
    clock.t += 1
    assert bucket.allow()


def test_binds_loopback_only_and_requires_auth(tmp_path):
    async def go():
        async with running(tmp_path, authed=False) as (server, session, base):
            sock_addrs = list(server._runner.addresses)
            assert sock_addrs == [("127.0.0.1", server.port)]
            for path in ("/", "/api/workspace", "/static/index.html"):
                async with session.get(base + path) as r:
                    assert r.status == 401
                    assert await r.json() == {"error": "unauthorized"}
            async with session.get(f"{base}/?t=" + "x" * len(server.config.token)) as r:
                assert r.status == 401
            async with session.get(f"{base}/?t={server.config.token}", allow_redirects=False) as r:
                assert r.status == 302 and r.headers["Location"] == "/"
                cookie = r.headers["Set-Cookie"]
                assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/" in cookie
            async with session.get(base + "/api/workspace") as r:
                assert r.status == 200
                assert (await r.json())["name"] == "ws"
            # the cookie is not accepted as a query parameter
            async with (
                aiohttp.ClientSession() as bare,
                bare.get(f"{base}/api/workspace?agent_ide={server.config.session_secret}") as r,
            ):
                assert r.status == 401
    run(go())


def test_non_loopback_connection_refused(tmp_path):
    import pytest
    try:
        other = socket.gethostbyname(socket.gethostname())
    except OSError:
        other = "127.0.0.1"
    if other.startswith("127."):
        pytest.skip("no non-loopback interface address on this host")

    async def go():
        async with running(tmp_path) as (server, _session, _base):
            with pytest.raises(OSError):
                socket.create_connection((other, server.port), timeout=2).close()
    run(go())


def test_host_and_origin_checks(tmp_path):
    async def go():
        async with running(tmp_path) as (server, session, base):
            async with session.get(base + "/api/workspace", headers={"Host": "evil.example:80"}) as r:
                assert r.status == 403
            async with session.get(base + "/api/workspace", headers={"Origin": "http://evil.example"}) as r:
                assert r.status == 403
            async with session.get(base + "/api/workspace", headers={"Sec-Fetch-Site": "cross-site"}) as r:
                assert r.status == 403
            async with session.post(base + "/api/nothing", json={}) as r:  # no Origin on a POST
                assert r.status == 403
            async with session.post(base + "/api/nothing", json={}, headers={"Origin": base}) as r:
                assert r.status == 404  # passes the origin check, no such route
            async with session.get(base + "/ws", headers={"Origin": "http://evil.example"}) as r:
                assert r.status == 403
            async with session.get(base + "/api/workspace", headers={"Host": f"localhost:{server.port}"}) as r:
                assert r.status == 200
    run(go())


def test_same_length_wrong_token_and_throttle(tmp_path):
    async def go():
        async with running(tmp_path, authed=False) as (server, session, base):
            wrong = "a" * len(server.config.token)
            for _ in range(10):
                async with session.get(f"{base}/?t={wrong}") as r:
                    assert r.status == 401
            async with session.get(f"{base}/?t={wrong}") as r:
                assert r.status == 429 and "Retry-After" in r.headers
            # valid cookies and the valid launch token are never throttled
            async with (
                aiohttp.ClientSession() as bare,
                bare.get(f"{base}/api/workspace", headers={"Cookie": f"agent_ide={server.config.session_secret}"}) as r,
            ):
                assert r.status == 200
    run(go())


def test_launch_token_expires_after_30_seconds_and_binds_first_peer(tmp_path):
    clock = Clock()

    async def exchange(base, token):
        async with (
            aiohttp.ClientSession() as fresh,  # no cookie yet, like a restored tab
            fresh.get(f"{base}/?t={token}", allow_redirects=False) as r,
        ):
            return r.status

    async def go():
        async with running(tmp_path, authed=False, clock=clock) as (server, _session, base):
            token = server.config.token
            assert await exchange(base, token) == 302
            clock.t += 5
            assert await exchange(base, token) == 302
            clock.t += 26
            assert await exchange(base, token) == 401
    run(go())


def test_auth_state_rejects_other_peer():
    clock = Clock()
    state = security.AuthState("tok", "sess", clock)
    assert state.exchange("tok", "1.1.1.1")
    assert not state.exchange("tok", "2.2.2.2")
    assert state.exchange("tok", "1.1.1.1")


def test_security_headers_on_every_response(tmp_path):
    async def go():
        async with running(tmp_path, authed=False) as (server, session, base):
            for headers in ({}, {"Host": "evil.example"}):
                async with session.get(base + "/api/workspace", headers=headers) as r:
                    csp = r.headers["Content-Security-Policy"]
                    assert "script-src 'self'" in csp and "unsafe-eval" not in csp
                    assert "script-src 'self' 'unsafe-inline'" not in csp
                    assert "frame-ancestors 'none'" in csp
                    assert r.headers["X-Content-Type-Options"] == "nosniff"
                    assert r.headers["Referrer-Policy"] == "no-referrer"
                    assert r.headers["X-Frame-Options"] == "DENY"
                    assert r.headers["Cross-Origin-Resource-Policy"] == "same-origin"
                    assert r.headers["Cache-Control"] == "no-store"
            async with session.get(f"{base}/?t={server.config.token}") as r:
                assert r.status == 200 and "Content-Security-Policy" in r.headers
    run(go())


def test_body_size_limits(tmp_path):
    async def go():
        async with running(tmp_path) as (_server, session, base):
            h = {"Origin": base}
            big = b"x" * 70_000
            async with session.post(base + "/api/settings/api_key", data=big, headers=h) as r:
                assert r.status == 413
            async with session.put(base + "/api/file", data=b"x" * 5_100_000, headers=h) as r:
                assert r.status == 413
    run(go())
def test_stray_requests_without_credentials_never_lock_out_a_valid_launch(tmp_path):
    async def go():
        async with running(tmp_path, authed=False) as (server, session, base):
            for path in ("/", "/api/workspace", "/static/index.html", "/ws", "/api/tree"):
                for _ in range(15):
                    async with session.get(base + path) as r:
                        assert r.status == 401  # never 429
            async with session.post(base + "/api/nothing", json={}, headers={"Origin": base}) as r:
                assert r.status == 401
            async with session.get(f"{base}/?t={server.config.token}", allow_redirects=False) as r:
                assert r.status == 302
    run(go())
def test_wrong_tokens_are_throttled_and_the_window_expires(tmp_path):
    clock = Clock()
    async def go():
        async with running(tmp_path, authed=False, clock=clock) as (server, session, base):
            wrong = "b" * len(server.config.token)
            for _ in range(security.FAIL_LIMIT):
                async with session.get(f"{base}/?t={wrong}") as r:
                    assert r.status == 401
            async with session.get(f"{base}/?t={wrong}") as r:
                assert r.status == 429  # presented-credential brute force is still limited
            clock.t += security.FAIL_WINDOW_S - 1
            async with session.get(f"{base}/?t={wrong}") as r:
                assert r.status == 429
            clock.t += 2
            async with session.get(f"{base}/?t={server.config.token}", allow_redirects=False) as r:
                assert r.status == 302
    run(go())
def test_wrong_cookies_are_throttled_but_do_not_block_the_launch_link(tmp_path):
    clock = Clock()
    async def go():
        async with running(tmp_path, authed=False, clock=clock) as (server, session, base):
            stale = {"Cookie": "agent_ide=" + "c" * 43}
            for _ in range(security.FAIL_LIMIT):
                async with session.get(base + "/api/workspace", headers=stale) as r:
                    assert r.status == 401
            async with session.get(base + "/api/workspace", headers=stale) as r:
                assert r.status == 429
            # a stale tab keeps hammering with an old cookie; the launch link still works
            async with session.get(f"{base}/?t={server.config.token}", headers=stale, allow_redirects=False) as r:
                assert r.status == 302
            clock.t += security.FAIL_WINDOW_S + 1
            async with (
                aiohttp.ClientSession() as bare,
                bare.get(base + "/api/workspace", headers=stale) as r,
            ):
                assert r.status == 401
    run(go())
def test_auth_state_counts_per_kind_with_a_fake_clock():
    clock = Clock()
    state = security.AuthState("tok", "sess", clock)
    for _ in range(security.FAIL_LIMIT):
        state.note_failure("cookie")
    assert state.throttled("cookie") and not state.throttled("token")
    clock.t += security.FAIL_WINDOW_S + 0.1
    assert not state.throttled("cookie")

def test_valid_token_works_while_wrong_tokens_are_throttled_and_empty_token_is_uncounted(tmp_path):
    clock = Clock()
    async def go():
        async with running(tmp_path, authed=False, clock=clock) as (server, session, base):
            for _ in range(50):
                async with session.get(f"{base}/?t=") as r:
                    assert r.status == 401
            wrong = "d" * len(server.config.token)
            for _ in range(security.FAIL_LIMIT):
                async with session.get(f"{base}/?t={wrong}") as r:
                    assert r.status == 401  # the empty tokens above did not count
            async with session.get(f"{base}/?t={wrong}") as r:
                assert r.status == 429
            async with session.get(f"{base}/?t={server.config.token}", allow_redirects=False) as r:
                assert r.status == 302
    run(go())
