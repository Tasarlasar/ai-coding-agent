"""Shared helpers for IDE tests: start a server on a random port and talk to it."""
import asyncio
import contextlib

import aiohttp

from agent.ide.app import IdeConfig, IdeServer
from agent.workspace import Workspace


@contextlib.asynccontextmanager
async def running(tmp_path, stub=True, authed=True, clock=None, provider_factory=None,
                  chat_provider_factory=None, **cfg):
    """Yield (server, session, base_url). The session carries the auth cookie when `authed`."""
    root = tmp_path / "ws"
    root.mkdir(exist_ok=True)
    config = IdeConfig(workspace=Workspace.validate(str(root)), stub=stub,
                       overrides={"model": "stub"} if stub else {}, disconnect_grace_s=0.0,
                       watch_interval_s=0.05, **cfg)
    server = IdeServer(config, provider_factory=provider_factory, clock=clock,
                       chat_provider_factory=chat_provider_factory)
    await server.start(0)
    base = f"http://127.0.0.1:{server.port}"
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(cookie_jar=jar) as session:
        if authed:
            async with session.get(f"{base}/?t={server.config.token}", allow_redirects=False) as r:
                assert r.status == 302
        try:
            yield server, session, base
        finally:
            await server.stop()


def run(coro):
    """Run a coroutine to completion."""
    return asyncio.run(coro)


async def connect(session, base):
    """Open the event WebSocket with a matching Origin."""
    return await session.ws_connect(base + "/ws", headers={"Origin": base})


async def send(ws, type_, data=None, id_="1"):
    """Send one command frame."""
    await ws.send_json({"id": id_, "type": type_, "data": data or {}})


async def until(ws, pred, timeout=60):
    """Read frames until `pred(frame)` is true; return all frames read."""
    frames = []
    while True:
        frame = await asyncio.wait_for(ws.receive_json(), timeout)
        frames.append(frame)
        if pred(frame):
            return frames


def event_types(frames):
    """Event types in order."""
    return [f["event"]["type"] for f in frames if f["kind"] == "event"]


def is_event(type_):
    """Predicate for `until`."""
    return lambda f: f["kind"] == "event" and f["event"]["type"] == type_
