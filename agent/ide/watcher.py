"""Polling file watcher: reports which watched paths changed since the last scan."""
from __future__ import annotations

import os

from agent.workspace import Workspace, WorkspaceError


class Watcher:
    """Stat-based signatures for a small set of directories and files named by the client."""

    MAX_PATHS = 50

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self._paths: list[str] = []
        self._sigs: dict[str, object] = {}

    def set_paths(self, paths: list[str]) -> None:
        """Replace the watched set (workspace-relative; invalid or escaping paths are dropped)."""
        clean: list[str] = []
        for p in paths[: self.MAX_PATHS]:
            try:
                self.workspace.resolve(p)
            except WorkspaceError:
                continue
            clean.append(p)
        self._paths = clean
        self._sigs = {p: self._signature(p) for p in clean}

    def _signature(self, rel: str) -> object:
        try:
            real = self.workspace.resolve(rel)
            st = real.stat()
        except (WorkspaceError, OSError):
            return None
        if real.is_dir():
            try:
                with os.scandir(real) as it:
                    return tuple(sorted((e.name, e.stat(follow_symlinks=False).st_mtime_ns,
                                         e.stat(follow_symlinks=False).st_size) for e in it))
            except OSError:
                return None
        return (st.st_mtime_ns, st.st_size)

    def scan(self) -> list[str]:
        """Return the watched paths whose signature changed since the previous scan."""
        changed = []
        for p in self._paths:
            sig = self._signature(p)
            if sig != self._sigs.get(p):
                changed.append(p)
                self._sigs[p] = sig
        return changed
