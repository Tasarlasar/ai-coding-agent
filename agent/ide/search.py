"""Find in files and the quick open file index. Read-only, confined to the workspace."""
from __future__ import annotations

import fnmatch
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path

from agent.ide.files import BINARY_SNIFF, HIDDEN_DEFAULT, FileError
from agent.workspace import Workspace

MAX_QUERY = 500
MAX_FILE_BYTES = 1_000_000
DEFAULT_RESULTS = 500
MAX_RESULTS = 2000
MAX_FILES_SCANNED = 20_000
MAX_LIST = 20_000
MAX_LINE_SCAN = 2000     # characters of one line that are searched (bounds regex backtracking)
PREVIEW_CHARS = 240
DEADLINE_S = 2.0
MAX_GLOBS = 20


def walk_files(ws: Workspace) -> Iterator[tuple[str, Path]]:
    """Yield (relative posix path, real path) for regular files. Symlinked directories are not entered,
    and symlinked files are only yielded when they resolve inside the workspace."""
    root = ws.root
    for base, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in HIDDEN_DEFAULT)
        for name in sorted(names):
            full = Path(base) / name
            try:
                if full.is_symlink():
                    real = Path(os.path.realpath(full))
                    if real != root and root not in real.parents:
                        continue
                if not full.is_file():
                    continue
            except OSError:
                continue
            yield full.relative_to(root).as_posix(), full


def list_files(ws: Workspace, limit: int = MAX_LIST) -> dict:
    """Relative paths of workspace files for quick open (capped)."""
    out: list[str] = []
    truncated = False
    for rel, _ in walk_files(ws):
        if len(out) >= limit:
            truncated = True
            break
        out.append(rel)
    return {"files": out, "truncated": truncated}


def _globs(raw: str | None) -> list[str]:
    parts = [p.strip().replace("\\", "/") for p in (raw or "").split(",") if p.strip()]
    if len(parts) > MAX_GLOBS or any(len(p) > 200 for p in parts):
        raise FileError(400, "invalid", "too many or too long file patterns")
    return parts


def _glob_hit(rel: str, patterns: list[str]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    for pat in patterns:
        pat = pat.rstrip("/")
        if fnmatch.fnmatchcase(rel, pat) or fnmatch.fnmatchcase(name, pat) or fnmatch.fnmatchcase(rel, pat + "/*") \
                or fnmatch.fnmatchcase(rel, "*/" + pat + "/*") or rel.startswith(pat + "/"):
            return True
    return False


def compile_query(q: str, regex: bool, case: bool, word: bool) -> re.Pattern:
    """Build the pattern. Raises FileError(400) for an empty, oversized or invalid query."""
    if not isinstance(q, str) or not q:
        raise FileError(400, "invalid", "query is empty")
    if len(q) > MAX_QUERY:
        raise FileError(400, "invalid", f"query is longer than {MAX_QUERY} characters")
    body = q if regex else re.escape(q)
    if word:
        body = rf"\b(?:{body})\b"
    try:
        return re.compile(body, 0 if case else re.IGNORECASE)
    except re.error as exc:
        raise FileError(400, "invalid_regex", f"invalid regular expression: {exc}") from None


def _is_binary(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return b"\0" in fh.read(BINARY_SNIFF)
    except OSError:
        return True


def search(ws: Workspace, q: str, regex: bool = False, case: bool = False, word: bool = False,
           include: str | None = None, exclude: str | None = None, max_results: int = DEFAULT_RESULTS,
           deadline_s: float = DEADLINE_S) -> dict:
    """Search text files. Result: {results: [{path, matches: [{line, col, len, text, ts}]}], total, truncated, files}.
    `line` is 1-based, `col` 0-based in the original line, `text` is a preview starting at offset `ts`."""
    pat = compile_query(q, regex, case, word)
    inc, exc = _globs(include), _globs(exclude)
    max_results = max(1, min(int(max_results), MAX_RESULTS))
    end = time.monotonic() + deadline_s
    results: list[dict] = []
    total = 0
    scanned = 0
    truncated = False
    for rel, full in walk_files(ws):
        if (inc and not _glob_hit(rel, inc)) or (exc and _glob_hit(rel, exc)):
            continue
        if scanned >= MAX_FILES_SCANNED or time.monotonic() > end:
            truncated = True
            break
        try:
            if full.stat().st_size > MAX_FILE_BYTES or _is_binary(full):
                continue
            text = full.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        scanned += 1
        matches: list[dict] = []
        for n, line in enumerate(text.splitlines(), 1):
            scan = line[:MAX_LINE_SCAN]
            for m in pat.finditer(scan):
                if m.end() == m.start():
                    continue
                if total >= max_results:
                    truncated = True
                    break
                ts = max(0, m.start() - 40)
                matches.append({"line": n, "col": m.start(), "len": m.end() - m.start(),
                                "text": scan[ts:ts + PREVIEW_CHARS], "ts": ts})
                total += 1
            if truncated:
                break
            if time.monotonic() > end:
                truncated = True
                break
        if matches:
            results.append({"path": rel, "matches": matches})
        if truncated:
            break
    return {"results": results, "total": total, "truncated": truncated, "files": scanned}
