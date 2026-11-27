import asyncio
import json
import os
import sys
import time

import aiohttp
import pytest

from agent import config
from tests.ide_helpers import connect, run, running, send, until

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="PTY is POSIX only")


async def term(s, base, **q):
    return await s.ws_connect(base + "/ws/terminal", params={"cols": 100, "rows": 30, **q}, headers={"Origin": base})


async def read_until(ws, needle, timeout=15):
    buf = ""
    end = time.monotonic() + timeout
    while needle not in buf:
        msg = await asyncio.wait_for(ws.receive(), max(0.1, end - time.monotonic()))
        assert msg.type == aiohttp.WSMsgType.TEXT, msg
        frame = json.loads(msg.data)
        if frame["t"] == "o":
            buf += frame["d"]
        elif frame["t"] == "x":
            break
    return buf


async def type_(ws, text):
    await ws.send_str(json.dumps({"t": "i", "d": text}))


@pytest.fixture(autouse=True)
def _sh(monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/sh")


def allow_shell(tmp_path, mode="allow"):
    config.save_setting("global", "permissions.shell", mode, None)


def test_deny_refuses_and_ask_needs_approval(tmp_path):
    async def go():
        allow_shell(tmp_path, "deny")
        async with running(tmp_path) as (server, s, base):
            with pytest.raises(aiohttp.WSServerHandshakeError) as err:
                await term(s, base)
            assert err.value.status == 403
        allow_shell(tmp_path, "ask")
        async with running(tmp_path) as (server, s, base):
            events = await connect(s, base)

            async def approve(answer):
                frames = await until(events, lambda f: f["kind"] == "event" and f["event"]["type"] == "permission_request")
                await send(events, "permission.answer", {"request_id": frames[-1]["event"]["data"]["request_id"], "answer": answer})
            task = asyncio.ensure_future(term(s, base))
            await approve("no")
            with pytest.raises(aiohttp.WSServerHandshakeError) as err:
                await task
            assert err.value.status == 403
            task = asyncio.ensure_future(term(s, base))
            await approve("always")
            ws = await task
            await ws.close()
            assert "shell" in server.services.session_allow
            ws = await term(s, base)  # no second prompt after "always"
            await ws.close()
    run(go())


def test_shell_runs_in_workspace_without_secrets_and_has_controlling_tty(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", "super-secret-key-value")
    monkeypatch.setenv("MY_SERVICE_TOKEN", "another-secret-value")
    allow_shell(tmp_path)

    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await term(s, base)
            await type_(ws, "env | sort; pwd; tty; echo DONE_$((40+2))\n")
            out = await read_until(ws, "DONE_42")
            assert "AGENT_API_KEY" not in out and "MY_SERVICE_TOKEN" not in out and "super-secret-key-value" not in out and "another-secret-value" not in out
            assert "AGENT_IDE_TERMINAL=1" in out and "TERM=xterm-256color" in out
            assert str(server.config.workspace.root) in out and "/dev/" in out
            await type_(ws, "sleep 30\n")
            await asyncio.sleep(0.3)
            await type_(ws, "\x03")  # Ctrl-C reaches the foreground job through the PTY
            await type_(ws, "echo ALIVE_$((1+1))\n")
            await read_until(ws, "ALIVE_2")
            await ws.send_str(json.dumps({"t": "r", "cols": 60, "rows": 20}))
            await type_(ws, "stty size; echo SIZE_$((1+1))\n")
            assert "20 60" in await read_until(ws, "SIZE_2")
            await ws.close()
    run(go())


def test_closing_socket_ends_child_and_shutdown_leaves_no_orphans(tmp_path):
    allow_shell(tmp_path)

    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await term(s, base)
            await type_(ws, "echo READY_$((1+1))\n")
            await read_until(ws, "READY_2")
            session = server.services.terminal.sessions[0]
            await ws.close()
            deadline = time.monotonic() + 3
            while session.proc.poll() is None and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            assert session.proc.poll() is not None
            ws2 = await term(s, base)
            await type_(ws2, "echo READY_$((2+2))\n")
            await read_until(ws2, "READY_4")
            last = server.services.terminal.sessions[0]
        assert last.proc.poll() is not None  # server.stop() closed it
    run(go())


def test_shell_exit_sends_exit_frame_and_bad_params(tmp_path):
    allow_shell(tmp_path)

    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await term(s, base)
            await type_(ws, "exit 3\n")
            seen = None
            while True:
                msg = await asyncio.wait_for(ws.receive(), 10)
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                frame = json.loads(msg.data)
                if frame["t"] == "x":
                    seen = frame["code"]
            assert seen == 3
            for q in ({"cols": "0"}, {"rows": "9999"}, {"cols": "x"}):
                with pytest.raises(aiohttp.WSServerHandshakeError) as err:
                    await term(s, base, **q)
                assert err.value.status == 400
    run(go())
