"""HTTP routes and the per-server service container."""
from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING

from aiohttp import web

from agent.ide import runs
from agent.ide.changes import ChangeStore
from agent.ide.files import FileError, FileService
from agent.ide.security import read_json, MAX_FILE_BODY
from agent.ide.watcher import Watcher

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
        cfg = server.config
        self.files = FileService(cfg.workspace, cfg.max_open_bytes, cfg.max_save_bytes)
        self.changes = ChangeStore(self.files)
        self.watcher = Watcher(cfg.workspace)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """Called once the server is listening."""
        self.loop = loop

    async def close(self) -> None:
        """Stop background work before the server closes."""


def _guard(fn):
    """Turn FileError into the JSON error body."""
    async def wrapper(request: web.Request) -> web.StreamResponse:
        try:
            return await fn(request)
        except FileError as exc:
            return error(exc.status, exc.code, exc.message) if not exc.extra else web.json_response(
                {"error": exc.code, "message": exc.message, **exc.extra}, status=exc.status)
    return wrapper


def _int(value: str | None, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value) if value is not None else default
    except ValueError:
        raise FileError(400, "invalid", "expected an integer") from None
    if not lo <= n <= hi:
        raise FileError(400, "invalid", f"value must be between {lo} and {hi}")
    return n


def register(app: web.Application, server: "IdeServer") -> None:
    """Add every route to the application."""
    from agent.ide.app import STATIC_DIR

    async def index(request: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    async def workspace(request: web.Request) -> web.Response:
        return web.json_response({"name": server.config.workspace.root.name, "stub": server.config.stub,
                                  "platform_pty": sys.platform != "win32"})

    svc = server.services
    ws = server.config.workspace

    @_guard
    async def tree(request: web.Request) -> web.Response:
        return web.json_response(svc.files.tree(request.query.get("path", "."), request.query.get("hidden") == "1"))

    @_guard
    async def file_get(request: web.Request) -> web.Response:
        return web.json_response(svc.files.read(request.query.get("path", "")))

    @_guard
    async def file_put(request: web.Request) -> web.Response:
        body = await read_json(request, MAX_FILE_BODY)
        if_match = body.get("if_match")
        if if_match is not None and not isinstance(if_match, str):
            raise FileError(400, "invalid", "if_match must be a string")
        return web.json_response(svc.files.save(body.get("path"), body.get("content"), if_match))

    @_guard
    async def fs_create(request: web.Request) -> web.Response:
        body = await read_json(request)
        return web.json_response(svc.files.create(body.get("path"), body.get("kind")), status=201)

    @_guard
    async def fs_rename(request: web.Request) -> web.Response:
        body = await read_json(request)
        return web.json_response(svc.files.rename(body.get("from"), body.get("to")))

    @_guard
    async def fs_delete(request: web.Request) -> web.Response:
        return web.json_response(svc.files.delete(request.query.get("path")))

    @_guard
    async def changes_list(request: web.Request) -> web.Response:
        return web.json_response({"changes": [r.to_json(with_text=False) for r in svc.changes.list()]})

    @_guard
    async def change_get(request: web.Request) -> web.Response:
        return web.json_response(svc.changes.get(_int(request.match_info["id"], 0, 1, 10**9)).to_json())

    @_guard
    async def change_hunks(request: web.Request) -> web.Response:
        body = await read_json(request)
        decisions = body.get("decisions")
        if not isinstance(decisions, dict):
            raise FileError(400, "invalid", "decisions must be an object")
        return web.json_response(svc.changes.decide(_int(request.match_info["id"], 0, 1, 10**9), decisions).to_json())

    @_guard
    async def runs_list(request: web.Request) -> web.Response:
        return web.json_response({"runs": runs.list_runs(ws)})

    @_guard
    async def run_get(request: web.Request) -> web.Response:
        snap = runs.snapshot_from_disk(ws, request.match_info["id"])
        snap["artifacts"] = runs.list_artifacts(ws, request.match_info["id"])
        return web.json_response(snap)

    @_guard
    async def artifact_get(request: web.Request) -> web.Response:
        return web.json_response(runs.read_artifact(ws, request.match_info["id"], request.query.get("name")))

    app.router.add_get("/", index)
    app.router.add_get("/api/tree", tree)
    app.router.add_get("/api/file", file_get)
    app.router.add_put("/api/file", file_put)
    app.router.add_post("/api/fs/create", fs_create)
    app.router.add_post("/api/fs/rename", fs_rename)
    app.router.add_delete("/api/fs", fs_delete)
    app.router.add_get("/api/changes", changes_list)
    app.router.add_get("/api/changes/{id}", change_get)
    app.router.add_post("/api/changes/{id}/hunks", change_hunks)
    app.router.add_get("/api/factory/runs", runs_list)
    app.router.add_get("/api/factory/runs/{id}", run_get)
    app.router.add_get("/api/factory/runs/{id}/artifact", artifact_get)
    app.router.add_get("/api/workspace", workspace)
    app.router.add_static("/static", STATIC_DIR, follow_symlinks=False)
