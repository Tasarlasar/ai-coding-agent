"""Path scopes: which files a role may write, and the shell-write audit. Pure."""
from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, Sequence

WRITE_TOOLS = ("write_file", "edit_file")
AUDIT_IGNORE_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
                     ".mypy_cache", ".ruff_cache", ".tox", ".agent"}
AUDIT_IGNORE_NAMES = ("*.pyc", ".coverage", ".coverage.*", "*.egg-info",
                      ".DS_Store", "._*", "Thumbs.db", ".Spotlight-V100", ".Trashes")


def _regex(pattern: str) -> re.Pattern:
    """Translate a scope glob to a regex: `*` within a segment, `**` across segments, trailing `/` = prefix."""
    if pattern.endswith("/"):
        pattern += "**"
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def matches(patterns: Iterable[str], rel_path: str) -> bool:
    """True if the POSIX relative path matches any pattern (case-sensitive, normalized)."""
    path = os.path.normpath(rel_path).replace(os.sep, "/")
    if path.startswith("../") or path == "..":
        return False
    return any(_regex(p).match(path) for p in patterns)


def audit_ignored(path: str) -> bool:
    """True for tool by-products and VCS/venv paths the audit must not judge."""
    parts = path.split("/")
    if any(p in AUDIT_IGNORE_DIRS for p in parts):
        return True
    return any(fnmatch.fnmatch(p, pat) for p in parts for pat in AUDIT_IGNORE_NAMES)


@dataclass
class AuditResult:
    """Shell-audit outcome: hard violations and softer warnings, both sorted."""
    violations: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def audit_changes(before: Mapping[str, str], after: Mapping[str, str],
                  allowed: Callable[[str], bool],
                  lenient_added: Callable[[str], bool]) -> AuditResult:
    """Compare two workspace snapshots. Allowed paths are ignored; lenient added paths only warn."""
    res = AuditResult()
    for path in sorted(set(before) | set(after)):
        if before.get(path) == after.get(path) or allowed(path):
            continue
        added = path not in before
        if added and lenient_added(path) and not path.startswith(".factory/"):
            res.warnings.append(path)
        else:
            res.violations.append(path)
    return res


class ScopeChecker:
    """Callable for PermissionGate(scope=...). Only write_file and edit_file are judged."""

    def __init__(self, role: str, patterns: Sequence[str], bus=None, task_id: str | None = None):
        self.role = role
        self.patterns = tuple(patterns)
        self.bus = bus
        self.task_id = task_id

    def __call__(self, tool, rel_path: str, args: dict) -> str | None:
        """Return an error string when the write is out of scope, else None."""
        if tool.name not in WRITE_TOOLS or matches(self.patterns, rel_path):
            return None
        if self.bus is not None:
            try:
                self.bus.publish("scope_violation", role=self.role, task_id=self.task_id,
                                 path=rel_path, tool=tool.name, via="tool")
            except Exception:  # noqa: BLE001
                pass
        allowed = ", ".join(self.patterns) or "(nothing)"
        return f"ERROR: {self.role} may not write {rel_path}; allowed: {allowed}"
