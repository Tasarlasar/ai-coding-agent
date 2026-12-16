"""Local git for the Source Control view and a Python syntax checker for the Problems panel.
Every git call is an argument list run without a shell, with cwd locked to the workspace root, a timeout
and no network operation (no push, pull, fetch, clone). Paths are validated workspace-relative and come after `--`."""
from __future__ import annotations

import ast
import os
import posixpath
import shutil
import subprocess
import warnings

from agent.ide.files import FileError, language_of
from agent.workspace import PathEscapeError, Workspace

TIMEOUT_S = 10
MAX_OUTPUT = 4_000_000
MAX_TEXT = 2_000_000
MAX_PATHS = 500
MAX_FILES = 5000
MAX_MESSAGE = 5000
MAX_CHECK_BYTES = 1_000_000
PROTECTED_TOP = (".git", ".factory", ".agent")
_STRIP_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR", "GIT_NAMESPACE",
              "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PAGER", "GIT_EXTERNAL_DIFF", "GIT_ASKPASS", "GIT_SSH_COMMAND")
class GitService:
    """Git operations confined to one workspace."""
    def __init__(self, ws: Workspace) -> None:
        self.ws = ws
        self.exe = shutil.which("git")
    # ---- plumbing ----
    def _env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}
        env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_LITERAL_PATHSPECS": "1", "LC_ALL": "C", "GIT_PAGER": "cat"})
        return env
    def run(self, args: list[str], timeout: float = TIMEOUT_S) -> subprocess.CompletedProcess:
        """Run `git <args>` (list only, no shell). Raises FileError on a missing git, a bad argument or a timeout."""
        if self.exe is None:
            raise FileError(503, "git_missing", "git is not installed or not on PATH")
        if any(not isinstance(a, str) or "\0" in a for a in args):
            raise FileError(400, "invalid", "invalid argument")
        try:
            res = subprocess.run([self.exe, "-c", "core.quotepath=false", *args], cwd=str(self.ws.root), shell=False, env=self._env(),
                                 capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, check=False)
        except subprocess.TimeoutExpired:
            raise FileError(504, "git_timeout", "git took too long") from None
        except OSError:
            raise FileError(503, "git_missing", "git could not be started") from None
        if len(res.stdout) > MAX_OUTPUT:
            raise FileError(413, "git_failed", "git output is too large")
        return res
    @staticmethod
    def _fail(res: subprocess.CompletedProcess, status: int = 500) -> FileError:
        line = (res.stderr.decode("utf-8", "replace").strip().splitlines() or ["git command failed"])[0][:300]
        return FileError(status, "git_failed", line)
    def _check_ok(self, args: list[str]) -> subprocess.CompletedProcess:
        res = self.run(args)
        if res.returncode != 0:
            raise self._fail(res)
        return res
    def is_repo(self) -> bool:
        """True when the workspace root is itself the top level of a repository."""
        if self.exe is None:
            return False
        res = self.run(["rev-parse", "--show-toplevel"])
        return res.returncode == 0 and os.path.realpath(res.stdout.decode("utf-8", "replace").strip()) == str(self.ws.root)
    def _need_repo(self) -> None:
        if not self.is_repo():
            raise FileError(409, "not_a_repo", "The folder is not a git repository")
    def _has_head(self) -> bool:
        return self.run(["rev-parse", "--verify", "-q", "HEAD"]).returncode == 0
    def clean_paths(self, paths: object, protect: tuple[str, ...] = (".git",)) -> list[str]:
        """Validate a list of workspace-relative paths; returns normalized POSIX paths."""
        if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_PATHS:
            raise FileError(400, "invalid", f"paths must be a list of 1 to {MAX_PATHS} entries")
        return [self.clean_path(p, protect) for p in paths]
    def clean_path(self, p: object, protect: tuple[str, ...] = (".git",)) -> str:
        if not isinstance(p, str) or not p or "\0" in p or len(p) > 4096:
            raise FileError(400, "invalid", "invalid path")
        norm = posixpath.normpath(p.replace("\\", "/"))
        if norm in (".", "") or norm == ".." or norm.startswith(("/", "../")) or (len(norm) > 1 and norm[1] == ":"):
            raise FileError(400, "invalid", f"path must be inside the workspace: {p[:100]}")
        if norm.split("/")[0] in protect:
            raise FileError(403, "protected", f"this path is protected: {norm.split('/')[0]}")
        try:
            self.ws.resolve(norm)
        except PathEscapeError:
            raise FileError(400, "invalid", f"path must be inside the workspace: {p[:100]}") from None
        return norm
    # ---- read ----
    def branch(self) -> dict:
        self._need_repo()
        sym = self.run(["symbolic-ref", "--short", "-q", "HEAD"])
        name, detached = sym.stdout.decode("utf-8", "replace").strip(), False
        if sym.returncode != 0 or not name:
            sha = self.run(["rev-parse", "--short", "HEAD"])
            name, detached = sha.stdout.decode("utf-8", "replace").strip() or "HEAD", True
        refs = self.run(["for-each-ref", "--format=%(refname:short)", "refs/heads"])
        branches = [b for b in refs.stdout.decode("utf-8", "replace").splitlines() if b]
        return {"branch": name, "detached": detached, "branches": branches}
    def status(self) -> dict:
        if self.exe is None:
            return {"git": False, "repo": False, "branch": None, "files": []}
        if not self.is_repo():
            return {"git": True, "repo": False, "branch": None, "files": []}
        res = self._check_ok(["status", "--porcelain=v1", "-z", "--untracked-files=all"])
        parts = res.stdout.decode("utf-8", "replace").split("\0")
        files: list[dict] = []
        i, truncated = 0, False
        while i < len(parts) and parts[i]:
            entry = parts[i]
            x, y, path = entry[0], entry[1], entry[3:]
            i += 1
            if x in "RC":
                i += 1   # the original name of a rename or copy follows
            if len(files) >= MAX_FILES:
                truncated = True
                continue
            files.append({"path": path, "index": x.strip(), "worktree": y.strip(), "untracked": x == "?", "conflict": "U" in (x, y) or (x == y and x in "AD")})
        info = self.branch()
        return {"git": True, "repo": True, "branch": info["branch"], "detached": info["detached"], "files": files, "truncated": truncated}
    def _show(self, spec: str) -> tuple[str | None, bool]:
        """Text of a blob (`HEAD:path` or `:path`): (text, binary). Missing blob gives (None, False)."""
        res = self.run(["show", spec])
        if res.returncode != 0:
            return None, False
        data = res.stdout
        if b"\0" in data[:8000]:
            return None, True
        if len(data) > MAX_TEXT:
            raise FileError(413, "too_large", "file is too large to compare")
        return data.decode("utf-8", "replace"), False
    def diff(self, path: object, staged: bool = False) -> dict:
        """The HEAD text and the working (or, when `staged`, the index) text of one file."""
        self._need_repo()
        rel = self.clean_path(path)
        has_head = self._has_head()
        original, bin_a = self._show(f"HEAD:{rel}") if has_head else (None, False)
        if staged:
            modified, bin_b = self._show(f":{rel}")
        else:
            modified, bin_b = None, False
            try:
                real = self.ws.resolve(rel)
                if real.is_file():
                    if real.stat().st_size > MAX_TEXT:
                        raise FileError(413, "too_large", "file is too large to compare")
                    data = real.read_bytes()
                    if b"\0" in data[:8000]:
                        bin_b = True
                    else:
                        modified = data.decode("utf-8", "replace")
            except (PathEscapeError, OSError):
                modified = None
        if bin_a or bin_b:
            return {"path": rel, "binary": True, "original": "", "modified": "", "language": "plaintext"}
        return {"path": rel, "binary": False, "original": original or "", "modified": modified or "", "new": original is None,
                "deleted": modified is None, "language": language_of(rel.rsplit("/", 1)[-1])}
    # ---- write ----
    def stage(self, paths: object) -> dict:
        self._need_repo()
        self._check_ok(["add", "--", *self.clean_paths(paths)])
        return {"ok": True}
    def unstage(self, paths: object) -> dict:
        self._need_repo()
        rels = self.clean_paths(paths)
        if self._has_head():
            self._check_ok(["restore", "--staged", "--", *rels])
        else:
            self._check_ok(["rm", "--cached", "-r", "-q", "--ignore-unmatch", "--", *rels])
        return {"ok": True}
    def commit(self, message: object) -> dict:
        self._need_repo()
        if not isinstance(message, str) or not message.strip():
            raise FileError(400, "invalid", "a commit message is required")
        if len(message) > MAX_MESSAGE:
            raise FileError(400, "invalid", f"the commit message is longer than {MAX_MESSAGE} characters")
        if "\0" in message:
            raise FileError(400, "invalid", "invalid commit message")
        if not any(f["index"] and not f["untracked"] for f in self.status()["files"]):
            raise FileError(409, "nothing_to_commit", "There are no staged changes to commit")
        res = self.run(["commit", "-m", message], timeout=60)
        if res.returncode != 0:
            err = (res.stderr + res.stdout).decode("utf-8", "replace")
            if "tell me who you are" in err or "identity unknown" in err.lower() or "empty ident" in err:
                raise FileError(409, "no_identity", "Git has no author identity. Set user.name and user.email (git config) and try again.")
            raise FileError(409, "git_failed", (err.strip().splitlines() or ["commit failed"])[0][:300])
        sha = self.run(["rev-parse", "--short", "HEAD"]).stdout.decode("utf-8", "replace").strip()
        return {"ok": True, "commit": sha}
    def discard(self, paths: object, confirm: object) -> dict:
        """Throw away working tree changes. Needs the explicit `confirm: true` the client sends after its dialog."""
        if confirm is not True:
            raise FileError(400, "confirm_required", "discarding changes needs confirm: true")
        self._need_repo()
        rels = self.clean_paths(paths, PROTECTED_TOP)
        untracked = {f["path"] for f in self.status()["files"] if f["untracked"]}
        tracked = [p for p in rels if p not in untracked]
        fresh = [p for p in rels if p in untracked]
        if tracked:
            self._check_ok(["restore", "--", *tracked])
        if fresh:
            self._check_ok(["clean", "-f", "-q", "--", *fresh])
        return {"ok": True}
