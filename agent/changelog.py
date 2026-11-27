"""Compact, runtime-written change log. No model calls, no diffs, no shell command text."""
from __future__ import annotations

import os
import re
import threading
from datetime import datetime
from pathlib import Path

from agent import config, secrets
from agent.workspace import Workspace

NO_REASON = "(none given)"
MAX_REASON = 200
MAX_REQUEST = 80
MAX_FILES = 8
MAX_VERIFY = 4
SUMMARY_CAP = 1500
_APPEND_LOCK = threading.Lock()


def _field(text: str) -> str:
    """One-line, pipe-free field."""
    return re.sub(r"[|\r\n]+", " ", text)


def _reason(reason: str | None) -> str:
    cleaned = " ".join(_field(reason or "").split())[:MAX_REASON]
    return cleaned or NO_REASON


class ChangeLog:
    """Appends compact task entries to `<workspace>/.agent/changelog.log`."""
    def __init__(self, workspace: Workspace, role: str | None = None, node_id: str | None = None,
                 path: Path | None = None, summary_recent: bool = True):
        self.workspace = workspace
        self.role = role
        self.node_id = node_id
        self.summary_recent = summary_recent
        self.path = path if path is not None else workspace.root / ".agent" / "changelog.log"
        self.error: str | None = None
        self._task_id: str | None = None
        self._last_base: str | None = None
        self._dupes = 0
        self._changes: list[tuple[str, str, str]] = []
        self._verifications: list[tuple[str, int]] = []

    # ---- writing ----
    def _append(self, line: str) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with _APPEND_LOCK, open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError as exc:
            self.error = self.error or f"change log not written: {exc.strerror or exc}"

    def pop_error(self) -> str | None:
        """Return the last write error, if any, and clear it."""
        err, self.error = self.error, None
        return err

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    def _rerun_id(self, node_id: str) -> str:
        """Header id for a node: the plain id the first time, `<id>#<n>` on reruns."""
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        prefix = "# task "
        n = sum(1 for ln in lines if ln.startswith(prefix)
                and ln[len(prefix):].partition(" | ")[0].split("#")[0] == node_id)
        return node_id if n == 0 else f"{node_id}#{n}"

    def begin_task(self, request: str, task_id: str | None = None) -> None:
        """Start a task entry and reset the per-task change and verification lists."""
        base = self._now()
        if task_id is None and self.node_id:
            task_id = self.node_id
        if task_id is not None:
            self._task_id = self._rerun_id(task_id)
            self._changes, self._verifications = [], []
            self._append(f"# task {self._task_id} | {' '.join(_field(request).split())[:MAX_REQUEST]}")
            return
        if base == self._last_base:
            self._dupes += 1
            task_id = f"{base}#{self._dupes + 1}"
        else:
            self._last_base, self._dupes, task_id = base, 0, base
        self._task_id = task_id
        self._changes, self._verifications = [], []
        self._append(f"# task {task_id} | {' '.join(_field(request).split())[:MAX_REQUEST]}")

    def record(self, action: str, target: str, reason: str | None) -> None:
        """Log one successful change: action, target path and a one-line reason."""
        if reason:  # a model could echo a key into its reason; the log must never keep one
            reason = secrets.scrub(reason, secrets.secret_values(os.environ, config.resolve_api_key(os.environ)))
        action, target, reason = _field(action), _field(target), _reason(reason)
        self._changes.append((action, target, reason))
        suffix = f" | role={_field(self.role)} | task={_field(self.node_id or '-')}" if self.role else ""
        self._append(f"{self._now()} | {action} | {target} | {reason}{suffix}")

    def record_verification(self, command: str, exit_code: int) -> None:
        """In memory only. The command text never reaches the file."""
        self._verifications.append((command, exit_code))

    def end_task(self, final_text: str | None, outcome: str) -> list[str]:
        """Write the end-of-task summary to the log and return the terminal summary lines."""
        task_id = self._task_id or self._now()
        files: dict[str, str] = {}
        for _, target, reason in self._changes:
            files.pop(target, None)
            files[target] = reason
        shown = list(files.items())[:MAX_FILES]
        header = f"Task {outcome}: {len(self._changes)} change(s)"
        file_lines = [f"  {t}: {r}" for t, r in shown]
        if len(files) > MAX_FILES:
            file_lines.append(f"  +{len(files) - MAX_FILES} more")
        terminal = [header, *file_lines]
        for command, code in self._verifications[-MAX_VERIFY:]:
            cmd = " ".join(command.split())
            terminal.append(f"  verify: {cmd[:80]} -> exit {code}")
        log_lines = [header, *file_lines]
        if self._verifications:
            n = len(self._verifications)
            log_lines.append(f"verify: {n} shell run(s), last exit {self._verifications[-1][1]}")
        for line in log_lines:
            self._append(f"#> {_field(line)}")
        self._append(f"# end {task_id} {_field(outcome)} | {len(self._changes)} changes")
        return terminal

    # ---- reading ----
    def _recent_tasks(self, count: int = 3) -> list[str]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        started: dict[str, str] = {}
        order: list[str] = []
        ended: dict[str, str] = {}
        for line in lines:
            if line.startswith("# task "):
                task_id, _, request = line[len("# task "):].partition(" | ")
                started[task_id] = request
                order.append(task_id)
            elif line.startswith("# end "):
                parts = line[len("# end "):].partition(" | ")[0].split(" ")
                if len(parts) >= 2:
                    ended[parts[0]] = parts[1]
        return [f"{started[t]} ({ended.get(t, 'unfinished')})" for t in order[-count:]]

    def project_summary(self) -> str:
        """Build the short project summary (top-level entries, recent tasks) for a new task."""
        entries = self.workspace.top_entries()
        parts = [f"Workspace: {self.workspace.root.name}",
                 "Top-level: " + (", ".join(entries) if entries else "(empty)")]
        tasks = self._recent_tasks() if self.summary_recent else []
        if tasks:
            parts.append("Recent tasks:\n" + "\n".join(f"- {t}" for t in tasks))
        return "\n".join(parts)[:SUMMARY_CAP]
