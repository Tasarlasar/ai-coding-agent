"""msh-016: AgentLoop hook wiring - pre/post, on_permission_decision, snippet injection."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent import config
from agent.changelog import ChangeLog
from agent.context import ContextManager, SNIPPET_CAP
from agent.hooks import HookConfig, HookRunner
from agent.loop import AgentLoop
from agent.permissions import PermissionGate
from agent.providers import ProviderError, Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.tools import build_tools
from agent.workspace import Workspace


def call(name, args, id="c1", raw=None):
    return ToolCall(id, name, args, raw if raw is not None else json.dumps(args))


def sh_hook(hid, event, match="", command=("/bin/echo", "ok"), snippet="", action="shell",
            priority=0, timeout_s=5.0):
    return HookConfig(id=hid, event=event, match=match, action=action, command=command,
                      snippet=snippet, cwd=None, timeout_s=timeout_s, env={},
                      priority=priority, enabled=True, source="workspace")


def make(tmp_path, script, hooks, confirm=lambda p: "no", perms=None):
    events = []
    settings = config.load_settings(tmp_path, {"permissions": perms} if perms else {}).settings
    ws = Workspace.validate(str(tmp_path))
    gate = PermissionGate(settings, confirm, set(), ws)
    provider = FakeProvider(script)
    context = ContextManager(provider, settings)
    runner = HookRunner(hooks, ws, "test-session")
    loop = AgentLoop(provider, build_tools(), ws, settings, gate, context, ChangeLog(ws),
                     lambda k, t: events.append((k, t)), hook_runner=runner)
    return loop, provider, events, runner


def recorder(path: Path):
    return ("/usr/bin/tee", "-a", str(path))


def payloads_of(path: Path) -> list:
    out = []
    for chunk in path.read_text().splitlines():
        try:
            out.append(json.loads(chunk))
        except json.JSONDecodeError:
            pass
    return out


def test_pre_hook_blocks_the_tool_call(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    hook = sh_hook("guard", "pre_tool_use", match="read_file",
                   command=("/bin/sh", "-c", "printf 'no reads allowed' >&2; exit 2"))
    loop, provider, _, _h = make(tmp_path, [
        Response(tool_calls=[call("read_file", {"path": "a.txt"})]),
        Response(text="done"),
    ], [hook])
    result = loop.run_task("read it")
    assert result.outcome == "done"
    tool_msgs = [m for m in provider.calls[1] if m["role"] == "tool"]
    assert "blocked by hook 'guard'" in tool_msgs[0]["content"]
    assert "no reads allowed" in tool_msgs[0]["content"]


def test_pre_hook_decision_ask_forces_the_prompt(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    prompts = []

    def confirm(prompt):
        prompts.append(prompt)
        return "yes"

    hook = sh_hook("asker", "pre_tool_use", match="read_file",
                   command=("/bin/sh", "-c", "printf '{\"decision\": \"ask\"}'"))
    loop, provider, _, _h = make(tmp_path, [
        Response(tool_calls=[call("read_file", {"path": "a.txt"})]),
        Response(text="done"),
    ], [hook], confirm=confirm)
    loop.run_task("read")
    assert prompts, "force_ask must prompt even under allow mode"
    tool_msgs = [m for m in provider.calls[1] if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == "1\tx"


def test_permission_decision_event_fires_with_record(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    log = tmp_path / "perm.jsonl"
    hook = sh_hook("watch", "on_permission_decision", command=recorder(log))
    loop, provider, _, _h = make(tmp_path, [
        Response(tool_calls=[call("read_file", {"path": "a.txt"})]),
        Response(text="done"),
    ], [hook])
    loop.run_task("go")
    rows = payloads_of(log)
    assert rows, "on_permission_decision must fire"
    assert rows[0]["decision"] == "allow"
    assert rows[0]["tool"] == "read_file" and rows[0]["key"] == "read"
    assert rows[0]["session_id"] == loop.session_id


def test_permission_decision_fires_on_decline(tmp_path):
    log = tmp_path / "deny.jsonl"
    hook = sh_hook("watch2", "on_permission_decision", command=recorder(log))
    loop, provider, _, _h = make(tmp_path, [
        Response(tool_calls=[call("write_file", {"path": "b.txt", "content": "y"})]),
        Response(text="done"),
    ], [hook], confirm=lambda p: "no")
    loop.run_task("go")
    rows = payloads_of(log)
    assert rows and rows[0]["decision"] == "deny"


def test_post_snippet_injected_after_tool_result(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    hook = sh_hook("remind", "post_tool_use", match="read_file", action="prompt",
                   snippet="Remember the style rules.")
    loop, provider, _, _h = make(tmp_path, [
        Response(tool_calls=[call("read_file", {"path": "a.txt"})]),
        Response(text="done"),
    ], [hook], confirm=lambda p: "yes")
    loop.run_task("go")
    second = provider.calls[1]
    roles = [(m["role"], m["content"]) for m in second]
    tool_idx = next(i for i, (r, _) in enumerate(roles) if r == "tool")
    after = roles[tool_idx + 1:]
    user_msgs = [c for r, c in after if r == "user"]
    assert user_msgs and any("style rules" in c for c in user_msgs)
    injected = next(c for r, c in roles if r == "user" and c.startswith("[hook]"))
    assert "Remember the style rules." in injected


def test_on_error_fires_on_provider_error(tmp_path):
    log = tmp_path / "err.jsonl"
    hook = sh_hook("err", "on_error", command=recorder(log))
    loop, _, _, _h = make(tmp_path, [ProviderError("auth failed")], [hook])
    result = loop.run_task("go")
    assert result.outcome == "provider_error"
    rows = payloads_of(log)
    assert rows and "auth failed" in rows[0]["error"]


def test_task_start_and_end_fire(tmp_path):
    log = tmp_path / "task.jsonl"
    hooks = [sh_hook("ts", "task_start", command=recorder(log), priority=0),
             sh_hook("te", "task_end", command=recorder(log), priority=1)]
    loop, _, _, _h = make(tmp_path, [Response(text="done")], hooks)
    loop.run_task("do the thing")
    rows = payloads_of(log)
    events = [r["event"] for r in rows]
    assert "task_start" in events and "task_end" in events
    start = next(r for r in rows if r["event"] == "task_start")
    assert "do the thing" in start["result_preview"]


def test_no_hooks_no_interference(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    loop, provider, _, _h = make(tmp_path, [
        Response(tool_calls=[call("read_file", {"path": "a.txt"})]),
        Response(text="done"),
    ], [])
    result = loop.run_task("go")
    assert result.outcome == "done"
    tool_msgs = [m for m in provider.calls[1] if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == "1\tx"  # read_file prefixes the line number


def test_inject_snippet_never_raises_and_caps():
    msgs = []
    ContextManager.inject_snippet(None, msgs, "x" * 5000)
    assert msgs and msgs[0]["role"] == "user" and msgs[0]["content"].startswith("[hook] ")
    assert len(msgs[0]["content"]) <= SNIPPET_CAP + 60
    assert "truncated at" in msgs[0]["content"]
    # a non-string content: never raises; json/object fallback or skip, no crash
    try:
        ContextManager.inject_snippet(None, msgs, object())
    except Exception:
        raise AssertionError("inject_snippet raised on non-string content")


def test_snippet_never_splits_tool_result_batch(tmp_path):
    """Regression: a prompt snippet injected between two tool results of one
    assistant turn breaks the tool_use -> tool_result pairing on
    Anthropic-style backends (Bedrock 'Expected toolResult blocks')."""
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "b.txt").write_text("y")
    hook = sh_hook("remind", "task_start", action="prompt",
                   snippet="Follow the workspace conventions.")
    loop, provider, _, _h = make(tmp_path, [
        Response(tool_calls=[call("read_file", {"path": "a.txt"}),
                             call("read_file", {"path": "b.txt"})]),
        Response(text="done"),
    ], [hook], confirm=lambda p: "yes")
    result = loop.run_task("go")
    assert result.outcome == "done"
    second = provider.calls[1]
    roles = [m["role"] for m in second]
    tool_positions = [i for i, r in enumerate(roles) if r == "tool"]
    assert len(tool_positions) == 2, roles
    # the two tool results must be adjacent: nothing between them
    assert tool_positions[1] == tool_positions[0] + 1, roles
    # the snippet is a user message that comes after the full batch
    snippet_idx = next(i for i, m in enumerate(second)
                       if m["role"] == "user" and str(m.get("content", "")).startswith("[hook]"))
    assert snippet_idx > tool_positions[1], [m.get("role") for m in second]
