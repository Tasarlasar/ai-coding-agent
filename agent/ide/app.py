"""The IDE server: aiohttp application bound to 127.0.0.1 only."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aiohttp import web

from agent.ide import api
from agent.ide.security import MAX_FILE_BODY, AuthState, build_middlewares, new_secret
from agent.workspace import Workspace

STATIC_DIR = Path(__file__).resolve().parent / "static"
HOST = "127.0.0.1"  # literal on purpose: there is no option to bind elsewhere


@dataclass(frozen=True)
class IdeConfig:
    """Everything the server needs from its launcher."""
    workspace: Workspace
    stub: bool = False
    overrides: Mapping[str, Any] = field(default_factory=dict)
    token: str = field(default_factory=new_secret)
    session_secret: str = field(default_factory=new_secret)
    permission_timeout_s: float = 120.0
    disconnect_grace_s: float = 5.0
    max_open_bytes: int = 2_000_000
    max_save_bytes: int = MAX_FILE_BODY
    watch_interval_s: float = 2.0


class IdeServer:
    """Owns the aiohttp runner and the per-server services (files, chat, factory, terminal...)."""

    def __init__(self, config: IdeConfig, provider_factory: Callable | None = None,
                 clock: Callable[[], float] | None = None,
                 chat_provider_factory: Callable | None = None) -> None:
        self.config = config
        self.provider_factory = provider_factory  # local goal runs: () -> Provider
        self.chat_provider_factory = chat_provider_factory  # chat: (settings, api_key) -> Provider
        self.port = 0
        self.auth = AuthState(config.token, config.session_secret, clock or time.monotonic)
        self._runner: web.AppRunner | None = None
        self.app = web.Application(middlewares=build_middlewares(self.auth, lambda: self.port),
                                   client_max_size=MAX_FILE_BODY + 4096)
        self.services = api.Services(self)
        api.register(self.app, self)
        self.app.on_shutdown.append(self._on_shutdown)

    async def _on_shutdown(self, app: web.Application) -> None:
        await self.services.close()

    async def start(self, port: int = 0) -> tuple[str, int]:
        """Bind 127.0.0.1:port and return the actual address."""
        self._runner = web.AppRunner(self.app, access_log=None, shutdown_timeout=5.0)
        await self._runner.setup()
        site = web.TCPSite(self._runner, host=HOST, port=port)
        await site.start()
        addresses = list(self._runner.addresses)
        if len(addresses) != 1 or addresses[0][0] != HOST:
            await self._runner.cleanup()
            raise RuntimeError(f"server bound to unexpected addresses: {addresses}")
        self.port = int(addresses[0][1])
        self.services.start(asyncio.get_running_loop())
        return HOST, self.port

    def launch_url(self) -> str:
        """URL that exchanges the launch token for a session cookie."""
        return f"http://{HOST}:{self.port}/?t={self.config.token}"

    async def stop(self) -> None:
        """Cancel runs, close sockets and terminals, and stop listening."""
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
