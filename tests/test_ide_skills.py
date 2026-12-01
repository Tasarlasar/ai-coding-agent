"""msh-013: IDE skills REST routes, pin toggle, and index composition."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.ide_helpers import run, running


def write_skill(root: Path, name: str):
    d = root / ".agent" / "skills" / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Skill {name}.\nwhen_to_use: When {name}.\n---\n\nbody {name}\n")


def test_skills_listed_with_builtins(tmp_path):
    async def go():
        write_skill(tmp_path / "ws", "local-one")
        async with running(tmp_path) as (srv, s, base):
            async with s.get(base + "/api/skills") as r:
                assert r.status == 200
                d = await r.json()
        by = {x["name"]: x for x in d["skills"]}
        assert "write-tests" in by and by["write-tests"]["source"] == "builtin"
        assert "local-one" in by and by["local-one"]["source"] == "workspace"
        assert by["write-tests"]["pinned"] is False
    run(go())


def test_skill_body_route(tmp_path):
    async def go():
        write_skill(tmp_path / "ws", "local-one")
        async with running(tmp_path) as (srv, s, base):
            async with s.get(base + "/api/skills/local-one") as r:
                assert r.status == 200
                d = await r.json()
            assert d["body"] == "body local-one\n" and d["source"] == "workspace"
            async with s.get(base + "/api/skills/nope") as r:
                assert r.status == 404
    run(go())


def test_pin_round_trip_and_index(tmp_path):
    async def go():
        write_skill(tmp_path / "ws", "local-one")
        async with running(tmp_path) as (srv, s, base):
            async with s.post(base + "/api/skills/local-one/pin", headers={"Origin": base}) as r:
                assert r.status == 200
                d = await r.json()
            assert d["pinned"] is True
            assert srv.services.skill_pins == {"local-one"}
            idx = srv.services.skill_index()
            assert "## Skill: local-one" in idx and "Available skills" in idx
            async with s.delete(base + "/api/skills/local-one/pin", headers={"Origin": base}) as r:
                assert r.status == 200
                d = await r.json()
            assert d["pinned"] is False and "## Skill: local-one" not in srv.services.skill_index()
            async with s.post(base + "/api/skills/nope/pin", headers={"Origin": base}) as r:
                assert r.status == 404
    run(go())
