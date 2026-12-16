"""Pure diff-hunk logic: compute changed regions and apply per-hunk accept/reject decisions."""
from __future__ import annotations

import difflib
from collections.abc import Collection
from dataclasses import dataclass


@dataclass(frozen=True)
class Hunk:
    """One changed region between two texts. Line offsets are 0-based; line endings are kept."""
    index: int
    before_start: int
    after_start: int
    before_lines: tuple[str, ...]
    after_lines: tuple[str, ...]

    def to_json(self) -> dict:
        """JSON form for the API."""
        return {"index": self.index, "before_start": self.before_start, "after_start": self.after_start,
                "before_lines": list(self.before_lines), "after_lines": list(self.after_lines)}


def _lines(text: str) -> list[str]:
    return text.splitlines(keepends=True)


def compute_hunks(before: str, after: str) -> list[Hunk]:
    """Return one Hunk per non-equal opcode, in order."""
    a, b = _lines(before), _lines(after)
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    hunks: list[Hunk] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            hunks.append(Hunk(len(hunks), i1, j1, tuple(a[i1:i2]), tuple(b[j1:j2])))
    return hunks


def apply_decisions(before: str, after: str, rejected: Collection[int]) -> str:
    """Rebuild the text: rejected hunks keep their `before` lines, all others take `after`."""
    a, b = _lines(before), _lines(after)
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    out: list[str] = []
    index = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            out.extend(a[i1:i2])
        else:
            out.extend(a[i1:i2] if index in rejected else b[j1:j2])
            index += 1
    return "".join(out)
