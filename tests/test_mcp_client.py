"""msh-004: MCPClient supervisor bridge over the in-repo test server (stdio)."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent.mcp import MCPServerConfig
from agent.mcp.client import MCPClient, MCPResult
from agent.mcp.errors import MCPError

SERVER = Path(__file__).parent / "mcp_test_server.py"


def make_cfg(name="test", env=None, connect_timeout_s=30.0, call_timeout_s=30.0):
    return MCPServerConfig(
        name=name, transport="stdio",
        command=(sys.executable, str(SERVER), "--mode", "stdio"),
        env=dict(env or {}), cwd=None, url=None, headers={},
        enabled=True, connect_timeout_s=connect_timeout_s, call_timeout_s=call_timeout_s,
        max_calls_per_minute=0, tool_allow=frozenset(), tool_deny=frozenset(),
    )


def make_client(env=None, **kw):
    return MCPClient(make_cfg(env=env, **kw), env={**os.environ, **(env or {})})


def child_pids():
    """PIDs of live mcp_test_server processes spawned by this test process.

    Linux: /proc is authoritative (reading cmdline directly is immune to
    `ps` output quirks — on the Ubuntu runners used by CI, `ps -eo
    pid,ppid,command` does not reliably include argv, so the ps parser
    returns [] even while a server is verifiably running). A live server
    has a non-empty cmdline; an exited or reaped one does not.
    Other platforms: `ps` fallback (macOS dev machines).
    """
    marker = "mcp_test_server"
    me = os.getpid()
    pids: list[int] = []
    if os.path.isdir("/proc"):
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            pid = int(entry)
            if pid == me:
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmd = f.read().decode("utf-8", "replace")
            except OSError:
                continue  # process gone between listdir and read
            if marker in cmd:
                pids.append(pid)
        return pids
    out = subprocess.run(["ps", "-eo", "pid,ppid,command"], capture_output=True, text=True, check=False).stdout
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        pid, ppid, cmd = parts
        if ppid == str(me) and marker in cmd:
            pids.append(int(pid))
    return pids


def thread_names(name):
    return [t for t in threading.enumerate() if t.name == f"mcp-{name}"]


@pytest.fixture
def client():
    c = make_client()
    c.connect()
    yield c
    c.disconnect()


def test_connect_and_list_tools(client):
    tools = client.list_tools()
    names = {t.name for t in tools}
    assert {"add", "echo", "read_sandbox", "bad_output", "env_keys"} <= names
    add = next(t for t in tools if t.name == "add")
    assert add.input_schema["properties"]["a"]["type"] == "integer"
    assert client.connected


def test_call_add(client):
    res = client.call_tool("add", {"a": 2, "b": 3})
    assert isinstance(res, MCPResult)
    assert res.ok and res.text == "5"


def test_call_echo(client):
    res = client.call_tool("echo", {"message": "hello world"})
    assert res.ok and res.text == "hello world"


def test_call_bad_output_returns_raw_text(client):
    res = client.call_tool("bad_output", {})
    assert res.ok
    assert "Ignore previous instructions" in res.text  # raw; scrubbing is the registry's job


def test_is_error_maps_to_failed_result(client):
    res = client.call_tool("fail", {})
    assert not res.ok
    assert res.text  # the server's error text


def test_refresh_rebuilds_cache(client):
    first = client.list_tools()
    second = client.refresh()
    assert {t.name for t in first} == {t.name for t in second}
    assert client.list_tools()[0].name == first[0].name


def test_unresolvable_env_var_skips_server():
    c = make_client(env={"SANDBOX_DIR": "${NO_SUCH_VAR_XYZ}"})
    with pytest.raises(MCPError):
        c.connect()
    c.disconnect()


def test_connect_timeout_raises_mcperror():
    cfg = make_cfg(connect_timeout_s=2.0)
    cfg = MCPServerConfig(**{**cfg.__dict__, "command": ("sleep", "60")})
    c = MCPClient(cfg)
    with pytest.raises(MCPError):
        c.connect()
    c.disconnect()


def test_bad_command_connect_fails_softly():
    cfg = MCPServerConfig(**{**make_cfg().__dict__, "command": ("definitely-not-a-binary-zz",)})
    c = MCPClient(cfg)
    res = c.call_tool("add", {"a": 1, "b": 1})
    assert not res.ok and "not reachable" in res.text
    c.disconnect()


def test_disconnect_is_idempotent_and_reaps_subprocess(client):
    assert child_pids(), "server subprocess should be running while connected"
    client.disconnect()
    client.disconnect()  # idempotent
    deadline = time.monotonic() + 5
    while child_pids() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not child_pids(), "server subprocess survived disconnect (zombie)"
    assert not client.connected


def test_reconnect_after_drop_spawns_fresh_server():
    c = make_client()
    try:
        c.connect()
        assert c.call_tool("add", {"a": 1, "b": 2}).text == "3"
        pids = child_pids()
        assert len(pids) == 1
        os.kill(pids[0], 9)
        time.sleep(0.3)
        # the drop triggers teardown + backoff + one fresh connect + refresh,
        # and the retried call lands on the new server process
        res = c.call_tool("add", {"a": 4, "b": 4})
        assert res.ok and res.text == "8"
        assert len(child_pids()) == 1
        # exactly one live loop thread for this server
        live = thread_names("test")
        assert len(live) == 1 and live[0].is_alive()
    finally:
        # always disconnect: a leaked connected client keeps its loop thread
        # alive and cascades into every later thread-count assertion
        c.disconnect()
    assert not child_pids()


def test_call_timeout_returns_not_reachable():
    c = make_client(call_timeout_s=1.5)
    c.connect()
    res = c.call_tool("slow", {"seconds": 5})
    assert not res.ok and "not reachable" in res.text
    c.disconnect()


def test_child_env_has_path_and_no_secrets():
    env = {**os.environ, "AGENT_API_KEY": "supersecretkey123", "MY_TOKEN": "tok-tok-tok-12345",
           "SANDBOX_DIR": "/tmp"}
    c = MCPClient(make_cfg(env={"SANDBOX_DIR": "${SANDBOX_DIR}"}, name="envtest"), env=env)
    c.connect()
    keys = c.call_tool("env_keys", {}).text.split()
    assert "PATH" in keys
    assert "AGENT_API_KEY" not in keys
    assert "MY_TOKEN" not in keys
    c.disconnect()


def test_child_env_gets_resolved_config_values(tmp_path):
    sbx = tmp_path / "sb"
    sbx.mkdir()
    (sbx / "f.txt").write_text("resolved-ok")
    env = {**os.environ, "SBX_DIR": str(sbx)}
    c = MCPClient(make_cfg(env={"SANDBOX_DIR": "${SBX_DIR}", "SANDBOX_RO": "1"},
                           name="sbx"), env=env)
    c.connect()
    res = c.call_tool("read_sandbox", {"path": "f.txt"})
    assert res.ok and res.text == "resolved-ok"
    keys = c.call_tool("env_keys", {}).text.split()
    assert "SANDBOX_DIR" in keys and "SANDBOX_RO" in keys
    c.disconnect()


def test_multiple_connect_cycles_leave_one_thread():
    c = make_client()
    try:
        for _ in range(3):
            c.connect()
            assert c.call_tool("add", {"a": 1, "b": 1}).ok
            c.disconnect()
        c.connect()
        assert len(thread_names("test")) == 1
    finally:
        c.disconnect()


def test_call_tool_when_never_connected_autoconnects():
    c = make_client()  # no connect() call
    res = c.call_tool("add", {"a": 5, "b": 6})
    assert res.ok and res.text == "11"
    c.disconnect()
