"""msh-010: the token-capped skill index and token accounting."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.skills import SkillRegistry, build_index, build_index_line
from agent.skills.loader import Skill


def skill(name, when, desc, body="body"):
    return Skill(name=name, description=desc, when_to_use=when, body=body,
                 source="builtin", path=Path(f"/tmp/{name}/SKILL.md"))


def test_index_line_format():
    line = build_index_line(skill("a", "When A.", "Does A."))
    assert line == "- a: When A. (Does A.)"


def test_index_lists_all_skills():
    idx = build_index([skill("a", "When A.", "Does A."), skill("b", "When B.", "Does B.")])
    assert idx.startswith("Available skills (invoke with the use_skill tool):")
    assert "- a:" in idx and "- b:" in idx


def test_index_capped_at_200_tokens():
    many = [skill(f"s{i}", f"when {i}", "d" * 40) for i in range(100)]
    idx = build_index(many)
    assert len(idx) <= 200 * 4 + 60  # ~200 tokens + the omission note
    assert "omitted from this index" in idx


def test_index_small_set_complete():
    idx = build_index([skill("a", "When A.", "Does A.")])
    assert "omitted" not in idx


def test_index_empty():
    idx = build_index([])
    assert idx == "Available skills (invoke with the use_skill tool):"


def test_index_snippet_and_tokens(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    skills = ws / ".agent" / "skills"
    for name in ("alpha", "beta"):
        d = skills / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Skill {name}.\nwhen_to_use: When {name}.\n---\n\nbody text {name}\n")
    reg = SkillRegistry(ws)
    snippet = reg.index_snippet()
    assert "alpha" in snippet and "beta" in snippet
    base = reg.skill_tokens_used()
    assert base >= len(snippet) // 4
    reg.pin("alpha")
    used = reg.skill_tokens_used()
    assert used > base  # the pinned body is now counted
    reg.note_activated("beta")
    assert reg.skill_tokens_used() > used
