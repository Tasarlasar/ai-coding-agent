"""The always-included, token-capped skill index (~200 tokens)."""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

INDEX_TOKEN_CAP = 200  # ~800 characters at the chars/4 estimate


def build_index_line(skill) -> str:
    """One index line: name, when to use, description."""
    return f"- {skill.name}: {skill.when_to_use} ({skill.description})".rstrip()


def build_index(skills, cap: int = INDEX_TOKEN_CAP) -> str:
    """The index snippet appended to the system prompt, capped at ~`cap` tokens."""
    budget_chars = cap * 4
    lines: list[str] = ["Available skills (invoke with the use_skill tool):"]
    used = len(lines[0])
    dropped = 0
    for skill in skills:
        line = build_index_line(skill)
        if used + len(line) + 1 > budget_chars:
            dropped += 1
            continue
        lines.append(line)
        used += len(line) + 1
    if dropped:
        lines.append(f"({dropped} more skill(s) omitted from this index)")
    return "\n".join(lines)
