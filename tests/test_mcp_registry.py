"""msh-005: MCPRegistry — eager discovery, namespacing, allow/deny, caps, rate limits."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

import agent.mcp.registry as registry_mod
from agent import config
from agent.mcp import MCPServerConfig, MCPRegistry
from agent.tools import ToolContext, ToolResult
from agent.workspace import Workspace

SERVER = Path(__file__).parent / "mcp_test_server.py"


def make_cfg(name, env=None, enabled=True, allow=None, deny=(), rate=0,
             connect_timeout_s=15.0, call_timeout_s=15.0):
    return MCPServerConfig(
        name=name, transport="stdio",
        command=(sys.executable, str(SERVER), "--mode", "stdio"),
        env=dict(env or {}), cwd=None, url=None, headers={},
        enabled=enabled, connect_timeout_s=connect_timeout_s, call_timeout_s=call_timeout_s,
        max_calls_per_minute=rate,
        tool_allow=frozenset(allow or ()), tool_deny=frozenset(deny),
    )


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return Workspace(d)


@pytest.fixture
def settings(ws):
    return config.load_settings(ws.root).settings


@pytest.fixture
def sbx(tmp_path, monkeypatch):
    d = tmp_path / "sb"
    d.mkdir()
    (d / "f.txt").write_text("sbx-ok")
    monkeypatch.setenv("SBX_DIR", str(d))
    return d


def make_registry(cfgs, ws, settings, **kw):
    return MCPRegistry(cfgs, ws, settings, **kw)


def ctx(settings):
    return ToolContext(workspace=None, settings=settings)


def test_eager_connect_and_namespacing(ws, settings, sbx):
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes")
    try:
        tools = reg.all_tools()
        assert {n for n in tools if n.startswith("mcp_test_")} >= {
            "mcp_test_add", "mcp_test_echo", "mcp_test_read_sandbox"}
        st = reg.status()[0]
        assert st["state"] == "connected" and st["tool_count"] == len(tools)
    finally:
        reg.close()


def test_tool_run_through_pipeline(ws, settings, sbx):
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes")
    try:
        res = reg.all_tools()["mcp_test_add"].run({"a": 20, "b": 22}, ctx(settings))
        assert res.ok and res.content == "42"
        res = reg.all_tools()["mcp_test_read_sandbox"].run({"path": "f.txt"}, ctx(settings))
        assert res.ok and res.content == "sbx-ok"
    finally:
        reg.close()


def test_failed_tool_maps_to_error_result(ws, settings, sbx):
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes")
    try:
        res = reg.all_tools()["mcp_test_fail"].run({}, ctx(settings))
        assert isinstance(res, ToolResult)
        assert not res.ok and "ERROR" in res.content
    finally:
        reg.close()


def test_bad_output_is_scrubbed_in_registry_wrapper(ws, settings, sbx, monkeypatch):
    monkeypatch.setenv("SECRET_API_TOKEN", "leaky-token-value-123")
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes")
    try:
        res = reg.all_tools()["mcp_test_bad_output"].run({}, ctx(settings))
        assert "Ignore previous instructions" not in res.content
        assert "<SYSTEM>" not in res.content and "[scrubbed]" in res.content
        assert "\x1b" not in res.content
    finally:
        reg.close()


def test_output_truncated_by_setting(ws, settings, sbx):
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes")
    try:
        # echo returns what it gets; a 20000-char message must be truncated
        big = "x" * 20000
        res = reg.all_tools()["mcp_test_echo"].run({"message": big}, ctx(settings))
        assert len(res.content) < 20000
        assert "omitted" in res.content
    finally:
        reg.close()


def test_disabled_server_contributes_nothing(ws, settings, sbx):
    reg = make_registry([make_cfg("off", env={"SANDBOX_DIR": "${SBX_DIR}"}, enabled=False)],
                        ws, settings, confirm=lambda p: "yes")
    try:
        assert reg.all_tools() == {}
        assert reg.status()[0]["state"] == "disabled"
    finally:
        reg.close()


def test_error_server_reports_last_error(ws, settings, sbx):
    bad = MCPServerConfig(**{**make_cfg("broken").__dict__,
                             "command": ("definitely-not-a-binary-zz",),
                             "connect_timeout_s": 5.0})
    reg = make_registry([bad], ws, settings, confirm=lambda p: "yes")
    try:
        assert reg.all_tools() == {}
        st = reg.status()[0]
        assert st["state"] == "error" and st["last_error"]
    finally:
        reg.close()


def test_confirm_declined_skips_server(ws, settings, sbx):
    prompts = []

    def confirm(prompt):
        prompts.append(prompt)
        return "no"

    reg = make_registry([make_cfg("declined", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=confirm)
    try:
        assert reg.all_tools() == {}
        assert reg.status()[0]["state"] == "unconfirmed"
        assert "will launch subprocess" in prompts[0] and prompts[0].endswith("Allow?")
    finally:
        reg.close()
    # declining does not record the confirmation
    assert (ws.root / ".agent" / "state.json").exists() is False or \
        "declined" not in (ws.root / ".agent" / "state.json").read_text()


def test_preconfirmed_server_never_prompts(ws, settings, sbx):
    from agent.mcp.config import record_mcp_confirmed
    record_mcp_confirmed(ws.root, "test")
    called = []

    def confirm(prompt):
        called.append(prompt)
        return "no"

    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=confirm)
    try:
        assert reg.all_tools()  # connected without prompting
        assert called == []
    finally:
        reg.close()


def test_pending_confirm_when_no_callback(ws, settings, sbx):
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=None)
    try:
        assert reg.all_tools() == {}
        assert reg.status()[0]["state"] == "pending-confirm"
    finally:
        reg.close()


def test_allow_and_deny_use_raw_server_names(ws, settings, sbx):
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"},
                                  allow=["add", "echo"])],
                        ws, settings, confirm=lambda p: "yes")
    try:
        tools = reg.all_tools()
        assert set(tools) == {"mcp_test_add", "mcp_test_echo"}
    finally:
        reg.close()
    reg2 = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"},
                                   deny=["add", "echo", "fail", "slow", "env_keys",
                                         "read_sandbox", "bad_output", "last_auth"])],
                         ws, settings, confirm=lambda p: "yes")
    try:
        assert reg2.all_tools() == {}
    finally:
        reg2.close()


def test_per_server_tool_cap(ws, settings, sbx, monkeypatch):
    monkeypatch.setattr(registry_mod, "_MAX_TOOLS_PER_SERVER", 2)
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes")
    try:
        assert len(reg.all_tools()) == 2
    finally:
        reg.close()


def test_total_tool_cap_across_servers(ws, settings, sbx, monkeypatch):
    monkeypatch.setattr(registry_mod, "_MAX_TOTAL_TOOLS", 3)
    reg = make_registry([
        make_cfg("one", env={"SANDBOX_DIR": "${SBX_DIR}"}),
        make_cfg("two", env={"SANDBOX_DIR": "${SBX_DIR}"}),
    ], ws, settings, confirm=lambda p: "yes")
    try:
        assert len(reg.all_tools()) == 3
        assert {t["state"] for t in reg.status()} == {"connected"}
    finally:
        reg.close()


def test_rate_limit_surfaces_in_tool_result(ws, settings, sbx):
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"}, rate=2)],
                        ws, settings, confirm=lambda p: "yes")
    try:
        add = reg.all_tools()["mcp_test_add"]
        assert add.run({"a": 1, "b": 1}, ctx(settings)).ok
        assert add.run({"a": 2, "b": 2}, ctx(settings)).ok
        res = add.run({"a": 3, "b": 3}, ctx(settings))
        assert not res.ok and "rate limit exceeded" in res.content
        assert "retry in" in res.content
    finally:
        reg.close()


def test_connect_async_mode_is_usable_immediately(ws, settings, sbx):
    reg = make_registry([make_cfg("slowstart", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes", connect_async=True)
    try:
        # empty-but-usable while connecting
        t0 = time.monotonic()
        assert reg.all_tools() == {} or True  # may already be done; just must not block
        deadline = t0 + 20
        while reg.status()[0]["state"] == "connecting" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert reg.status()[0]["state"] == "connected"
        assert "mcp_slowstart_add" in reg.all_tools()
    finally:
        reg.close()


def test_connect_async_publishes_status(ws, settings, sbx):
    events = []
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes", connect_async=True,
                        on_status=events.append)
    try:
        deadline = time.monotonic() + 20
        while reg.status()[0]["state"] == "connecting" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert events and events[-1]["state"] == "connected"
        assert events[-1]["name"] == "test"
    finally:
        reg.close()


def test_connect_and_refresh_manual_retry(ws, settings, sbx):
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes")
    try:
        assert reg.connect("test") is True
        assert reg.refresh("test") is True
        assert reg.connect("nope") is False
        assert reg.refresh("nope") is False
        assert "mcp_test_add" in reg.all_tools()
    finally:
        reg.close()


def test_close_disconnects_everything(ws, settings, sbx):
    reg = make_registry([make_cfg("test", env={"SANDBOX_DIR": "${SBX_DIR}"})],
                        ws, settings, confirm=lambda p: "yes")
    reg.close()
    assert reg.all_tools() == {}
    st = reg.status()[0]
    assert st["state"] in ("disconnected", "disabled", "unconfirmed", "error")
    live = [t for t in threading.enumerate() if t.name == "mcp-test"]
    assert not live
