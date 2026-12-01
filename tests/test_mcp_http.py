"""msh-007: MCPClient streamable-HTTP transport against the loopback test server."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agent.mcp import MCPServerConfig
from agent.mcp.client import MCPClient
from agent.mcp.errors import MCPError

SERVER = Path(__file__).parent / "mcp_test_server.py"


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def http_cfg(port, headers=None, connect_timeout_s=20.0, call_timeout_s=20.0):
    return MCPServerConfig(
        name="http-test", transport="http", command=(), env={}, cwd=None,
        url=f"http://127.0.0.1:{port}/mcp", headers=dict(headers or {}), enabled=True,
        connect_timeout_s=connect_timeout_s, call_timeout_s=call_timeout_s,
        max_calls_per_minute=0, tool_allow=frozenset(), tool_deny=frozenset(),
    )


@pytest.fixture
def http_server():
    port = free_port()
    proc = subprocess.Popen(
        [sys.executable, str(SERVER), "--mode", "http", "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                break
        except OSError:
            time.sleep(0.2)
    else:
        proc.kill()
        raise RuntimeError("http test server never listened")
    yield port
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def test_http_connect_list_and_call(http_server):
    c = MCPClient(http_cfg(http_server), env=dict(os.environ))
    c.connect()
    try:
        names = {t.name for t in c.list_tools()}
        assert {"add", "echo", "last_auth"} <= names
        res = c.call_tool("add", {"a": 4, "b": 5})
        assert res.ok and res.text == "9"
        res = c.call_tool("echo", {"message": "over-http"})
        assert res.ok and res.text == "over-http"
    finally:
        c.disconnect()


def test_http_resolved_authorization_header_arrives(http_server, monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN", "Bearer test-token-123")
    cfg = http_cfg(http_server, headers={"Authorization": "${AUTH_TOKEN}"})
    c = MCPClient(cfg, env=dict(os.environ))
    c.connect()
    try:
        res = c.call_tool("last_auth", {})
        assert res.ok and res.text == "Bearer test-token-123"
    finally:
        c.disconnect()


def test_http_missing_header_env_var_skips_server(http_server, monkeypatch):
    monkeypatch.delenv("NO_SUCH_TOKEN_XYZ", raising=False)
    cfg = http_cfg(http_server, headers={"Authorization": "${NO_SUCH_TOKEN_XYZ}"})
    c = MCPClient(cfg, env={k: v for k, v in os.environ.items()})
    with pytest.raises(MCPError):
        c.connect()
    c.disconnect()


def test_http_disconnect_stops_client(http_server):
    c = MCPClient(http_cfg(http_server), env=dict(os.environ))
    c.connect()
    assert c.connected
    c.disconnect()
    assert not c.connected
    c.disconnect()  # idempotent


def test_http_unreachable_server_fails_softly():
    port = free_port()  # nothing is listening there
    c = MCPClient(http_cfg(port, connect_timeout_s=3.0), env=dict(os.environ))
    with pytest.raises(MCPError):
        c.connect()
    res = c.call_tool("add", {"a": 1, "b": 1})
    assert not res.ok and "not reachable" in res.text
    c.disconnect()
