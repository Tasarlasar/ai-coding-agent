"""msh-012: use_skill tool, AgentLoop skill wiring, index injection, pinning."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent import config
from agent.changelog import ChangeLog
from agent.context import ContextManager
from agent.loop import AgentLoop
from agent.permissions import PermissionGate
from agent.providers import Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.skills import SkillRegistry, use_skill_tool
from agent.tools import build_tools
from agent.workspace import Workspace


def write_skill(root: Path, name, body="Body of the skill."):
    d = root / ".agent" / "skills" / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Skill {name}.\nwhen_to_use: When {name}.\n---\n\n{body}\n")
    return d


def call(name, args, id="c1", raw=None):
    return ToolCall(id, name, args, raw if raw is not None else json.dumps(args))


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return Workspace(d)


def make_loop(ws, reg, script, confirm=lambda p: "no"):
    events = []
    settings = config.load_settings(ws.root).settings
    provider = FakeProvider(script)
    gate = PermissionGate(settings, confirm, set(), ws)
    context = ContextManager(provider, settings)
    loop = AgentLoop(provider, build_tools(), ws, settings, gate, context, ChangeLog(ws),
                     lambda k, t: events.append((k, t)),
                     skill_registry=reg, skill_index=reg.index_snippet())
    return loop, provider, events


def test_use_skill_returns_body(ws):
    write_skill(ws.root, "demo", body="Do it this way.")
    reg = SkillRegistry(ws.root)
    tool = use_skill_tool(reg)
    res = tool.run({"name": "demo"}, None)
    assert res.ok and res.content.startswith("## Skill: demo")
    assert "Do it this way." in res.content


def test_use_skill_unknown_lists_available(ws):
    write_skill(ws.root, "demo")
    reg = SkillRegistry(ws.root)
    res = use_skill_tool(reg).run({"name": "nope"}, None)
    assert not res.ok and "skill 'nope' not found" in res.content
    assert "demo" in res.content and "write-tests" in res.content  # builtins listed too


def test_use_skill_body_capped(ws):
    write_skill(ws.root, "big", body="y" * 9000)
    reg = SkillRegistry(ws.root, body_max_chars=4000)
    res = use_skill_tool(reg).run({"name": "big"}, None)
    assert res.ok and "truncated at 4000" in res.content


def test_use_skill_counts_tokens(ws):
    write_skill(ws.root, "demo", body="b" * 400)
    reg = SkillRegistry(ws.root)
    before = reg.skill_tokens_used()
    use_skill_tool(reg).run({"name": "demo"}, None)
    assert reg.skill_tokens_used() > before


def test_loop_appends_use_skill_and_model_calls_it(ws):
    write_skill(ws.root, "demo", body="Use the fixture pattern.")
    reg = SkillRegistry(ws.root)
    loop, provider, _ = make_loop(ws, reg, [
        Response(tool_calls=[call("use_skill", {"name": "demo"})]),
        Response(text="done with the skill"),
    ], confirm=lambda p: "yes")
    assert "use_skill" in loop.tools
    result = loop.run_task("use the demo skill")
    assert result.outcome == "done" and result.final_text == "done with the skill"
    tool_msgs = [m for m in provider.calls[1] if m["role"] == "tool"]
    assert "## Skill: demo" in tool_msgs[0]["content"]
    assert "Use the fixture pattern." in tool_msgs[0]["content"]


def test_skill_index_reaches_system_prompt(ws):
    write_skill(ws.root, "demo")
    reg = SkillRegistry(ws.root)
    loop, provider, _ = make_loop(ws, reg, [Response(text="ok")])
    loop.run_task("go")
    system = next(m for m in provider.calls[0] if m["role"] == "system")
    assert "Available skills" in system["content"]
    assert "- demo: When demo." in system["content"]


def test_pinned_body_reaches_system_prompt(ws):
    import argparse

    from agent.cli import Session
    write_skill(ws.root, "demo", body="Always run the suite.")
    reg = SkillRegistry(ws.root)
    assert reg.pin("demo") is True
    session = Session(argparse.Namespace(model=None, api_base=None, max_steps=None,
                                         skill=None), ws)
    session.skills = reg
    from agent.cli import _skill_index
    idx = _skill_index(session)
    assert "## Skill: demo" in idx and "Always run the suite." in idx
    # a pinned skill's body is in the index passed to a task's system prompt
    assert "## Skill: demo" in _skill_index(session)


def test_without_registry_no_use_skill(ws):
    settings = config.load_settings(ws.root).settings
    provider = FakeProvider([Response(text="ok")])
    gate = PermissionGate(settings, lambda p: "no", set(), ws)
    context = ContextManager(provider, settings)
    loop = AgentLoop(provider, build_tools(), ws, settings, gate, context, ChangeLog(ws),
                     lambda k, t: None)
    assert "use_skill" not in loop.tools
