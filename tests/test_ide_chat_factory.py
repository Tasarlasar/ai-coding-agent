"""Chat context and model picker, goal validation, /api/models."""
import json

import pytest

from agent.ide.chatctx import ContextError, build_context, with_context
from agent.providers import Response
from agent.providers.fake import FakeProvider
from agent.workspace import Workspace
from tests.ide_helpers import connect, is_event, run, running, send, until


def ws_with(tmp_path):
    root = tmp_path / "w"
    (root / "src" / "deep" / "deeper").mkdir(parents=True)
    (root / "src" / "a.py").write_text("print('hi')\n")
    (root / "src" / "deep" / "deeper" / "z.py").write_text("x = 1\n")
    (root / ".agent").mkdir()
    (root / ".agent" / "config.json").write_text("{}")
    (root / "bin.dat").write_bytes(b"\0\1\2")
    (root / "fence.md").write_text("```\ncode\n```\n")
    return Workspace.validate(str(root))
def test_build_context_file_and_folder(tmp_path):
    ws = ws_with(tmp_path)
    block = build_context(ws, [{"kind": "file", "path": "src/a.py"}, {"kind": "folder", "path": "src"}])
    assert "File src/a.py" in block and "print('hi')" in block
    assert "src/a.py" in block and "src/deep/" in block and "src/deep/deeper/" in block
    assert "z.py" not in block  # depth limit 2
    assert with_context("do it", block).endswith("Task:\ndo it")
    assert build_context(ws, None) == "" and with_context("x", "") == "x"
def test_build_context_rejects_bad_items(tmp_path):
    ws = ws_with(tmp_path)
    for items in ([{"kind": "file", "path": "../etc/passwd"}], [{"kind": "file", "path": "/etc/passwd"}],
                  [{"kind": "file", "path": ".agent/config.json"}], [{"kind": "file", "path": "bin.dat"}],
                  [{"kind": "file", "path": "src"}], [{"kind": "folder", "path": "src/a.py"}],
                  [{"kind": "x", "path": "src/a.py"}], [{"kind": "file", "path": "nope.py"}],
                  [{"kind": "file", "path": "src/a.py"}] * 11, "src/a.py", [{"kind": "file"}]):
        with pytest.raises(ContextError):
            build_context(ws, items)
def test_fence_grows_around_backticks(tmp_path):
    block = build_context(ws_with(tmp_path), [{"kind": "file", "path": "fence.md"}])
    assert "````" in block
def test_chat_send_context_and_model(tmp_path):
    seen = []
    def factory(settings, key):
        seen.append(settings.model)
        p = FakeProvider([Response(text="ok")])
        seen.append(p)
        return p
    async def go():
        async with running(tmp_path, chat_provider_factory=factory) as (server, s, base):
            (server.config.workspace.root / "a.py").write_text("SECRET_MARK = 1\n")
            async with s.get(base + "/api/models") as r:
                models = (await r.json())["models"]
            assert models[0] == "default" and "stub" in models
            ws = await connect(s, base)
            await send(ws, "chat.send", {"text": "look", "context": [{"kind": "file", "path": "a.py"}], "model": "stub"}, "a")
            await until(ws, is_event("done"))
            assert seen[0] == "stub"
            sent = json.dumps(seen[1].calls[0])
            assert "SECRET_MARK" in sent and "Task:" in sent
            await send(ws, "chat.send", {"text": "x", "context": [{"kind": "file", "path": "../x"}]}, "b")
            err = await until(ws, lambda f: f.get("id") == "b")
            assert err[-1]["code"] == "bad_context"
            await send(ws, "chat.send", {"text": "x", "model": "evil/model"}, "c")
            err = await until(ws, lambda f: f.get("id") == "c")
            assert err[-1]["code"] == "invalid"
            await send(ws, "chat.send", {"text": "x", "model": 5}, "d")
            assert (await until(ws, lambda f: f.get("id") == "d"))[-1]["code"] == "invalid"
            await send(ws, "chat.reset", {}, "e")
            assert (await until(ws, lambda f: f.get("id") == "e"))[-1]["kind"] == "ack"
    run(go())
def test_models_endpoint_never_returns_keys(tmp_path):
    async def go():
        async with running(tmp_path) as (_server, s, base):
            async with s.get(base + "/api/models") as r:
                text = await r.text()
            assert "key" not in text.lower()
    run(go())
def test_goal_validation(tmp_path):
    async def go():
        async with running(tmp_path) as (_server, s, base):
            ws = await connect(s, base)
            for payload in ({"idea": "x", "mode": "bad"}, {"idea": ""}, {"idea": "x", "stack": "node"}):
                await send(ws, "factory.start", payload, "invalid")
                assert (await until(ws, lambda f: f.get("id") == "invalid"))[-1]["code"] == "invalid"
    run(go())


def test_default_ide_chat_uses_local_runner(tmp_path, monkeypatch):
    from agent.factory import runner
    provider = FakeProvider([Response("local answer")])
    monkeypatch.setattr(runner, "OllamaProvider", lambda: provider)

    async def go():
        async with running(tmp_path, stub=False) as (_server, s, base):
            ws = await connect(s, base)
            await send(ws, "chat.send", {"text": "inspect"})
            frames = await until(ws, is_event("done"))
            assert frames[-1]["event"]["data"]["outcome"] == "answered"
            assert "delegate" in {t["function"]["name"] for t in provider.tools_seen[0]}
    run(go())
