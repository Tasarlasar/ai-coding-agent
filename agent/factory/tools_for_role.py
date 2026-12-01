"""Role-aware tool registry: only allowed tools, atomic writes, ownership of run artifacts."""
from __future__ import annotations

import os
import threading
from pathlib import Path

from agent.factory.roles import RoleSpec
from agent.factory.store import OwnershipError, RunStore
from agent.tools import (MAX_FILE_BYTES, atomic_write_bytes, Tool, ToolContext, ToolResult, _err, _resolve, _schema,
                         _ToolFail, build_tools, is_agent_dir_path)

MAX_QUESTION = 300
MAX_DEFAULT = 200


_atomic_replace = atomic_write_bytes


def _store_target(store: RunStore, role: str, ctx: ToolContext, path: Path) -> tuple[str | None, ToolResult | None]:
    """Return (run-relative artifact name or None, error result or None)."""
    rel = ctx.workspace.rel(path)
    name = store.run_relative(rel)
    if name is not None:
        try:
            store.check_owner(role, name)
        except OwnershipError as exc:
            return None, _err(str(exc))
        return name, None
    if rel == ".factory" or rel.startswith(".factory/"):
        return None, _err(f"{role} may not write {rel}")
    return None, None


def tools_for_role(role: RoleSpec, store: RunStore, bus=None, task_id: str | None = None,
                   mcp_registry=None, skill_registry=None) -> dict[str, Tool]:
    """Return the tool registry for a role: allowed tools only, atomic file writes, `unknown` tool.

    MCP tools are opt-in per role: a role gets exactly the namespaced
    `mcp_*` names enumerated in `role.mcp_tools`, never the whole registry.
    """
    base = build_tools()
    out: dict[str, Tool] = {n: base[n] for n in role.tools if n in base}

    def write_file(args: dict, ctx: ToolContext) -> ToolResult:
        try:
            path = _resolve(ctx, args["path"])
        except _ToolFail as exc:
            return _err(exc.message)
        if is_agent_dir_path(ctx.root, path):
            return _err("paths under .agent/ are reserved for the agent runtime")
        if path.is_dir():
            return _err(f"is a directory: {args['path']}")
        content = args["content"]
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            return _err("content exceeds 1 MB")
        name, error = _store_target(store, role.name, ctx, path)
        if error:
            return error
        if name is not None:
            store.write_artifact(name, content, role.name)
        else:
            _atomic_replace(path, content.encode("utf-8"))
        return ToolResult(True, f"wrote {len(content)} chars to {args['path']}")

    def edit_file(args: dict, ctx: ToolContext) -> ToolResult:
        try:
            path = _resolve(ctx, args["path"])
        except _ToolFail as exc:
            return _err(exc.message)
        if is_agent_dir_path(ctx.root, path):
            return _err("paths under .agent/ are reserved for the agent runtime")
        old, new = args["old_text"], args["new_text"]
        if not old:
            return _err("old_text must not be empty")
        if not path.is_file():
            return _err(f"file not found: {args['path']}")
        name, error = _store_target(store, role.name, ctx, path)
        if error:
            return error
        raw = path.read_bytes()
        if b"\0" in raw[:8192]:
            return _err(f"binary file refused: {args['path']}")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return _err(f"file is not valid UTF-8, refusing to edit: {args['path']}")
        count = text.count(old)
        if count == 0:
            return _err(f"old_text not found in {args['path']}. Re-read the file and copy the text exactly.")
        if count > 1:
            return _err(f"old_text matches {count} times in {args['path']}. "
                        "Include more surrounding lines to make it unique.")
        updated = text.replace(old, new, 1)
        if len(updated.encode("utf-8")) > MAX_FILE_BYTES:
            return _err("content exceeds 1 MB")
        if name is not None:
            store.write_artifact(name, updated, role.name)
        else:
            _atomic_replace(path, updated.encode("utf-8"))
        return ToolResult(True, f"edited {args['path']}")

    if "write_file" in out:
        out["write_file"] = Tool("write_file", out["write_file"].category, out["write_file"].schema, write_file)
    if "edit_file" in out:
        out["edit_file"] = Tool("edit_file", out["edit_file"].category, out["edit_file"].schema, edit_file)

    def unknown(args: dict, ctx: ToolContext) -> ToolResult:
        question, default = args["question"], args["default"]
        if len(question) > MAX_QUESTION:
            return _err(f"question exceeds {MAX_QUESTION} characters")
        if len(default) > MAX_DEFAULT:
            return _err(f"default exceeds {MAX_DEFAULT} characters")
        uid = store.add_unknown(question, default, role.name)
        if bus is not None:
            bus.publish("unknown_added", role=role.name, task_id=task_id, id=uid, question=question[:200])
        return ToolResult(True, f"recorded {uid}")

    if "unknown" in role.tools:
        out["unknown"] = Tool("unknown", "read", _schema(
            "unknown", "Record an open question with the default you will assume. Use instead of guessing.",
            {"question": {"type": "string", "description": "the open question (max 300 chars)"},
             "default": {"type": "string", "description": "the assumption you will use (max 200 chars)"}},
            ["question", "default"]), unknown)

    if mcp_registry is not None and role.mcp_tools:
        available = mcp_registry.all_tools()
        for name in role.mcp_tools:
            if name in available:
                out[name] = available[name]

    if skill_registry is not None and role.skills:
        from agent.skills.tool import use_skill_tool
        out["use_skill"] = use_skill_tool(skill_registry)
    return out
