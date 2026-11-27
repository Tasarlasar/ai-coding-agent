import asyncio
import threading

import aiohttp
import pytest

from agent.providers import Response, ToolCall
from agent.providers.fake import FakeProvider
from tests.ide_helpers import connect, event_types, is_event, run, running, send, until


def call(i, name, **a):
    import json
    return ToolCall(f"c{i}", name, a, json.dumps(a))


def test_chat_stub_run_streams_events_and_asks_permission(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "hello")
            snap = await until(ws, lambda f: f["kind"] == "snapshot")
            assert snap[-1]["data"]["chat"]["running"] is False
            await send(ws, "chat.send", {"text": "make notes", "review_mode": "supervised"}, "c1")
            frames = []
            answered = []
            while True:
                part = await until(ws, lambda f: (f["kind"] == "event" and f["event"]["type"] in ("permission_request", "done")))
                frames += part
                ev = part[-1]["event"]
                if ev["type"] == "done":
                    break
                answered.append(ev["data"]["prompt"])
                await send(ws, "permission.answer", {"request_id": ev["data"]["request_id"], "answer": "yes"}, "a")
            types = event_types(frames)
            assert types[0] == "chat_started" and types[-1] == "done"
            for needed in ("step", "tool_call", "tool_result", "agent_message", "context_usage"):
                assert needed in types
            assert types.index("tool_call") < types.index("tool_result") < types.index("agent_message")
            assert any("write_file" in p for p in answered) and any("edit_file" in p for p in answered)
            assert frames[-1]["event"]["data"]["outcome"] == "done"
            assert (server.config.workspace.root / "notes.txt").read_text() == "line one\nline 2\n"
            async with s.get(base + "/api/changes") as r:
                changes = (await r.json())["changes"]
            assert len(changes) == 2 and changes[0]["path"] == "notes.txt"
            async with s.get(base + "/api/usage") as r:
                assert (await r.json())["context_tokens"] is not None
    run(go())


def test_permission_deny_timeout_and_disconnect(tmp_path):
    writer = [Response(tool_calls=[call(1, "write_file", path="a.txt", content="x", reason="r")]),
              Response(text="done")]

    async def go():
        async with running(tmp_path, chat_provider_factory=lambda st, key: FakeProvider(list(writer)),
                           permission_timeout_s=0.3) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "chat.send", {"text": "x"})
            frames = await until(ws, is_event("done"))
            resolved = [f for f in frames if f["kind"] == "event" and f["event"]["type"] == "permission_resolved"]
            assert resolved and resolved[0]["event"]["data"]["answer"] == "no"  # timed out
            assert not (server.config.workspace.root / "a.txt").exists()
            result = [f for f in frames if f["kind"] == "event" and f["event"]["type"] == "tool_result"][0]
            assert result["event"]["data"]["ok"] is False
    run(go())

    async def disconnect():
        async with running(tmp_path, chat_provider_factory=lambda st, key: FakeProvider(list(writer)),
                           permission_timeout_s=30) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "chat.send", {"text": "x"})
            await until(ws, is_event("permission_request"))
            await ws.close()
            for _ in range(100):
                if not server.services.chat.running():
                    break
                await asyncio.sleep(0.05)
            assert not server.services.chat.running()
            assert not (server.config.workspace.root / "a.txt").exists()
    run(disconnect())


def test_stop_and_busy(tmp_path):
    gate = threading.Event()

    class Slow:
        def complete(self, messages, tools):
            gate.wait(10)
            return Response(tool_calls=[call(1, "list_dir", path=".")])

    async def go():
        async with running(tmp_path, chat_provider_factory=lambda st, key: Slow()) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "chat.send", {"text": "x"}, "a")
            await until(ws, lambda f: f["kind"] == "ack" and f["id"] == "a")
            await send(ws, "chat.send", {"text": "y"}, "b")
            err = await until(ws, lambda f: f["kind"] == "error")
            assert err[-1]["code"] == "busy"
            await send(ws, "factory.start", {"idea": "x"}, "c")
            err = await until(ws, lambda f: f["kind"] == "error" and f["id"] == "c")
            assert err[-1]["code"] == "busy"
            await send(ws, "chat.stop")
            gate.set()
            frames = await until(ws, is_event("done"))
            assert frames[-1]["event"]["data"]["outcome"] == "cancelled"
    run(go())


