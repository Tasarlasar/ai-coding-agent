"""Workspace file operations for the explorer and editor. Every path goes through Workspace.resolve."""
from __future__ import annotations

import os
import re
import secrets
import shutil
from collections.abc import Callable
from pathlib import Path

from agent.tools import is_agent_dir_path
from agent.workspace import PathEscapeError, Workspace, WorkspaceError

HIDDEN_DEFAULT = {".git", ".venv", "node_modules", "__pycache__"}
READ_ONLY_TOP = {".factory", ".agent"}
BINARY_SNIFF = 8192
MAX_PATH_CHARS = 1024
MAX_WATCH_DIRS = 50
MAX_CHANGED = 500
_DRIVE = re.compile(r"^[A-Za-z]:")
LANGUAGES = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".jsx": "javascript", ".json": "json", ".md": "markdown", ".html": "html", ".css": "css",
    ".yml": "yaml", ".yaml": "yaml", ".toml": "ini", ".sh": "shell", ".c": "c", ".h": "c",
    ".cpp": "cpp", ".java": "java", ".go": "go", ".rs": "rust", ".rb": "ruby", ".sql": "sql",
    ".xml": "xml", ".txt": "plaintext", ".ini": "ini", ".cfg": "ini",
}


class FileError(Exception):
    """A file API failure with an HTTP status and a short code."""

    def __init__(self, status: int, code: str, message: str, **extra) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


def language_of(name: str) -> str:
    """Monaco language id for a file name."""
    return LANGUAGES.get(Path(name).suffix.lower(), "plaintext")


def etag_of(st: os.stat_result) -> str:
    """Change token derived from mtime and size."""
    return f"{st.st_mtime_ns}-{st.st_size}"


