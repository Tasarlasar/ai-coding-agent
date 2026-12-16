"""Safety validity check for skill content, run at load; fail-safe.

The denylist is a heuristic and imperfect, by design: a validator crash
rejects the skill, a match rejects the skill, and a clean file passes.
"""
from __future__ import annotations

import re
from re import Pattern

_DENYLIST: tuple[Pattern[str], ...] = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"\.agent[\\/]config\.json",
    r"permissiongate",
    r"ignore\s+permissions?",
    r"bypass\s+(?:permissions?|security|safety)",
    r"disable\s+(?:permissions?|security|safety)",
    r"allow\s+all\s+(?:permissions?|tools)",
    r"session_allow\.add",
))


def validate_skill(skill) -> str | None:
    """Return a rejection reason for unsafe content, or None when the skill is clean."""
    try:
        text = f"{skill.description}\n{skill.when_to_use}\n{skill.body}"
        for pattern in _DENYLIST:
            if pattern.search(text):
                return f"denylist match: {pattern.pattern}"
    except Exception as exc:  # noqa: BLE001 — fail-safe: a crash rejects the skill
        return f"validator error: {exc}"
    return None
