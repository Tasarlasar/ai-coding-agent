"""Before/after snapshots of agent writes, so the user can reject individual hunks."""
from __future__ import annotations

import dataclasses
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from agent.ide.files import FileError, FileService
from agent.ide.hunks import apply_decisions, compute_hunks
from agent.tools import Tool, ToolContext, ToolResult, is_agent_dir_path

MAX_RECORDS = 200
MAX_SIDE_BYTES = 1_000_000


@dataclass
class ChangeRecord:
    """One agent write. `before` is None when the old content could not be diffed."""
    id: int
    path: str
    before: str | None
    after: str | None
    current: str | None
    role: str | None
    task_id: str | None
    ts: float
    decisions: dict[int, str] = field(default_factory=dict)

    def to_json(self, with_text: bool = True) -> dict:
        """JSON form including the hunks."""
        diffable = self.before is not None and self.after is not None
        hunks = [h.to_json() for h in compute_hunks(self.before, self.after)] if diffable else []
        out = {"id": self.id, "path": self.path, "role": self.role, "task_id": self.task_id, "ts": self.ts,
               "diffable": diffable, "hunks": hunks, "decisions": {str(k): v for k, v in self.decisions.items()},
               "created": self.before == ""}
        if with_text and diffable:
            out["before"], out["after"], out["current"] = self.before, self.after, self.current
        return out


def _read_text(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_SIDE_BYTES:
            return None
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


class ChangeStore:
    """Keeps up to 200 recent records in memory (lost on restart, documented)."""

    def __init__(self, files: FileService, on_change: Callable[[ChangeRecord], None] | None = None) -> None:
        self.files = files
        self.on_change = on_change
        self._lock = threading.Lock()
        self._records: list[ChangeRecord] = []
        self._next = 1

    # ---- capture ----
    def wrap_tools(self, tools: dict[str, Tool], role: str | None = None, task_id: str | None = None,
                   ) -> dict[str, Tool]:
        """Return copies of the write/edit tools that record a before/after pair on success."""
        out = dict(tools)
        for name in ("write_file", "edit_file"):
            tool = tools.get(name)
            if tool is not None:
                out[name] = dataclasses.replace(tool, run=self._wrap(tool, role, task_id))
        return out

    def _wrap(self, tool: Tool, role: str | None, task_id: str | None):
        def run(args: dict, ctx: ToolContext) -> ToolResult:
            try:
                real = ctx.workspace.resolve(args.get("path", ""))
            except Exception:  # noqa: BLE001
                return tool.run(args, ctx)
            rel = self.files.rel(real)
            if rel.split("/", 1)[0] in ("", ".factory", ".agent") or is_agent_dir_path(ctx.root, real):
                return tool.run(args, ctx)
            existed = real.exists()
            before = _read_text(real) if existed else ""
            result = tool.run(args, ctx)
            if result.ok:
                after = _read_text(real)
                self._add(rel, before, after, role, task_id)
            return result
        return run

    def _add(self, rel: str, before: str | None, after: str | None, role: str | None, task_id: str | None) -> None:
        with self._lock:
            rec = ChangeRecord(self._next, rel, before, after, after, role, task_id, time.time())
            self._next += 1
            self._records.append(rec)
            del self._records[:-MAX_RECORDS]
        if self.on_change is not None:
            try:
                self.on_change(rec)
            except Exception:  # noqa: BLE001
                pass

    # ---- queries ----
    def list(self) -> list[ChangeRecord]:
        """Newest first."""
        with self._lock:
            return list(reversed(self._records))

    def get(self, change_id: int) -> ChangeRecord:
        """Return a record or raise FileError 404."""
        with self._lock:
            for r in self._records:
                if r.id == change_id:
                    return r
        raise FileError(404, "not_found", "no such change")

    # ---- decisions ----
    def decide(self, change_id: int, decisions: dict) -> ChangeRecord:
        """Apply accept/reject decisions by hunk index. Only the newest record of a file can be rejected."""
        rec = self.get(change_id)
        if rec.before is None or rec.after is None:
            raise FileError(400, "not_diffable", "this change has no diff")
        hunk_count = len(compute_hunks(rec.before, rec.after))
        parsed: dict[int, str] = {}
        for key, value in decisions.items():
            try:
                idx = int(key)
            except (TypeError, ValueError):
                raise FileError(400, "invalid", "hunk index must be an integer") from None
            if not 0 <= idx < hunk_count or value not in ("accept", "reject"):
                raise FileError(400, "invalid", "unknown hunk or decision")
            parsed[idx] = value
        with self._lock:
            newer = any(r.path == rec.path and r.id > rec.id for r in self._records)
        merged = {**rec.decisions, **parsed}
        rejecting = {i for i, v in merged.items() if v == "reject"}
        if newer and rejecting != {i for i, v in rec.decisions.items() if v == "reject"}:
            raise FileError(409, "superseded", "a newer change touched this file; reject that one first")
        real = self.files._resolve(rec.path)
        disk = _read_text(real) if real.exists() else None
        if disk != rec.current and not (disk is None and rec.current is None):
            raise FileError(409, "conflict", "the file changed since the agent wrote it")
        new_text = apply_decisions(rec.before, rec.after, rejecting)
        try:
            if rec.before == "" and rejecting and len(rejecting) == hunk_count and real.exists():
                os.unlink(real)
                new_text = None
            elif new_text != disk:
                self.files.write_atomic(real, new_text.encode("utf-8"))
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not write file") from None
        if rejecting:
            self.files._touched(real)
        rec.decisions = merged
        rec.current = new_text
        return rec
