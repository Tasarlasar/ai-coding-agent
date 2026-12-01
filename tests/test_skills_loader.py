"""msh-010: SKILL.md discovery, three-source precedence, front-matter parsing, SkillRegistry."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.skills import Skill, SkillRegistry, load_skills


def write_skill(root: Path, name: str, description="A test skill.", when="When testing.",
                body="Do the thing carefully.", front_extra=""):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\nwhen_to_use: {when}\n{front_extra}---\n\n{body}\n")
    return d


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return d


@pytest.fixture
def global_dir(tmp_path, monkeypatch):
    g = tmp_path / "g"
    g.mkdir()
    monkeypatch.setenv("AGENT_CONFIG_DIR", str(g))
    return g


def test_loads_workspace_skills(ws):
    write_skill(ws / ".agent" / "skills", "demo")
    skills = {s.name: s for s in load_skills(ws)}
    s = skills["demo"]
    assert isinstance(s, Skill)
    assert s.source == "workspace" and s.description == "A test skill."
    assert s.when_to_use == "When testing." and s.body == "Do the thing carefully.\n"
    assert s.path.name == "SKILL.md"


def test_loads_global_skills_via_global_dir(ws, global_dir):
    write_skill(global_dir / "skills", "glob-skill")
    skills = {s.name: s for s in load_skills(ws)}
    assert skills["glob-skill"].source == "global"


def test_workspace_overrides_global_same_name(ws, global_dir):
    write_skill(global_dir / "skills", "dup", description="global one")
    write_skill(ws / ".agent" / "skills", "dup", description="workspace one")
    skills = {s.name: s for s in load_skills(ws)}
    assert skills["dup"].description == "workspace one"
    assert skills["dup"].source == "workspace"


def test_builtin_lowest_priority(ws, global_dir, monkeypatch):
    import agent.skills.loader as loader
    fake = Path(ws) / "builtin"
    write_skill(fake, "bt", description="builtin one")
    monkeypatch.setattr(loader, "_builtin_dir", lambda: fake)
    write_skill(global_dir / "skills", "bt", description="global one")
    skills = {s.name: s for s in load_skills(ws)}
    assert skills["bt"].description == "global one"
    # and a workspace copy beats global
    write_skill(ws / ".agent" / "skills", "bt", description="workspace one")
    skills = {s.name: s for s in load_skills(ws)}
    assert skills["bt"].description == "workspace one"


def test_bad_front_matter_skipped(ws):
    d = ws / ".agent" / "skills" / "bad"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("no front matter here\n")
    (d / "also-bad").mkdir()
    (d / "also-bad" / "SKILL.md").write_text("---\nname: also-bad\n---\nmissing fields\n")
    write_skill(ws / ".agent" / "skills", "good")
    names = [s.name for s in load_skills(ws) if not s.source == "builtin"]
    assert names == ["good"]


def test_invalid_name_rejected(ws):
    write_skill(ws / ".agent" / "skills", "Bad Name")
    write_skill(ws / ".agent" / "skills", "x" * 60)
    write_skill(ws / ".agent" / "skills", "ok-one")
    mine = [s.name for s in load_skills(ws) if not s.source == "builtin"]
    assert mine == ["ok-one"]


def test_description_truncated_to_500(ws):
    write_skill(ws / ".agent" / "skills", "long", description="d" * 600)
    skills = {s.name: s for s in load_skills(ws)}
    assert len(skills["long"].description) == 500


def test_registry_get_exact_match_only(ws):
    write_skill(ws / ".agent" / "skills", "write-tests")
    reg = SkillRegistry(ws)
    assert reg.get("write-tests").name == "write-tests"
    assert reg.get("Write-Tests") is None
    assert reg.get("write") is None
    assert reg.get("write-test") is None


def test_registry_pin_unpin(ws):
    write_skill(ws / ".agent" / "skills", "one")
    write_skill(ws / ".agent" / "skills", "two")
    reg = SkillRegistry(ws)
    assert reg.pin("one") is True
    assert reg.pin("nope") is False
    assert [s.name for s in reg.pinned()] == ["one"]
    reg.unpin("one")
    assert reg.pinned() == []
    reg.unpin("never-pinned")  # no-op


def test_registry_body_cap(ws):
    write_skill(ws / ".agent" / "skills", "big", body="x" * 10000)
    reg = SkillRegistry(ws, body_max_chars=4000)
    body = reg.body(reg.get("big"))
    assert len(body) < 10100 and "truncated at 4000" in body