def test_invalid_frames_and_limits(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await ws.send_str("not json")
            assert (await ws.receive_json())["code"] == "invalid"
            await send(ws, "nope", id_="x")
            err = await until(ws, lambda f: f["kind"] == "error" and f["id"] == "x")
            assert err[-1]["code"] == "invalid"
            await send(ws, "chat.send", {"text": ""}, "e")
            assert (await until(ws, lambda f: f.get("id") == "e"))[-1]["code"] == "invalid"
            await send(ws, "chat.send", {"text": "\x12\x1b[A"}, "ctl")
            reply = (await until(ws, lambda f: f.get("id") == "ctl"))[-1]
            assert reply["code"] == "invalid" and "control characters" in reply["message"]
            await send(ws, "permission.answer", {"request_id": "zz", "answer": "yes"}, "p")
            assert (await until(ws, lambda f: f.get("id") == "p"))[-1]["code"] == "not_found"
            await send(ws, "fs.watch", {"paths": ["a"] * 51}, "w")
            assert (await until(ws, lambda f: f.get("id") == "w"))[-1]["code"] == "invalid"
            await ws.send_str("x"); await ws.send_str("y"); await ws.send_str("z")
            msg = await ws.receive()
            while msg.type == aiohttp.WSMsgType.TEXT:
                msg = await ws.receive()
            assert ws.close_code == 1008
            ws2 = await connect(s, base)
            try:
                await ws2.send_str("a" * 1_100_000)
            except ConnectionError:
                pass  # the server may close while the frame is still being written
            try:
                await ws2.receive()
            except Exception:  # noqa: BLE001
                pass
            assert ws2.closed and ws2.close_code in (1009, 1006, None)  # 1006 if the reset beat the close frame
            for _ in range(100):
                if not server.services.hub.conns:
                    break
                await asyncio.sleep(0.02)
            assert not server.services.hub.conns
    run(go())


def test_ws_rejects_missing_cookie_and_origin(tmp_path):
    async def go():
        async with running(tmp_path, authed=False) as (server, s, base):
            with pytest.raises(aiohttp.WSServerHandshakeError) as err:
                await s.ws_connect(base + "/ws", headers={"Origin": base})
            assert err.value.status == 401
        async with running(tmp_path) as (server, s, base):
            with pytest.raises(aiohttp.WSServerHandshakeError) as err:
                await s.ws_connect(base + "/ws", headers={"Origin": "http://evil.example"})
            assert err.value.status == 403
            with pytest.raises(aiohttp.WSServerHandshakeError) as err:
                await s.ws_connect(base + "/ws")
            assert err.value.status == 403
    run(go())


def test_factory_stub_run_over_ws_with_checkpoint_round_trip(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "factory.start", {"idea": "a text statistics tool"}, "f")
            ack = await until(ws, lambda f: f.get("id") == "f")
            run_id = ack[-1]["run_id"]
            frames = list(ack)
            approved = []
            while True:
                part = await until(ws, lambda f: f["kind"] == "event" and f["event"]["type"] in ("checkpoint_requested", "run_finished"))
                frames += part
                ev = part[-1]["event"]
                if ev["type"] == "run_finished":
                    break
                approved.append(ev["stage"])
                snap_before = server.services.factory.pending_checkpoints()
                assert snap_before and snap_before[0]["checkpoint_id"] == ev["data"]["checkpoint_id"]
                await send(ws, "checkpoint.resolve", {"checkpoint_id": ev["data"]["checkpoint_id"], "action": "approve"}, "k")
            assert approved == ["requirements", "design"]
            types = event_types(frames)
            assert "graph_updated" in types and "stage_started" in types and "metrics" in types
            assert frames[-1]["event"]["data"]["outcome"] == "passed"
            await until(ws, is_event("factory_idle"))
            async with s.get(f"{base}/api/factory/runs/{run_id}") as r:
                snap = await r.json()
            assert snap["state"] == "passed" and snap["debug"]["max"] == 5
            assert snap["metrics"]["calls"]["total"] > 0 and snap["artifacts"]
            async with s.get(f"{base}/api/factory/runs/{run_id}/artifact", params={"name": "spec.md"}) as r:
                assert r.status == 200
            # no change records for .factory files; project files only
            async with s.get(base + "/api/changes") as r:
                assert all(not c["path"].startswith(".factory") for c in (await r.json())["changes"])
            live = server.services.factory.snapshot()
            assert live["state"] == "passed" and live["live"] is False and live["nodes"]
    run(go())
