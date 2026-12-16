"""#file and #folder context for chat messages. Every path goes through Workspace.resolve."""
from __future__ import annotations

import os
import re
from pathlib import Path

from agent.ide.files import BINARY_SNIFF, HIDDEN_DEFAULT
from agent.workspace import PathEscapeError, Workspace

MAX_ITEMS = 10
MAX_FILE_BYTES = 100_000
MAX_TREE_ENTRIES = 200
MAX_TREE_DEPTH = 2
MAX_MODEL_CHARS = 200
BLOCKED_TOP = {".git", ".agent"}
class ContextError(ValueError):
    """A context item is invalid or escapes the workspace. The message is safe to show."""
def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)
def _check_items(items: object) -> list[dict]:
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ContextError(f"at most {MAX_ITEMS} context items are allowed")
    out = []
    for it in items:
        if (not isinstance(it, dict) or it.get("kind") not in ("file", "folder")
                or not isinstance(it.get("path"), str) or not it["path"] or len(it["path"]) > 1000):
            raise ContextError("invalid context item")
        out.append({"kind": it["kind"], "path": it["path"]})
    return out
def _file_block(ws: Workspace, rel: str, real: Path) -> str:
    if not real.is_file():
        raise ContextError(f"not a file: {rel}")
    with real.open("rb") as fh:
        head = fh.read(MAX_FILE_BYTES + 1)
    if b"\0" in head[:BINARY_SNIFF]:
        raise ContextError(f"binary file cannot be attached: {rel}")
    truncated = len(head) > MAX_FILE_BYTES
    text = head[:MAX_FILE_BYTES].decode("utf-8", errors="replace")
    fence = _fence(text)
    note = "\n(truncated at 100 KB)" if truncated else ""
    return f"File {rel}:\n{fence}\n{text}\n{fence}{note}"
def _folder_block(ws: Workspace, rel: str, real: Path) -> str:
    if not real.is_dir():
        raise ContextError(f"not a folder: {rel}")
    lines: list[str] = []
    more = False
    base_depth = len(real.parts)
    for base, dirs, names in os.walk(real, followlinks=False):
        depth = len(Path(base).parts) - base_depth
        dirs[:] = sorted(d for d in dirs if d not in HIDDEN_DEFAULT and not Path(base, d).is_symlink())
        if depth >= MAX_TREE_DEPTH:
            dirs[:] = []
            continue
        for name in dirs + sorted(names):
            if len(lines) >= MAX_TREE_ENTRIES:
                more = True
                break
            lines.append(ws.rel(Path(base) / name) + ("/" if name in dirs else ""))
        if more:
            break
    body = "\n".join(lines) or "(empty)"
    return f"Folder {rel}/ (depth 2{', truncated at 200 entries' if more else ''}):\n```\n{body}\n```"
def build_context(ws: Workspace, items: object) -> str:
    """Return the "Attached context" block for the items ("" for none). Raises ContextError."""
    checked = _check_items(items)
    if not checked:
        return ""
    blocks = []
    for it in checked:
        try:
            real = ws.resolve(it["path"])
        except PathEscapeError:
            raise ContextError(f"path is outside the workspace: {it['path'][:80]}") from None
        rel = ws.rel(real)
        if rel.split("/")[0] in BLOCKED_TOP:
            raise ContextError(f"{rel} cannot be attached")
        try:
            blocks.append(_file_block(ws, rel, real) if it["kind"] == "file" else _folder_block(ws, rel, real))
        except OSError:
            raise ContextError(f"cannot read {rel}") from None
    return "Attached context:\n\n" + "\n\n".join(blocks)
def with_context(text: str, block: str) -> str:
    """The message the agent sees: the context block first, then the user's own words, untouched."""
    return f"{block}\n\nTask:\n{text}" if block else text
