"""msh-009: IDE MCP routes, status, toggle, confirm, and close order."""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

from agent.mcp.config import save_mcp_server
from tests.ide_helpers import run, running, connect, until, is_event, event_types

SERVER = Path(__file__).parent / "mcp_test_server.py"


def server_entry():
    return {"transport": "stdio",
            "command": [sys.executable, str(SERVER), "--mode", "stdio"],
            "env": {"SANDBOX_DIR": "${SBX_DIR}"}}


def hdr(base):
    return {"Origin": base}


def test_status_empty(tmp_path):
    async def go():
        async with running(tmp_path) as (srv, s, base):
            async with s.get(base + "/api/mcp/status") as r:
                assert r.status == 200
                d = await r.json()
            assert d["servers"] == []
            assert srv.services.mcp is not None
    run(go())


def test_pending_confirm_and_toggle(tmp_path, monkeypatch):
    d = tmp_path / "ws" / "sb"
    d.mkdir(parents=True)
    monkeypatch.setenv("SBX_DIR", str(d))

    async def go():
        # config written BEFORE the server starts, so the registry sees it
        root = tmp_path / "ws"
        (root / ".agent").mkdir(exist_ok=True)
        save_mcp_server(root, "test", server_entry())
        async with running(tmp_path) as (srv, s, base):
            # unconfirmed stdio server: pending-confirm, no tools
            async with s.get(base + "/api/mcp/status") as r:
                rows = (await r.json())["servers"]
            assert rows and rows[0]["name"] == "test"
            assert rows[0]["state"] == "pending-confirm" and rows[0]["tool_count"] == 0
            assert srv.services.mcp.all_tools() == {}

            # toggle off: writes the config, registry disables
            async with s.post(base + "/api/mcp/toggle", headers=hdr(base), json={"name": "test", "enabled": False}) as r:
                assert r.status == 200
                d2 = await r.json()
            assert d2["applied"] is True
            row = next(x for x in d2["servers"] if x["name"] == "test")
            assert row["state"] == "disabled"
            import json as _json
            raw = _json.loads((root / ".agent" / "config.json").read_text())
            assert raw["mcp_servers"]["test"]["enabled"] is False

            # toggle back on: pending-confirm again (still unconfirmed)
            async with s.post(base + "/api/mcp/toggle", headers=hdr(base), json={"name": "test", "enabled": True}) as r:
                d2 = await r.json()
            row = next(x for x in d2["servers"] if x["name"] == "test")
            assert row["state"] == "pending-confirm"

            # unknown server -> 404
            async with s.post(base + "/api/mcp/toggle", headers=hdr(base), json={"name": "nope", "enabled": True}) as r:
                assert r.status == 404
    run(go())


def test_confirm_declined_when_no_answer(tmp_path, monkeypatch):
    d = tmp_path / "ws" / "sb"
    d.mkdir(parents=True)
    monkeypatch.setenv("SBX_DIR", str(d))

    async def go():
        root = tmp_path / "ws"
        (root / ".agent").mkdir(exist_ok=True)
        save_mcp_server(root, "test", server_entry())
        async with running(tmp_path, permission_timeout_s=0.5) as (srv, s, base):
            async with s.post(base + "/api/mcp/confirm", headers=hdr(base), json={"name": "test"}) as r:
                assert r.status == 200
                d = await r.json()
            assert d["confirmed"] is False and d["answer"] == "no"
            row = next(x for x in d["servers"] if x["name"] == "test")
            assert row["state"] == "pending-confirm"  # declined leaves it disabled
            assert not (root / ".agent" / "state.json").exists() or \
                "test" not in (root / ".agent" / "state.json").read_text()
    run(go())


def test_retry_unknown_server_404(tmp_path):
    async def go():
        async with running(tmp_path) as (srv, s, base):
            async with s.post(base + "/api/mcp/retry", headers=hdr(base), json={"name": "nope"}) as r:
                assert r.status == 404
    run(go())


def test_mcp_status_changed_event_published(tmp_path, monkeypatch):
    d = tmp_path / "ws" / "sb"
    d.mkdir(parents=True)
    monkeypatch.setenv("SBX_DIR", str(d))

    async def go():
        root = tmp_path / "ws"
        (root / ".agent").mkdir(exist_ok=True)
        save_mcp_server(root, "off", {**server_entry(), "enabled": False})
        async with running(tmp_path) as (srv, s, base):
            # enabling the server from the route triggers a status event
            ws = await connect(s, base)
            async with s.post(base + "/api/mcp/toggle", headers=hdr(base), json={"name": "off", "enabled": True}) as r:
                assert r.status == 200
            frames = await until(ws, is_event("mcp_status_changed"), timeout=20)
            ev = [f for f in frames if f["kind"] == "event"
                  and f["event"]["type"] == "mcp_status_changed"][-1]["event"]["data"]
            assert ev["name"] == "off"
            await ws.close()
    run(go())
