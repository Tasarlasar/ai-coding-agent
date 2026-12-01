"""msh-017: factory stage hooks — pre/post_factory_stage, role-agent per-tool hooks."""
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
from agent.factory.roles import ROLES, RoleSpec
from agent.factory.runner import FactoryRunner
from agent.hooks import HookConfig, HookRunner
from agent.providers import Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.workspace import Workspace
from tests.factory_fixtures import make_runner


def sh_hook(hid, event, match="", command=("/bin/echo", "ok"), snippet="", action="shell"):
    return HookConfig(id=hid, event=event, match=match, action=action, command=command,
                      snippet=snippet, cwd=None, timeout_s=5.0, env={}, priority=0,
                      enabled=True, source="workspace")


def test_pre_stage_block_fails_closed_and_is_reported(tmp_path):
    hook = sh_hook("freeze", "pre_factory_stage", match="^requirements$",
                   command=("/bin/sh", "-c", "printf 'requirements frozen' >&2; exit 2"))
    runner, _ = make_runner(tmp_path, hook_runner=HookRunner([hook], tmp_path / "ws", "sess"))
    result = runner.run()
    assert result.outcome != "passed"
    assert result.summary.get("blocked_by_hook", {}).get("requirements")
    assert "requirements frozen" in result.summary["blocked_by_hook"]["requirements"]
    assert any("blocked_by_hook" in w for w in result.warnings)


def test_post_stage_hook_fires(tmp_path):
    log = tmp_path / "post.jsonl"
    hook = sh_hook("note", "post_factory_stage",
                   command=("/usr/bin/tee", "-a", str(log)))
    runner, _ = make_runner(tmp_path, hook_runner=HookRunner([hook], tmp_path / "ws", "sess"))
    result = runner.run()
    assert result.outcome == "passed"
    text = log.read_text()
    stages = [json.loads(line)["stage"] for line in text.splitlines() if line.strip()]
    assert "requirements" in stages and "coding" in stages


def test_post_stage_failure_fails_open(tmp_path):
    hook = sh_hook("boom", "post_factory_stage",
                   command=("/bin/sh", "-c", "exit 1"))
    runner, _ = make_runner(tmp_path, hook_runner=HookRunner([hook], tmp_path / "ws", "sess"))
    result = runner.run()
    assert result.outcome == "passed"  # the run is unaffected


def test_role_agent_tool_blocked_by_pre_hook(tmp_path):
    store_dir = tmp_path / "ws"
    store_dir.mkdir(exist_ok=True)
    ws = Workspace.validate(str(store_dir))
    hook = sh_hook("guard", "pre_tool_use",
                   command=("/bin/sh", "-c", "printf 'no shell for you' >&2; exit 2"))
    runner = HookRunner([hook], ws, "role-sess")

    made = []

    def factory(call):
        p = FakeProvider([
            Response(tool_calls=[ToolCall("c1", "read_file", {"path": "x.txt"},
                                           '{"path": "x.txt"}')]),
            Response(text="done"),
        ])
        made.append(p)
        return p

    spec = RoleSpec(name="HookedRole", prompt="You are a role.",
                    tools=("read_file", "write_file"), scopes=lambda c: tuple(),
                    default_max_steps=5)
    ROLES["HookedRole"] = spec
    from agent.factory.store import RunStore
    store = RunStore.create(store_dir)
    bus = EventBus(store.run_id, scrub=lambda s: s)
    base = config.load_settings(store_dir, {"model": "stub-model"}).settings
    fs = replace(FactorySettings(), concurrency=1)
    rc = RunContext(ws, base, fs, store, bus, MetricsRecorder(), factory,
                    threading.Event(), SystemClock(), lambda p: "yes", set(),
                    threading.BoundedSemaphore(1), False, True,
                    hook_runner=runner)
    outcome = run_role_agent(rc, "HookedRole", "T-1", "TASK-1: read", "ground truth",
                             owns=(), stage="coding", author_run=1)
    assert outcome.ok, outcome.error
    tool_msgs = [m for m in made[0].calls[1] if m["role"] == "tool"]
    assert "blocked by hook 'guard'" in tool_msgs[0]["content"]
    assert "no shell for you" in tool_msgs[0]["content"]


def test_unblocked_run_unchanged(tmp_path):
    hook = sh_hook("noop", "pre_tool_use", match="never-matches",
                   command=("/bin/sh", "-c", "exit 2"))
    runner, _ = make_runner(tmp_path, hook_runner=HookRunner([hook], tmp_path / "ws", "sess"))
    result = runner.run()
    assert result.outcome == "passed"
    assert not result.summary.get("blocked_by_hook")
