"""Chat context and model picker, factory pause and stack, /api/models."""
import json
import threading
import time
import pytest
from agent.factory.executor import NodeResult, ParallelExecutor
from agent.factory.graph import Node
from agent.factory.scheduler import Scheduler, Status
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
        async with running(tmp_path) as (server, s, base):
            async with s.get(base + "/api/models") as r:
                text = await r.text()
            assert "key" not in text.lower()
    run(go())
def test_factory_start_validates_stack_and_pause_needs_run(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "factory.start", {"idea": "x", "stack": "cobol"}, "a")
            assert (await until(ws, lambda f: f.get("id") == "a"))[-1]["code"] == "invalid"
            await send(ws, "factory.pause", {"paused": True}, "b")
            assert (await until(ws, lambda f: f.get("id") == "b"))[-1]["code"] == "not_found"
            await send(ws, "factory.pause", {"paused": "yes"}, "c")
            assert (await until(ws, lambda f: f.get("id") == "c"))[-1]["code"] == "invalid"
    run(go())
def test_factory_run_with_stack_and_pause_events(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "factory.start", {"idea": "text stats", "stack": "python-cli", "yes_checkpoints": True}, "a")
            ack = await until(ws, lambda f: f.get("id") == "a")
            assert ack[-1]["kind"] == "ack"
            await send(ws, "factory.pause", {"paused": True}, "p")
            await until(ws, is_event("run_paused"))
            await send(ws, "factory.pause", {"paused": False}, "q")
            frames = await until(ws, is_event("run_finished"), timeout=120)
            assert any(f["kind"] == "event" and f["event"]["type"] == "run_resumed" for f in frames)
            assert frames[-1]["event"]["data"]["outcome"] == "passed"
            idea = next((server.config.workspace.root / ".factory" / "runs").iterdir()) / "idea.md"
            assert "Target stack: python-cli" in idea.read_text()
    run(go())
def test_factory_iterate_from_the_ide(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "factory.start", {"change_request": "add a thing"}, "n")
            err = (await until(ws, lambda f: f.get("id") == "n"))[-1]
            assert err["code"] == "invalid" and "no .factory directory" in err["message"]
            await send(ws, "factory.start", {"change_request": "x", "iterate_of": "../x"}, "m")
            assert (await until(ws, lambda f: f.get("id") == "m"))[-1]["code"] == "invalid"
            await send(ws, "factory.start", {"idea": "text stats", "yes_checkpoints": True}, "a")
            await until(ws, is_event("run_finished"), timeout=120)
            await send(ws, "factory.start", {"change_request": "add a --top option", "yes_checkpoints": True}, "b")
            frames = await until(ws, is_event("run_finished"), timeout=120)
            assert frames[-1]["event"]["data"]["outcome"] == "passed"
            assert any(f["kind"] == "event" and f["event"]["type"] == "iterate_started" for f in frames)
            assert "CR-1" in (server.config.workspace.root / ".factory" / "changerequests.md").read_text()
    run(go())
def N(id, deps=()):
    num = int(id.split("-")[1])
    return Node(id, "coding", "agent", "Developer", tuple(deps), frozenset(), 2000 + num)
def test_executor_pause_holds_new_nodes_until_continue():
    pause, cancel = threading.Event(), threading.Event()
    started = []
    def work(node):
        started.append(node.id)
        return NodeResult(True)
    pause.set()
    ex = ParallelExecutor(Scheduler([N("TASK-1"), N("TASK-2", ["TASK-1"])], 2), work, cancel, pause=pause)
    t = threading.Thread(target=ex.run)
    t.start()
    time.sleep(0.5)
    assert started == [] and t.is_alive()
    pause.clear()
    t.join(10)
    assert started == ["TASK-1", "TASK-2"] and not t.is_alive()
def test_executor_cancel_while_paused_ends():
    pause, cancel = threading.Event(), threading.Event()
    pause.set()
    ex = ParallelExecutor(Scheduler([N("TASK-1")], 1), lambda n: NodeResult(True), cancel, pause=pause)
    t = threading.Thread(target=ex.run)
    t.start()
    time.sleep(0.3)
    cancel.set()
    t.join(10)
    assert not t.is_alive() and ex.scheduler.status("TASK-1") == Status.CANCELLED
