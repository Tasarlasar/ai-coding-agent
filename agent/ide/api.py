"""HTTP routes and the per-server service container."""
from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING

from aiohttp import web

if TYPE_CHECKING:  # pragma: no cover
    from agent.ide.app import IdeServer


def error(status: int, code: str, message: str = "") -> web.Response:
    """JSON error body: a code and one short line, never a stack trace or a secret."""
    body = {"error": code}
    if message:
        body["message"] = message
    return web.json_response(body, status=status)


class Services:
    """Holds the services of one server; later slices attach files, chat, factory and so on."""

    def __init__(self, server: "IdeServer") -> None:
        self.server = server
        self.loop: asyncio.AbstractEventLoop | None = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """Called once the server is listening."""
        self.loop = loop

    async def close(self) -> None:
        """Stop background work before the server closes."""


def register(app: web.Application, server: "IdeServer") -> None:
    """Add every route to the application."""
    from agent.ide.app import STATIC_DIR

    async def index(request: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    async def workspace(request: web.Request) -> web.Response:
        return web.json_response({"name": server.config.workspace.root.name, "stub": server.config.stub,
                                  "platform_pty": sys.platform != "win32"})

    app.router.add_get("/", index)
    app.router.add_get("/api/workspace", workspace)
    app.router.add_static("/static", STATIC_DIR, follow_symlinks=False)
