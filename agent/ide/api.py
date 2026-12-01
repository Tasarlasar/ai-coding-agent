"""HTTP routes and the per-server service container."""
from __future__ import annotations

import asyncio
import sys
import threading
from typing import TYPE_CHECKING

from aiohttp import web

from agent.ide import activity, runs, search as searching
from agent.ide.git import GitService, check_python
from agent.ide.changes import ChangeStore
from agent.ide.chat import ChatSession, PermissionBroker
from agent.ide.factory_bridge import FactoryService
from agent.ide.hub import WsHub
from agent.ide.settings_api import SettingsService
from agent.ide.terminal import TerminalManager
from agent.ide.files import FileError, FileService
from agent.ide.security import read_json, MAX_FILE_BODY
from agent.ide.watcher import Watcher
from agent.mcp import MCPRegistry, load_mcp_configs
from agent.mcp.config import record_mcp_confirmed, set_mcp_enabled
from agent.skills import SkillRegistry
from agent.hooks import HookRunner, load_hooks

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
        self.changes = ChangeStore(self.files, run_active=lambda: self.factory.active)
        self.watcher = Watcher(cfg.workspace)
        self.settings = SettingsService(cfg.workspace, cfg.overrides)
        self.session_allow: set[str] = set()
        self.activity = threading.Lock()  # held while a chat task or factory run is active
        self.last_usage: dict = {}
        self.hub = WsHub(self)
        self.broker = PermissionBroker(lambda t, d: self.hub.publish_ide(t, **d), cfg.permission_timeout_s)
        # MCP: once per server process; first-enable confirmation is deferred
        # to the settings panel (confirm=None), eager connect runs on a
        # background thread so startup never blocks on server health.
        self.mcp = MCPRegistry(
            load_mcp_configs(cfg.workspace.root), cfg.workspace,
            self.settings.effective().settings, confirm=None, connect_async=True,
            on_status=lambda row: self.hub.publish_ide("mcp_status_changed", **row))
        self.skills = SkillRegistry(cfg.workspace.root,
                                     body_max_chars=getattr(
                                         self.settings.effective().settings,
                                         "skill_body_max_chars", 4000))
        self.skill_pins: set[str] = set()
        import uuid as _uuid
        self.hooks = HookRunner(
            load_hooks(cfg.workspace.root), cfg.workspace, _uuid.uuid4().hex[:12],
            on_invoked=lambda info: self.hub.publish_ide("hook_invoked", **info))
        self.chat = ChatSession(self)
        self.factory = FactoryService(self)
        self.files.on_user_change = self.factory.note_user_change
        self.changes.on_change = self._change_recorded
        self.terminal = TerminalManager(self)

    def _change_recorded(self, rec) -> None:
        self.hub.publish_ide("change_recorded", id=rec.id, path=rec.path, role=rec.role, task_id=rec.task_id,
                             run_id=rec.run_id, mode=rec.mode, status=rec.status())
        self.hub.publish_ide("fs_changed", paths=[rec.path])

    def terminal_active(self) -> bool:
        """True if an IDE terminal is or was open during the current factory run."""
        return bool(self.terminal and self.terminal.opened_during_run())

    def terminals_close_all(self) -> None:
        """Close every terminal session (disconnect grace expired, shutdown)."""
        if self.terminal is not None:
            self.terminal.close_all()

    def usage(self) -> dict:
        """Context tokens against the budget, and tokens of the current factory run."""
        snap = self.factory.snapshot()
        metrics = (snap or {}).get("metrics") or {}
        out = {"context_tokens": None, "context_budget": None, "run_tokens": metrics.get("tokens")}
        out.update(self.last_usage)
        return out

    def skill_index(self) -> str:
        """The always-included skill index plus the bodies of session-pinned skills."""
        reg = self.skills
        parts = [reg.index_snippet()]
        for name in sorted(self.skill_pins):
            skill = reg.get(name)
            if skill is not None:
                parts.append(f"## Skill: {skill.name}\n\n{reg.body(skill)}")
        return "\n\n".join(p for p in parts if p)

    def pin_skill(self, name: str) -> bool:
        """Pin a skill for this server session (exact match required)."""
        if self.skills.get(name) is None:
            return False
        self.skills.pin(name)
        self.skill_pins.add(name)
        return True

    def unpin_skill(self, name: str) -> None:
        """Remove a session pin."""
        self.skill_pins.discard(name)
        self.skills.unpin(name)

    def skill_payloads(self) -> list[dict]:
        """Serializable skill list for the REST API and the panel."""
        return [{
            "name": s.name, "description": s.description, "when_to_use": s.when_to_use,
            "source": s.source, "pinned": s.name in self.skill_pins,
        } for s in self.skills.all()]

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """Called once the server is listening."""
        self.loop = loop
        self.hub.start()

    async def close(self) -> None:
        """Stop background work before the server closes."""
        loop = asyncio.get_running_loop()
        if getattr(self, "mcp", None) is not None:
            # close the registry BEFORE deny_all so pending prompts resolve,
            # then the stdio subprocesses die
            await loop.run_in_executor(None, self.mcp.close)
            self.mcp = None
        self.broker.deny_all()
        self.chat.stop()
        await loop.run_in_executor(None, self.terminals_close_all)
        await loop.run_in_executor(None, self.factory.close)
        await loop.run_in_executor(None, self.chat.join)
        await self.hub.close()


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
        return web.json_response({"name": server.config.workspace.root.name, "root": str(server.config.workspace.root), "stub": server.config.stub,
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
    async def fs_changed(request: web.Request) -> web.Response:
        raw = request.query.get("dirs", ".")
        dirs = [d for d in raw.split(",") if d] or ["."]
        return web.json_response(svc.files.changed(_int(request.query.get("since"), 0, 0, 10**12), dirs))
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
    async def changes_accept_all(request: web.Request) -> web.Response:
        body = await read_json(request)
        ids = body.get("ids")
        if ids is not None and not (isinstance(ids, list) and len(ids) <= 500 and all(
                isinstance(i, int) and not isinstance(i, bool) for i in ids)):
            raise FileError(400, "invalid", "ids must be a list of integers")
        done = svc.changes.accept_pending(ids)
        return web.json_response({"accepted": [r.id for r in done], "pending": svc.changes.pending_count()})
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

    @_guard
    async def settings_get(request: web.Request) -> web.Response:
        return web.json_response(svc.settings.view())

    @_guard
    async def settings_put(request: web.Request) -> web.Response:
        body = await read_json(request)
        svc.settings.save(body.get("scope"), body.get("key"), body.get("value"))
        return web.json_response({"ok": True, "settings": svc.settings.view()})

    @_guard
    async def settings_delete(request: web.Request) -> web.Response:
        svc.settings.save(request.query.get("scope"), request.query.get("key"), None)
        return web.json_response({"ok": True, "settings": svc.settings.view()})
    @_guard
    async def settings_raw(request: web.Request) -> web.Response:
        return web.json_response(svc.settings.raw_files(request.query.get("scope")))
    @_guard
    async def settings_key(request: web.Request) -> web.Response:
        body = await read_json(request)  # the body is never logged
        svc.settings.save_api_key(body.get("key"))
        return web.json_response({"key_set": True})

    @_guard
    async def settings_honor(request: web.Request) -> web.Response:
        body = await read_json(request)
        svc.settings.set_honor_loosening(body.get("honor"))
        return web.json_response({"ok": True})

    @_guard
    async def models_get(request: web.Request) -> web.Response:
        return web.json_response({"models": ["default", *svc.settings.models()]})
    @_guard
    async def usage(request: web.Request) -> web.Response:
        return web.json_response(svc.usage())

    @_guard
    async def activity_get(request: web.Request) -> web.Response:
        q = request.query
        limit = _int(q.get("limit"), 200, 1, 500)
        entries = activity.read_changes_filtered(ws, q.get("role") or None, q.get("run") or None, limit)
        return web.json_response({"entries": entries, "runs": runs.list_runs(ws)})

    @_guard
    async def search_get(request: web.Request) -> web.Response:
        q = request.query
        on = lambda k: q.get(k) in ("1", "true")
        n = _int(q.get("max"), searching.DEFAULT_RESULTS, 1, searching.MAX_RESULTS)
        args = (ws, q.get("q", ""), on("regex"), on("case"), on("word"), q.get("include"), q.get("exclude"), n)
        return web.json_response(await asyncio.get_running_loop().run_in_executor(None, searching.search, *args))
    @_guard
    async def files_list(request: web.Request) -> web.Response:
        limit = _int(request.query.get("limit"), searching.MAX_LIST, 1, searching.MAX_LIST)
        return web.json_response(await asyncio.get_running_loop().run_in_executor(None, searching.list_files, ws, limit))
    git = GitService(ws)
    async def blocking(fn, *args):
        return await asyncio.get_running_loop().run_in_executor(None, fn, *args)
    @_guard
    async def git_status(request: web.Request) -> web.Response:
        return web.json_response(await blocking(git.status))
    @_guard
    async def git_branch(request: web.Request) -> web.Response:
        return web.json_response(await blocking(git.branch))
    @_guard
    async def git_diff(request: web.Request) -> web.Response:
        return web.json_response(await blocking(git.diff, request.query.get("path"), request.query.get("staged") in ("1", "true")))
    @_guard
    async def git_stage(request: web.Request) -> web.Response:
        return web.json_response(await blocking(git.stage, (await read_json(request)).get("paths")))
    @_guard
    async def git_unstage(request: web.Request) -> web.Response:
        return web.json_response(await blocking(git.unstage, (await read_json(request)).get("paths")))
    @_guard
    async def git_commit(request: web.Request) -> web.Response:
        return web.json_response(await blocking(git.commit, (await read_json(request)).get("message")))
    @_guard
    async def git_discard(request: web.Request) -> web.Response:
        body = await read_json(request)
        res = await blocking(git.discard, body.get("paths"), body.get("confirm"))
        svc.hub.publish_ide("fs_changed", paths=[p for p in body["paths"] if isinstance(p, str)])
        return web.json_response(res)
    @_guard
    async def check_py(request: web.Request) -> web.Response:
        return web.json_response(await blocking(check_python, (await read_json(request, 1_100_000)).get("text")))

    # ---- MCP routes (status, toggle, confirm, retry) ----

    @_guard
    async def mcp_status(request: web.Request) -> web.Response:
        return web.json_response({"servers": await blocking(svc.mcp.status)})

    @_guard
    async def mcp_toggle(request: web.Request) -> web.Response:
        body = await read_json(request)
        name = body.get("name")
        if not isinstance(name, str) or not name:
            raise FileError(400, "invalid", "name is required")
        enabled = bool(body.get("enabled"))
        entry = await blocking(set_mcp_enabled, ws.root, name, enabled)
        if entry is None:
            raise FileError(404, "not_found", f"no configured MCP server named {name!r}")
        applied = await blocking(svc.mcp.set_enabled, name, enabled)
        return web.json_response({"name": name, "enabled": enabled, "applied": applied,
                                  "servers": await blocking(svc.mcp.status)})

    @_guard
    async def mcp_confirm(request: web.Request) -> web.Response:
        body = await read_json(request)
        name = body.get("name")
        if not isinstance(name, str) or svc.mcp.config(name) is None:
            raise FileError(404, "not_found", f"no configured MCP server named {name!r}")
        cfg_row = next((r for r in svc.mcp.status() if r["name"] == name), None)
        cmd = " ".join(getattr(svc.mcp.config(name), "command", ()) or ())
        prompt = (f"First launch of MCP stdio server '{name}': subprocess `{cmd or '(unknown)'}`. "
                  f"Allow? [mcp-setup]")
        answer = await blocking(svc.broker.ask, prompt)
        confirmed = answer in ("yes", "always")
        if confirmed:
            await blocking(record_mcp_confirmed, ws.root, name)
            await blocking(svc.mcp.connect, name)
        return web.json_response({"name": name, "confirmed": confirmed, "answer": answer,
                                  "servers": await blocking(svc.mcp.status)})

    @_guard
    async def mcp_retry(request: web.Request) -> web.Response:
        body = await read_json(request)
        name = body.get("name")
        if not isinstance(name, str) or svc.mcp.config(name) is None:
            raise FileError(404, "not_found", f"no configured MCP server named {name!r}")
        connected = await blocking(svc.mcp.connect, name)
        if connected:
            await blocking(svc.mcp.refresh, name)
        return web.json_response({"name": name, "connected": connected,
                                  "servers": await blocking(svc.mcp.status)})

    # ---- Skills routes (list, body, session pin) ----

    async def skills_list(request: web.Request) -> web.Response:
        return web.json_response({"skills": svc.skill_payloads()})

    async def skill_get(request: web.Request) -> web.Response:
        name = request.match_info["name"]
        skill = svc.skills.get(name)
        if skill is None:
            return error(404, "not_found", f"no skill named {name!r}")
        return web.json_response({
            "name": skill.name, "description": skill.description,
            "when_to_use": skill.when_to_use, "source": skill.source,
            "body": svc.skills.body(skill),
            "pinned": name in svc.skill_pins,
        })

    async def skill_pin(request: web.Request) -> web.Response:
        name = request.match_info["name"]
        if not svc.pin_skill(name):
            return error(404, "not_found", f"no skill named {name!r}")
        return web.json_response({"name": name, "pinned": True,
                                  "skills": svc.skill_payloads()})

    async def skill_unpin(request: web.Request) -> web.Response:
        name = request.match_info["name"]
        svc.unpin_skill(name)
        return web.json_response({"name": name, "pinned": False,
                                  "skills": svc.skill_payloads()})

    # ---- Hooks routes ----

    async def hooks_list(request: web.Request) -> web.Response:
        return web.json_response({"hooks": [{
            "id": h.id, "event": h.event, "match": h.match, "action": h.action,
            "priority": h.priority, "enabled": h.enabled, "source": h.source,
        } for h in svc.hooks.hooks]})

    app.router.add_get("/", index)
    app.router.add_get("/api/git/status", git_status)
    app.router.add_get("/api/git/branch", git_branch)
    app.router.add_get("/api/git/diff", git_diff)
    app.router.add_post("/api/git/stage", git_stage)
    app.router.add_post("/api/git/unstage", git_unstage)
    app.router.add_post("/api/git/commit", git_commit)
    app.router.add_post("/api/git/discard", git_discard)
    app.router.add_post("/api/check/python", check_py)
    app.router.add_get("/api/mcp/status", mcp_status)
    app.router.add_post("/api/mcp/toggle", mcp_toggle)
    app.router.add_post("/api/mcp/confirm", mcp_confirm)
    app.router.add_post("/api/mcp/retry", mcp_retry)
    app.router.add_get("/api/skills", skills_list)
    app.router.add_get("/api/skills/{name}", skill_get)
    app.router.add_post("/api/skills/{name}/pin", skill_pin)
    app.router.add_delete("/api/skills/{name}/pin", skill_unpin)
    app.router.add_get("/api/hooks", hooks_list)
    app.router.add_get("/api/search", search_get)
    app.router.add_get("/api/files/list", files_list)
    app.router.add_get("/ws", svc.hub.handler)
    app.router.add_get("/ws/terminal", svc.terminal.handler)
    app.router.add_get("/api/settings", settings_get)
    app.router.add_put("/api/settings", settings_put)
    app.router.add_delete("/api/settings", settings_delete)
    app.router.add_get("/api/settings/raw", settings_raw)
    app.router.add_post("/api/settings/api_key", settings_key)
    app.router.add_post("/api/settings/honor_loosening", settings_honor)
    app.router.add_get("/api/usage", usage)
    app.router.add_get("/api/models", models_get)
    app.router.add_get("/api/activity", activity_get)
    app.router.add_get("/api/tree", tree)
    app.router.add_get("/api/file", file_get)
    app.router.add_put("/api/file", file_put)
    app.router.add_get("/api/fs/changed", fs_changed)
    app.router.add_post("/api/fs/create", fs_create)
    app.router.add_post("/api/fs/rename", fs_rename)
    app.router.add_delete("/api/fs", fs_delete)
    app.router.add_get("/api/changes", changes_list)
    app.router.add_post("/api/changes/accept_all", changes_accept_all)
    app.router.add_get("/api/changes/{id}", change_get)
    app.router.add_post("/api/changes/{id}/hunks", change_hunks)
    app.router.add_get("/api/factory/runs", runs_list)
    app.router.add_get("/api/factory/runs/{id}", run_get)
    app.router.add_get("/api/factory/runs/{id}/artifact", artifact_get)
    app.router.add_get("/api/workspace", workspace)
    app.router.add_static("/static", STATIC_DIR, follow_symlinks=False)
