"""msh-013: factory role skills (prompt injection, use_skill, Tester default)."""
from __future__ import annotations

import json
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from agent import config
from agent.factory.agents import RunContext, run_role_agent
from agent.factory.clock import SystemClock
from agent.factory.config import FactorySettings
from agent.factory.events import EventBus
from agent.factory.recorder import MetricsRecorder
from agent.factory.roles import ROLES, RoleSpec, ScopeContext
from agent.factory.store import RunStore
from agent.factory.tools_for_role import tools_for_role
from agent.providers import Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.skills import SkillRegistry
from agent.workspace import Workspace


def role(skills=(), tools=("read_file",)):
    return RoleSpec(name="SkilledRole", prompt="You are a role.", tools=tools,
                    scopes=lambda c: tuple(), default_max_steps=5,
                    skills=tuple(skills))


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return Workspace(d)


def test_tester_role_defaults_to_write_tests():
    assert ROLES["Tester"].skills == ("write-tests",)


def test_tools_for_role_adds_use_skill_only_with_skills(ws):
    store = RunStore.create(ws.root)
    reg = SkillRegistry(ws.root)  # builtins available
    with_skills = tools_for_role(role(skills=["write-tests"]), store, skill_registry=reg)
    without = tools_for_role(role(), store, skill_registry=reg)
    assert "use_skill" in with_skills and "use_skill" not in without
    bare = tools_for_role(role(skills=["write-tests"]), store)
    assert "use_skill" not in bare


def test_run_context_skill_prompt_injects_bodies(ws):
    spec = role(skills=["write-tests"])
    store = RunStore.create(ws.root)
    reg = SkillRegistry(ws.root)
    base = config.load_settings(ws.root, {"model": "stub-model"}).settings
    fs = replace(FactorySettings(), concurrency=1)
    rc = RunContext(ws, base, fs, store, EventBus(store.run_id, scrub=lambda s: s),
                    MetricsRecorder(), lambda call: None, threading.Event(),
                    SystemClock(), lambda p: "no", set(), threading.BoundedSemaphore(1),
                    False, True, skill_registry=reg)
    prompt = rc.skill_prompt(spec)
    assert "## Skill: write-tests" in prompt
    assert "You are a role." in prompt
    assert "pytest" in prompt
    # a role without skills gets its plain prompt
    assert "## Skill:" not in rc.skill_prompt(role())
    assert rc.skill_index_for(spec).startswith("Available skills")


def test_role_agent_gets_skill_in_prompt_and_can_use_use_skill(ws):
    reg = SkillRegistry(ws.root)
    made = []

    def factory(call):
        p = FakeProvider([Response(text="ok")])
        made.append(p)
        return p

    spec = role(skills=["write-tests"], tools=("read_file",))
    ROLES["SkilledRole"] = spec
    store = RunStore.create(ws.root)
    bus = EventBus(store.run_id, scrub=lambda s: s)
    base = config.load_settings(ws.root, {"model": "stub-model"}).settings
    fs = replace(FactorySettings(), concurrency=1)
    rc = RunContext(ws, base, fs, store, bus, MetricsRecorder(), factory,
                    threading.Event(), SystemClock(), lambda p: "yes", set(),
                    threading.BoundedSemaphore(1), False, True,
                    skill_registry=reg)
    outcome = run_role_agent(rc, "SkilledRole", "T-1", "TASK-1: go", "ground truth",
                             owns=(), stage="coding", author_run=1)
    assert outcome.ok, outcome.error
    system = [m for m in made[0].calls[0] if m["role"] == "system"][0]
    assert "## Skill: write-tests" in system["content"]
    assert "Available skills" in system["content"]  # the index is injected too
