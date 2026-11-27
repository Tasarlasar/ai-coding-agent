"""Shared helpers for IDE tests: start a server on a random port and talk to it."""
import asyncio
import contextlib

import aiohttp

from agent.ide.app import IdeConfig, IdeServer
from agent.workspace import Workspace


@contextlib.asynccontextmanager
async def running(tmp_path, stub=True, authed=True, clock=None, provider_factory=None, **cfg):
    """Yield (server, session, base_url). The session carries the auth cookie when `authed`."""
    root = tmp_path / "ws"
    root.mkdir(exist_ok=True)
    config = IdeConfig(workspace=Workspace.validate(str(root)), stub=stub,
                       overrides={"model": "stub"} if stub else {}, disconnect_grace_s=0.0,
                       watch_interval_s=0.05, **cfg)
    server = IdeServer(config, provider_factory=provider_factory, clock=clock)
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
