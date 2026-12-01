"""msh-018: IDE hook surfacing — GET /api/hooks, hook_invoked events; CLI session_start."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from tests.ide_helpers import run, running, connect, until, is_event, event_types


def write_hooks(root: Path, hooks):
    (root / ".agent").mkdir(parents=True, exist_ok=True)
    (root / ".agent" / "hooks.json").write_text(json.dumps({"version": 1, "hooks": hooks}))


def test_api_hooks_lists_configured(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    write_hooks(root, [
        {"id": "guard-shell", "event": "pre_tool_use", "match": "^run_shell$",
         "action": "shell", "command": ["/bin/echo", "ok"], "priority": 1},
        {"id": "note", "event": "post_tool_use", "action": "prompt",
         "snippet": "style rules", "priority": 0},
    ])

    async def go():
        async with running(tmp_path) as (srv, s, base):
            async with s.get(base + "/api/hooks") as r:
                assert r.status == 200
                d = await r.json()
        by = {h["id"]: h for h in d["hooks"]}
        assert by["guard-shell"]["event"] == "pre_tool_use"
        assert by["guard-shell"]["match"] == "^run_shell$"
        assert by["guard-shell"]["source"] == "workspace"
        assert by["note"]["action"] == "prompt"
        assert by["note"]["priority"] == 0
    run(go())


def test_api_hooks_empty_by_default(tmp_path):
    async def go():
        async with running(tmp_path) as (srv, s, base):
            async with s.get(base + "/api/hooks") as r:
                d = await r.json()
        assert d["hooks"] == []
    run(go())


def test_hook_invoked_event_published(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    write_hooks(root, [
        {"id": "always", "event": "pre_tool_use", "match": "",
         "action": "shell", "command": ["/bin/echo", "ok"]},
    ])

    async def go():
        async with running(tmp_path) as (srv, s, base):
            ws = await connect(s, base)
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(
                None,
                lambda: srv.services.hooks.fire(
                    "pre_tool_use",
                    {"session_id": "ide", "event": "pre_tool_use", "tool": "run_shell"},
                    tool_name="run_shell"))
            frames = await until(ws, is_event("hook_invoked"), timeout=20)
            data = [f for f in frames if f["kind"] == "event"
                    and f["event"]["type"] == "hook_invoked"][-1]["event"]["data"]
            assert data["hook_id"] == "always"
            assert data["event"] == "pre_tool_use"
            assert data["decision"] in ("allow", "error")
            assert "duration_ms" in data
            await ws.close()
    run(go())


def test_cli_session_start_hook_fires(monkeypatch, tmp_path, capsys):
    import builtins
    from agent import cli
    root = tmp_path / "ws"
    root.mkdir()
    log = tmp_path / "session.jsonl"
    write_hooks(root, [
        {"id": "startup-note", "event": "session_start", "action": "shell",
         "command": ["/usr/bin/tee", "-a", str(log)]}])

    def fake_input(prompt=""):
        raise EOFError

    monkeypatch.setattr(builtins, "input", fake_input)
    code = cli.main(["--workspace", str(root), "--model", "stub"])
    assert code == 0
    rows = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    assert any(r["event"] == "session_start" for r in rows)
    assert any(str(root) in r.get("workspace", "") for r in rows)