def check_python(text: object) -> dict:
    """Syntax check only: parse to an AST, never execute. Returns problems shaped for Monaco markers."""
    if not isinstance(text, str):
        raise FileError(400, "invalid", "text must be a string")
    if len(text.encode("utf-8", "replace")) > MAX_CHECK_BYTES:
        raise FileError(413, "too_large", "file is too large to check")
    problems: list[dict] = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            compile(text, "<editor>", "exec", flags=ast.PyCF_ONLY_AST, dont_inherit=True)
        except SyntaxError as e:
            line = max(1, e.lineno or 1)
            col = max(1, e.offset or 1)
            problems.append({"line": line, "col": col, "endLine": max(line, e.end_lineno or line), "endCol": max(col + 1, e.end_offset or col + 1),
                             "message": (e.msg or "invalid syntax")[:300], "severity": "error", "source": "python"})
        except (ValueError, RecursionError, MemoryError) as e:
            problems.append({"line": 1, "col": 1, "endLine": 1, "endCol": 2, "message": str(e)[:300] or "cannot parse", "severity": "error", "source": "python"})
    for w in caught:
        if issubclass(w.category, SyntaxWarning):
            line = max(1, getattr(w, "lineno", 1) or 1)
            problems.append({"line": line, "col": 1, "endLine": line, "endCol": 2, "message": str(w.message)[:300], "severity": "warning", "source": "python"})
    return {"problems": problems}