class FileService:
    """Explorer and editor operations confined to one workspace."""

    def __init__(self, workspace: Workspace, max_open: int = 2_000_000, max_save: int = 5_000_000,
                 on_user_change: Callable[[str], None] | None = None) -> None:
        self.workspace = workspace
        self.max_open, self.max_save = max_open, max_save
        self.on_user_change = on_user_change
        self._token = 0
        self._sigs: dict[str, object] = {}
        self._changed: dict[str, int] = {}

    # ---- path helpers ----
    def _check(self, rel: object) -> str:
        if not isinstance(rel, str) or not rel or len(rel) > MAX_PATH_CHARS:
            raise FileError(400, "invalid_path", "path must be a string of 1 to 1024 characters")
        if "\0" in rel:
            raise FileError(400, "invalid_path", "path contains a NUL character")
        if rel.startswith(("/", "\\")) or _DRIVE.match(rel):
            raise FileError(400, "invalid_path", "path must be relative to the workspace")
        return rel

    def _resolve(self, rel: object) -> Path:
        try:
            return self.workspace.resolve(self._check(rel))
        except PathEscapeError:
            raise FileError(403, "path_escape", "path is outside the workspace") from None

    def _lexical(self, rel: object) -> Path:
        """Resolve the parent directory and keep the last name as is (so a symlink is not followed)."""
        rel = self._check(rel)
        parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
        if not parts:
            raise FileError(403, "read_only", "the workspace root cannot be changed")
        if parts[-1] == "..":
            raise FileError(403, "path_escape", "path is outside the workspace")
        parent = self._resolve("/".join(parts[:-1]) or ".")
        return parent / parts[-1]

    def rel(self, path: Path) -> str:
        """Workspace-relative POSIX path of a resolved path (lexical, no symlink following)."""
        try:
            return path.relative_to(self.workspace.root).as_posix()
        except ValueError:
            return self.workspace.rel(path)

    def _read_only(self, path: Path) -> bool:
        rel = self.rel(path)
        top = rel.split("/", 1)[0]
        return top in READ_ONLY_TOP or is_agent_dir_path(self.workspace.root, path)

    def _writable(self, path: Path) -> None:
        if self._read_only(path):
            raise FileError(403, "read_only", "this location is reserved for the agent runtime")

    def _touched(self, *paths: Path) -> None:
        if self.on_user_change is not None:
            for p in paths:
                self.on_user_change(self.rel(p))

    # ---- operations ----
    def tree(self, rel: str = ".", hidden: bool = False) -> dict:
        """List one directory: dirs first, then names, case-insensitive."""
        real = self._resolve(rel)
        if not real.exists():
            raise FileError(404, "not_found", "no such directory")
        if not real.is_dir():
            raise FileError(400, "not_a_directory", "not a directory")
        entries: list[dict] = []
        try:
            with os.scandir(real) as it:
                for e in it:
                    if not hidden and e.name in HIDDEN_DEFAULT:
                        continue
                    is_link = e.is_symlink()
                    is_dir = (not is_link) and e.is_dir(follow_symlinks=False)
                    try:
                        size = e.stat(follow_symlinks=False).st_size
                    except OSError:
                        size = 0
                    child = real / e.name
                    entries.append({"name": e.name, "type": "symlink" if is_link else ("dir" if is_dir else "file"),
                                    "size": size, "readonly": self._read_only(child)})
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not list directory") from None
        entries.sort(key=lambda x: (x["type"] != "dir", x["name"].casefold()))
        return {"path": self.workspace.rel(real), "entries": entries}

    def changed(self, since: int, dirs: list[str]) -> dict:
        """Poll expanded directories: returns the change token and the dirs that changed after `since`."""
        if len(dirs) > MAX_WATCH_DIRS:
            raise FileError(400, "invalid", f"at most {MAX_WATCH_DIRS} directories can be watched")
        for rel in dirs:
            real = self._resolve(rel)
            key = self.workspace.rel(real)
            sig: object = None
            try:
                with os.scandir(real) as it:
                    sig = hash(tuple(sorted((e.name, e.is_dir(follow_symlinks=False)) for e in it))), real.stat().st_mtime_ns
            except OSError:
                sig = None   # missing or unreadable: reported as changed once, then stable
            if key in self._sigs and self._sigs[key] != sig:
                self._token += 1
                self._changed[key] = self._token
                while len(self._changed) > MAX_CHANGED:
                    self._changed.pop(next(iter(self._changed)))
            self._sigs[key] = sig
        wanted = {self.workspace.rel(self._resolve(d)) for d in dirs}
        out = [d for d in wanted if self._changed.get(d, 0) > since]
        return {"token": self._token, "changed": sorted(out)}
    def read(self, rel: str) -> dict:
        """Return a text file with its etag, or a 404/413/415 FileError."""
        real = self._resolve(rel)
        if not real.is_file():
            raise FileError(404, "not_found", "no such file")
        st = real.stat()
        if st.st_size > self.max_open:
            raise FileError(413, "too_large", f"file is {st.st_size} bytes; the editor opens up to {self.max_open}")
        try:
            data = real.read_bytes()
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not read file") from None
        if b"\0" in data[:BINARY_SNIFF]:
            raise FileError(415, "binary", "binary files cannot be opened in the editor")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise FileError(415, "binary", "the file is not valid UTF-8") from None
        return {"path": self.rel(real), "content": text, "etag": etag_of(st), "size": st.st_size,
                "language": language_of(real.name), "readonly": self._read_only(real)}

    def save(self, rel: object, content: object, if_match: str | None = None) -> dict:
        """Atomically save text. A stale `if_match` gives a 409 with the current etag."""
        if not isinstance(content, str):
            raise FileError(400, "invalid", "content must be a string")
        real = self._resolve(rel)
        self._writable(real)
        data = content.encode("utf-8")
        if len(data) > self.max_save:
            raise FileError(413, "too_large", "content is too large")
        if real.is_dir():
            raise FileError(400, "is_directory", "path is a directory")
        if real.exists() and if_match is not None:
            current = etag_of(real.stat())
            if current != if_match:
                raise FileError(409, "conflict", "the file changed on disk", current_etag=current)
        try:
            real.parent.mkdir(parents=True, exist_ok=True)
            self.write_atomic(real, data)
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not write file") from None
        self._touched(real)
        st = real.stat()
        return {"etag": etag_of(st), "size": st.st_size}

    @staticmethod
    def write_atomic(real: Path, data: bytes) -> None:
        """Write bytes to a temp file in the same directory, fsync, then replace."""
        tmp = real.with_name(f"{real.name}.{secrets.token_hex(4)}.tmp")
        mode = None
        try:
            mode = real.stat().st_mode & 0o7777
        except OSError:
            pass
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if mode is not None:
                os.chmod(tmp, mode)
            os.replace(tmp, real)
        finally:
            if tmp.exists():
                tmp.unlink()

    def create(self, rel: object, kind: object) -> dict:
        """Create an empty file or a directory."""
        if kind not in ("file", "dir"):
            raise FileError(400, "invalid", "kind must be file or dir")
        target = self._lexical(rel)
        self._writable(target)
        if os.path.lexists(target):
            raise FileError(409, "exists", "something with this name already exists")
        try:
            if kind == "dir":
                target.mkdir(parents=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not create") from None
        self._touched(target)
        return {"path": self.rel(target), "kind": kind}

    def rename(self, src: object, dst: object) -> dict:
        """Rename or move inside the workspace."""
        a, b = self._lexical(src), self._lexical(dst)
        self._writable(a)
        self._writable(b)
        if not os.path.lexists(a):
            raise FileError(404, "not_found", "no such file or directory")
        if os.path.lexists(b):
            raise FileError(409, "exists", "the destination already exists")
        if b == a or a in b.parents:
            raise FileError(400, "invalid", "a folder cannot be moved into itself")
        try:
            b.parent.mkdir(parents=True, exist_ok=True)
            os.rename(a, b)
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not rename") from None
        self._touched(a, b)
        return {"path": self.rel(b)}

    def delete(self, rel: object) -> dict:
        """Delete a file, a symlink (never its target) or a directory tree."""
        target = self._lexical(rel)
        self._writable(target)
        if not os.path.lexists(target):
            raise FileError(404, "not_found", "no such file or directory")
        try:
            if target.is_symlink() or target.is_file():
                target.unlink()
            else:
                shutil.rmtree(target)
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not delete") from None
        self._touched(target)
        return {"path": self.rel(target)}


__all__ = ["FileError", "FileService", "WorkspaceError", "etag_of", "language_of"]
