"""SKILL.md discovery and parsing, with three-source precedence.

Scan order (lowest -> highest): builtin (`agent/skills_builtin/`),
global (`config.global_dir()/skills/`), workspace (`<ws>/.agent/skills/`).
Same name: the highest source wins. Front matter is parsed line by line
(no PyYAML); per-file read/parse errors warn and skip the file.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from agent import config as appconfig

log = logging.getLogger(__name__)

NAME_RE = re.compile(r"^[a-z0-9_\-]{1,50}$")
MAX_DESCRIPTION = 500
SOURCES = ("builtin", "global", "workspace")


@dataclass
class Skill:
    """One skill, fully parsed from its SKILL.md."""
    name: str
    description: str
    when_to_use: str
    body: str
    source: str  # "builtin" | "global" | "workspace"
    path: Path


def _builtin_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "skills_builtin"


def _parse_skill_md(path: Path, source: str) -> Skill | None:
    """Parse one SKILL.md; None (with a warning) on any format problem."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        log.warning("skill file %s unreadable: %s; skipped", path, exc)
        return None
    if not text.startswith("---"):
        log.warning("SKILL.md validation failed for '%s': missing front matter; skipped", path)
        return None
    parts = text.split("---", 2)
    if len(parts) < 3:
        log.warning("SKILL.md validation failed for '%s': unterminated front matter; skipped", path)
        return None
    front = parts[1]
    body = parts[2].lstrip("\n")
    fields: dict[str, str] = {}
    for line in front.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    name = fields.get("name", "")
    if not NAME_RE.match(name):
        log.warning("SKILL.md validation failed for '%s': invalid or missing name; skipped", path)
        return None
    description = (fields.get("description", "") or "")[:MAX_DESCRIPTION]
    when_to_use = fields.get("when_to_use", "") or ""
    if not description or not when_to_use:
        log.warning("SKILL.md validation failed for '%s': description and when_to_use are required; skipped", path)
        return None
    return Skill(name=name, description=description, when_to_use=when_to_use,
                 body=body, source=source, path=path)


def _scan(dir_path: Path, source: str) -> list[Skill]:
    """Load every <dir>/<skill-name>/SKILL.md, sorted for stable precedence."""
    if not dir_path.is_dir():
        return []
    out: list[Skill] = []
    for skill_dir in sorted(dir_path.iterdir()):
        if not skill_dir.is_dir():
            continue
        md = skill_dir / "SKILL.md"
        if not md.is_file():
            continue
        skill = _parse_skill_md(md, source)
        if skill is not None:
            out.append(skill)
    return out


def load_skills(workspace: Path) -> list[Skill]:
    """Return every valid skill from the three sources, highest-precedence duplicate kept by the caller."""
    from agent.skills.validator import validate_skill

    merged: dict[str, Skill] = {}
    for source, directory in (
        ("builtin", _builtin_dir()),
        ("global", appconfig.global_dir() / "skills"),
        ("workspace", Path(workspace) / ".agent" / "skills"),
    ):
        for skill in _scan(directory, source):
            problem = validate_skill(skill)
            if problem:
                log.warning("SKILL.md validation failed for '%s': %s; skipped", skill.path, problem)
                continue
            merged[skill.name] = skill  # higher source wins by scan order
    return sorted(merged.values(), key=lambda s: s.name)


def _estimate(text: str) -> int:
    """The chars/4 token heuristic used everywhere else in the agent."""
    return max(0, len(text)) // 4


class SkillRegistry:
    """The loaded skill set for one workspace, plus pinning and the token-capped index."""

    def __init__(self, workspace: Path, body_max_chars: int = 4000) -> None:
        self.workspace = Path(workspace)
        self.body_max_chars = body_max_chars
        self._skills: dict[str, Skill] = {s.name: s for s in load_skills(self.workspace)}
        self._pinned: list[str] = []
        self._activated: set[str] = set()

    # ---- queries ----

    def all(self) -> list[Skill]:
        """Every loaded skill, by name."""
        return sorted(self._skills.values(), key=lambda s: s.name)

    def get(self, name: str) -> Skill | None:
        """Exact, case-sensitive name match (no partial or regex matching)."""
        return self._skills.get(name)

    def body(self, skill: Skill) -> str:
        """The skill body capped at `skill_body_max_chars`, with a truncation note."""
        if len(skill.body) <= self.body_max_chars:
            return skill.body
        return (skill.body[:self.body_max_chars]
                + f"\n\n[skill body truncated at {self.body_max_chars} chars]")

    # ---- pinning / activation ----

    def pin(self, name: str) -> bool:
        """Pin a skill for the session (True iff `get(name)` matched exactly)."""
        if name in self._skills:
            if name not in self._pinned:
                self._pinned.append(name)
            self._activated.add(name)
            return True
        return False

    def unpin(self, name: str) -> None:
        """Remove a session pin (unknown names are a no-op)."""
        if name in self._pinned:
            self._pinned.remove(name)

    def pinned(self) -> list[Skill]:
        """The skills pinned this session, in pin order."""
        return [self._skills[n] for n in self._pinned if n in self._skills]

    def note_activated(self, name: str) -> None:
        """Record a `use_skill` activation for token accounting."""
        if name in self._skills:
            self._activated.add(name)

    # ---- context budget ----

    def index_snippet(self) -> str:
        """The always-included, ~200-token index of every skill."""
        from agent.skills.index import build_index
        return build_index(self.all())

    def skill_tokens_used(self) -> int:
        """Approximate tokens: the index plus activated skill bodies (chars/4)."""
        total = _estimate(self.index_snippet())
        for name in sorted(self._activated):
            skill = self._skills.get(name)
            if skill is not None:
                total += _estimate(self.body(skill))
        return total
