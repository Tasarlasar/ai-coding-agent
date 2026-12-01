"""msh-014: hooks.json parsing, merge order, event constants, payload builders."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agent import config
from agent.hooks import HOOK_EVENTS, HookConfig, build_payload, load_hooks, matches, scrub_preview


def write_hooks(path: Path, hooks, version=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": version, "hooks": hooks}))


def shell_hook(hid, event="pre_tool_use", match="run_shell", **kw):
    return {"id": hid, "event": event, "match": match, "action": "shell",
            "command": ["/bin/echo", "hi"], "timeout_s": 10, "env": {},
            "priority": 0, "enabled": True, **kw}


@pytest.fixture
def global_dir(tmp_path, monkeypatch):
    g = tmp_path / "g"
    g.mkdir()
    monkeypatch.setenv("AGENT_CONFIG_DIR", str(g))
    return g


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return d


def test_event_constants():
    assert set(HOOK_EVENTS) == {
        "session_start", "task_start", "task_end", "pre_tool_use", "post_tool_use",
        "pre_factory_stage", "post_factory_stage", "on_permission_decision", "on_error"}
    assert "pre_tool_use" in HOOK_EVENTS


def test_loads_workspace_hooks(ws):
    write_hooks(ws / ".agent" / "hooks.json", [shell_hook("guard")])
    hooks = load_hooks(ws)
    assert len(hooks) == 1
    h = hooks[0]
    assert isinstance(h, HookConfig)
    assert h.id == "guard" and h.event == "pre_tool_use" and h.action == "shell"
    assert h.command == ("/bin/echo", "hi") and h.timeout_s == 10.0
    assert h.enabled and h.source == "workspace"


def test_merge_global_then_workspace_sorted_by_priority(ws, global_dir):
    write_hooks(global_dir / "hooks.json", [
        shell_hook("g-low", priority=5),
        shell_hook("g-high", priority=0),
    ])
    write_hooks(ws / ".agent" / "hooks.json", [shell_hook("w-mid", priority=1)])
    hooks = load_hooks(ws)
    assert [h.id for h in hooks] == ["g-high", "w-mid", "g-low"]
    assert {h.source for h in hooks} == {"global", "workspace"}


def test_priority_tie_breaks_global_first(ws, global_dir):
    write_hooks(global_dir / "hooks.json", [shell_hook("g", priority=1)])
    write_hooks(ws / ".agent" / "hooks.json", [shell_hook("w", priority=1)])
    hooks = load_hooks(ws)
    assert [h.id for h in hooks] == ["g", "w"]


def test_unknown_event_skipped(ws, caplog):
    write_hooks(ws / ".agent" / "hooks.json", [
        shell_hook("bad", event="no_such_event"),
        shell_hook("good")])
    with caplog.at_level("WARNING"):
        hooks = load_hooks(ws)
    assert [h.id for h in hooks] == ["good"]
    assert any("unknown event" in r.getMessage() for r in caplog.records)


def test_bad_regex_skipped(ws, caplog):
    write_hooks(ws / ".agent" / "hooks.json", [
        shell_hook("bad", match="([unclosed"),
        shell_hook("good")])
    with caplog.at_level("WARNING"):
        hooks = load_hooks(ws)
    assert [h.id for h in hooks] == ["good"]
    assert any("not a valid regex" in r.getMessage() for r in caplog.records)


def test_unresolvable_command_skipped(ws, caplog):
    write_hooks(ws / ".agent" / "hooks.json", [
        {"id": "gone", "event": "pre_tool_use", "action": "shell",
         "command": ["definitely-not-a-real-binary-zz"]},
        shell_hook("good")])
    with caplog.at_level("WARNING"):
        hooks = load_hooks(ws)
    assert [h.id for h in hooks] == ["good"]
    assert any("not on PATH" in r.getMessage() for r in caplog.records)


def test_wrong_types_skipped(ws, caplog):
    write_hooks(ws / ".agent" / "hooks.json", [
        {"id": "x1", "event": "post_tool_use", "action": "shell", "command": "not-a-list"},
        {"id": "x2", "event": "post_tool_use", "action": "shell", "command": []},
        {"id": "x3", "event": "post_tool_use", "action": "prompt", "snippet": ""},
        {"id": "x4", "event": "post_tool_use", "action": "shell", "command": ["/bin/echo"],
         "enabled": "yes"},
        {"id": "x5", "event": "post_tool_use", "action": "telepath"},
        {"id": "", "event": "post_tool_use", "action": "shell", "command": ["/bin/echo"]},
        shell_hook("good")])
    with caplog.at_level("WARNING"):
        hooks = load_hooks(ws)
    assert [h.id for h in hooks] == ["good"]


def test_prompt_hook_needs_snippet(ws):
    write_hooks(ws / ".agent" / "hooks.json", [
        {"id": "p1", "event": "post_tool_use", "action": "prompt",
         "snippet": "Remember the style rules."}])
    hooks = load_hooks(ws)
    assert hooks[0].snippet == "Remember the style rules."
    assert hooks[0].command == ()


def test_prompt_hook_with_command_keeps_both(ws):
    write_hooks(ws / ".agent" / "hooks.json", [
        {"id": "p2", "event": "post_tool_use", "action": "prompt",
         "snippet": "after", "command": ["/bin/echo", "out"], "priority": 2}])
    hooks = load_hooks(ws)
    assert hooks[0].command == ("/bin/echo", "out") and hooks[0].snippet == "after"


def test_env_values_validated(ws):
    write_hooks(ws / ".agent" / "hooks.json", [
        {**shell_hook("e1"), "env": {"MY_VAR": "${MY_VAR}"}},
        {**shell_hook("e2"), "env": {"BAD": "x" * 60}}])
    hooks = load_hooks(ws)
    assert [h.id for h in hooks] == ["e1"]
    assert hooks[0].env == {"MY_VAR": "${MY_VAR}"}


def test_disabled_hooks_not_loaded(ws):
    write_hooks(ws / ".agent" / "hooks.json", [
        {**shell_hook("off"), "enabled": False}, shell_hook("on")])
    hooks = load_hooks(ws)
    assert [h.id for h in hooks] == ["on"]


def test_match_inert_logged_for_matchless_events(ws, caplog):
    write_hooks(ws / ".agent" / "hooks.json", [
        {"id": "m1", "event": "on_error", "match": "run_shell", "action": "shell",
         "command": ["/bin/echo"], "priority": 0}])
    with caplog.at_level("INFO"):
        hooks = load_hooks(ws)
    assert hooks[0].event == "on_error"
    assert any("ignored" in r.getMessage() for r in caplog.records
                if "m1" in r.getMessage())


def test_corrupt_file_ignored(ws, caplog):
    p = ws / ".agent" / "hooks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{ not json")
    with caplog.at_level("WARNING"):
        assert load_hooks(ws) == []
    assert any("unreadable" in r.getMessage() for r in caplog.records)


# ---- events/payload builders ----

def test_matches_empty_matches_everything():
    assert matches("", "run_shell") and matches("", "") and matches("", "anything")


def test_matches_regex():
    assert matches("run_(shell|test)", "run_shell")
    assert not matches("run_(shell|test)", "read_file")


def test_scrub_preview_truncates_and_scrubs(monkeypatch):
    monkeypatch.setenv("MY_SECRET_TOKEN", "leaky-leaky-token-value")
    out = scrub_preview({"token": "leaky-leaky-token-value", "rest": "y" * 500})
    assert "leaky-leaky-token-value" not in out
    assert len(out) <= 200 + 20


def test_build_payload_shape():
    p = build_payload("s1", "pre_tool_use", tool="run_shell", args={"command": "ls"},
                      workspace="/w", result=None)
    assert p == {"session_id": "s1", "event": "pre_tool_use", "workspace": "/w",
                 "tool": "run_shell", "args_preview": scrub_preview({"command": "ls"})}
    p2 = build_payload("s1", "pre_factory_stage", stage="coding", run_id="r9",
                       workspace="/w", extra={"note": "n"})
    assert p2["stage"] == "coding" and p2["run_id"] == "r9" and p2["note"] == "n"
    p3 = build_payload("s1", "on_permission_decision", tool="t", decision="allow",
                       key="mcp:fetch", workspace="/w")
    assert p3["decision"] == "allow" and p3["key"] == "mcp:fetch"
