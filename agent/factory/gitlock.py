"""One lock around git add/commit so parallel agents never corrupt the repository."""
from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path
from typing import Sequence

from agent import secrets
from agent.workspace import Workspace, WorkspaceError


class GitGuard:
    """Serializes commits made on behalf of agents. Only touches the workspace's own repository."""

    def __init__(self, root: Path, enabled: bool = True, bus=None) -> None:
        self.root = Path(root)
        self.enabled = enabled
        self.bus = bus
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not secrets.secret_name(k)}
        env["GIT_TERMINAL_PROMPT"] = "0"
        return env

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.root, env=self._env(), capture_output=True,
                              text=True, timeout=30, stdin=subprocess.DEVNULL)

    def is_own_repo(self) -> bool:
        """True only if the repository top level is exactly the workspace root."""
        try:
            res = self._git("rev-parse", "--show-toplevel")
        except (OSError, subprocess.SubprocessError):
            return False
        return res.returncode == 0 and os.path.realpath(res.stdout.strip()) == os.path.realpath(self.root)

    def _warn(self, message: str) -> None:
        if self.bus is not None:
            self.bus.publish("warning", message=message)

    def commit(self, paths: Sequence[str], message: str, role: str) -> str | None:
        """Commit the paths under the lock. Returns the commit hash, or None (a warning is emitted)."""
        if not self.enabled:
            return None
        ws = Workspace(Path(os.path.realpath(self.root)))
        try:
            rels = [ws.rel(ws.resolve(p)) for p in paths]
        except WorkspaceError:
            self._warn("git commit skipped: path outside workspace")
            return None
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                if not self.is_own_repo():
                    self._warn("git commit skipped: workspace is not its own git repository")
                    return None
                ident = []
                if not self._git("config", "user.email").stdout.strip():
                    ident = ["-c", "user.name=agent-factory", "-c", "user.email=factory@localhost"]
                add = self._git("add", "--", *rels)
                if add.returncode != 0:
                    self._warn("git add failed")
                    return None
                res = self._git(*ident, "commit", "-m", f"{role}: {message}"[:200], "--only", "--", *rels)
                if res.returncode != 0:
                    self._warn("git commit produced nothing")
                    return None
                return self._git("rev-parse", "HEAD").stdout.strip() or None
            except (OSError, subprocess.SubprocessError):
                self._warn("git commit failed")
                return None
            finally:
                self.active -= 1
