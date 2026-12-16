"""Before/after snapshots of agent writes, so the user can reject individual hunks."""
from __future__ import annotations

import builtins
import dataclasses
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from agent.ide.files import FileError, FileService
from agent.ide.hunks import apply_decisions, compute_hunks
from agent.tools import Tool, ToolContext, ToolResult, is_agent_dir_path

MAX_RECORDS = 200
MAX_SIDE_BYTES = 1_000_000


REVIEW_MODES = ("supervised", "auto")
@dataclass
class ChangeRecord:
    """One agent write. `before` is None when the old content could not be diffed.

    The write is already on disk when the record exists (the agent must see its own files). `mode` says how the
    user wants it handled: `supervised` records stay `pending` until every hunk is accepted or rejected, `auto`
    records are `applied` and need no decision (they can still be rejected afterwards, like any other record).
    """
    id: int
    path: str
    before: str | None
    after: str | None
    current: str | None
    role: str | None
    task_id: str | None
    ts: float
    decisions: dict[int, str] = field(default_factory=dict)
    mode: str = "supervised"
    run_id: str | None = None
    committed: str | None = None  # short git hash when the factory committed this file after the write

    def status(self, hunk_count: int | None = None) -> str:
        """`pending` (supervised, undecided hunks left), `reviewed` (supervised, all decided) or `applied`."""
        if self.mode != "supervised" or self.before is None or self.after is None:
            return "applied"
        if hunk_count is None:
            hunk_count = len(compute_hunks(self.before, self.after))
        return "pending" if any(i not in self.decisions for i in range(hunk_count)) else "reviewed"

    def to_json(self, with_text: bool = True) -> dict:
        """JSON form including the hunks."""
        diffable = self.before is not None and self.after is not None
        hunks = []
        if self.before is not None and self.after is not None:
            hunks = [h.to_json() for h in compute_hunks(self.before, self.after)]
        out = {"id": self.id, "path": self.path, "role": self.role, "task_id": self.task_id, "ts": self.ts,
               "diffable": diffable, "hunks": hunks, "decisions": {str(k): v for k, v in self.decisions.items()},
               "created": self.before == "", "mode": self.mode, "run_id": self.run_id, "committed": self.committed,
               "status": self.status(len(hunks) if diffable else 0)}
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

    def __init__(self, files: FileService, on_change: Callable[[ChangeRecord], None] | None = None,
                 run_active: Callable[[], bool] | None = None) -> None:
        self.files = files
        self.on_change = on_change
        self.run_active = run_active  # True while a factory run is going; blocks file-changing decisions on its records
        self._lock = threading.Lock()
        self._path_locks: dict[str, threading.Lock] = {}
        self._records: list[ChangeRecord] = []
        self._next = 1

    # ---- capture ----
    def _path_lock(self, rel: str) -> threading.Lock:
        with self._lock:
            return self._path_locks.setdefault(rel, threading.Lock())

    def wrap_tools(self, tools: dict[str, Tool], role: str | None = None, task_id: str | None = None,
                   mode: str = "supervised", run_id: str | None = None) -> dict[str, Tool]:
        """Return copies of the write/edit tools that record a before/after pair on success.

        Only `run` is replaced: permission checks, role scopes and ownership happen before `run` is called, and
        the wrapped tool itself does the write, so wrapping cannot widen what an agent may write.
        """
        if mode not in REVIEW_MODES:
            raise ValueError("review mode must be supervised or auto")
        out = dict(tools)
        for name in ("write_file", "edit_file"):
            tool = tools.get(name)
            if tool is not None:
                out[name] = dataclasses.replace(tool, run=self._wrap(tool, role, task_id, mode, run_id))
        return out

    def _wrap(self, tool: Tool, role: str | None, task_id: str | None, mode: str, run_id: str | None):
        def run(args: dict, ctx: ToolContext) -> ToolResult:
            try:
                real = ctx.workspace.resolve(args.get("path", ""))
            except Exception:  # noqa: BLE001
                return tool.run(args, ctx)
            rel = self.files.rel(real)
            if rel.split("/", 1)[0] in ("", ".factory", ".agent") or is_agent_dir_path(ctx.root, real):
                return tool.run(args, ctx)
            with self._path_lock(rel):  # parallel agents: one capture per file at a time
                existed = real.exists()
                before = _read_text(real) if existed else ""
                result = tool.run(args, ctx)
                if result.ok:
                    after = _read_text(real)
                    if not (existed and before is not None and before == after):  # a no-op rewrite has nothing to review
                        self._add(rel, before, after, role, task_id, mode, run_id)
            return result
        return run

    def _add(self, rel: str, before: str | None, after: str | None, role: str | None, task_id: str | None,
             mode: str = "supervised", run_id: str | None = None) -> None:
        with self._lock:
            rec = ChangeRecord(self._next, rel, before, after, after, role, task_id, time.time(),
                               mode=mode, run_id=run_id)
            self._next += 1
            self._records.append(rec)
            del self._records[:-MAX_RECORDS]
        if self.on_change is not None:
            try:
                self.on_change(rec)
            except Exception:  # noqa: BLE001
                return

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
    def mark_committed(self, run_id: str, task_id: str, paths: builtins.list[str], sha: str) -> None:
        """Note that the factory committed these files for a task (the commit is never rewritten)."""
        wanted = set(paths)
        with self._lock:
            for r in self._records:
                if r.run_id == run_id and r.task_id == task_id and r.path in wanted:
                    r.committed = sha[:12]
    def pending_count(self) -> int:
        """Number of supervised records with undecided hunks."""
        with self._lock:
            records = list(self._records)
        return sum(1 for r in records if r.status() == "pending")
    def accept_pending(self, ids: builtins.list[int] | None = None) -> builtins.list[ChangeRecord]:
        """Accept every undecided hunk of the pending records (all of them, or the listed ids)."""
        with self._lock:
            targets = [r for r in self._records if r.status() == "pending" and (ids is None or r.id in ids)]
        for rec in targets:
            count = len(compute_hunks(rec.before or "", rec.after or ""))
            rec.decisions = {**{i: "accept" for i in range(count)}, **rec.decisions}
        return targets
    def decide(self, change_id: int, decisions: dict) -> ChangeRecord:
        """Apply accept/reject decisions by hunk index. Only the newest record of a file can be rejected.

        Accepting only records the decision. Rejecting restores the hunk's earlier text in the working tree, and
        is refused (409) when the file changed since the agent wrote it, when a newer change touched it, or when
        the record belongs to a factory run that is still going. Git history is never rewritten.
        """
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
        merged = {**rec.decisions, **parsed}
        rejecting = {i for i, v in merged.items() if v == "reject"}
        if rejecting == {i for i, v in rec.decisions.items() if v == "reject"}:
            rec.decisions = merged  # nothing on disk changes
            return rec
        factory_record = rec.run_id is not None and not rec.run_id.startswith("chat-")
        if factory_record and self.run_active is not None and self.run_active():
            raise FileError(409, "run_active", "a factory run is still going; reject after it finishes or stop it")
        with self._lock:
            newer = any(r.path == rec.path and r.id > rec.id for r in self._records)
        if newer:
            raise FileError(409, "superseded", "a newer change touched this file; reject that one first")
        real = self.files._resolve(rec.path)
        disk = _read_text(real) if real.exists() else None
        if disk != rec.current and not (disk is None and rec.current is None):
            raise FileError(409, "conflict", "the file changed since the agent wrote it")
        new_text: str | None = apply_decisions(rec.before, rec.after, rejecting)
        try:
            if rec.before == "" and rejecting and len(rejecting) == hunk_count and real.exists():
                os.unlink(real)
                new_text = None
            elif new_text is not None and new_text != disk:
                self.files.write_atomic(real, new_text.encode("utf-8"))
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not write file") from None
        if rejecting:
            self.files._touched(real)
        rec.decisions = merged
        rec.current = new_text
        return rec
