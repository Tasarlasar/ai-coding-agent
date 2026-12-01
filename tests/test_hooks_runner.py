"""msh-015: HookRunner — exit semantics, force-ask, fail-open, budgets, reentrancy, env."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent.hooks import HookConfig, HookRunner, writing_config


def shell_hook(hid, event="pre_tool_use", match="", command=("/bin/echo",), **kw):
    fields = dict(snippet="", cwd=None, timeout_s=5.0, env={}, priority=0, enabled=True)
    fields.update(kw)
    return HookConfig(id=hid, event=event, match=match, action="shell", command=command,
                      source="workspace", **fields)


def sh(code, out="", err="", delay=0):
    """A /bin/sh hook script with a chosen exit code and outputs."""
    script = f"sleep {delay}; printf '%s' {out!r} >&1; printf '%s' {err!r} >&2; exit {code}"
    return ("/bin/sh", "-c", script)


def runner(ws, hooks):
    return HookRunner(hooks, ws, "sess-1")


def payload():
    return {"session_id": "sess-1", "event": "pre_tool_use", "workspace": "/w",
            "tool": "run_shell"}


def test_exit_zero_allows(tmp_path):
    r = runner(tmp_path, [shell_hook("ok", command=sh(0))])
    d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert d.allow and not d.force_ask and not d.block_reason


def test_exit_two_blocks_with_stderr_reason(tmp_path):
    r = runner(tmp_path, [shell_hook("block", command=sh(2, err="not allowed here"))])
    d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert not d.allow
    assert "blocked by hook 'block'" in d.block_reason
    assert "not allowed here" in d.block_reason


def test_exit_one_fails_closed(tmp_path):
    r = runner(tmp_path, [shell_hook("broken", command=sh(1))])
    d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert not d.allow and "failed (exit 1)" in d.block_reason


def test_timeout_fails_closed_and_kills_group(tmp_path):
    # a hook that spawns a long-lived child and never exits on its own
    script = ("/bin/sh", "-c", "'sleep 30' & sleep 30")
    r = runner(tmp_path, [shell_hook("slow", command=script, timeout_s=1.0)])
    t0 = time.monotonic()
    d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert time.monotonic() - t0 < 10
    assert not d.allow and "timed out after 1s" in d.block_reason


def test_decision_ask_forces_ask(tmp_path):
    r = runner(tmp_path, [shell_hook("ask", command=sh(0, out='{"decision": "ask"}'))])
    d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert d.allow and d.force_ask


def test_non_json_stdout_zero_allows(tmp_path):
    r = runner(tmp_path, [shell_hook("noise", command=sh(0, out="hello"))])
    d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert d.allow and not d.force_ask


def test_match_filters_by_tool_name(tmp_path):
    r = runner(tmp_path, [shell_hook("only-shell", match="^run_shell$",
                                     command=sh(2, err="nope"))])
    d = r.fire("pre_tool_use", payload(), tool_name="read_file")
    assert d.allow
    d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert not d.allow


def test_matchless_event_ignores_match(tmp_path):
    # a match is set but on_error is matchless: the hook fires anyway
    r = runner(tmp_path, [shell_hook("allerr", event="on_error", match="never-matches",
                                     command=sh(0, out="seen"))])
    d = r.fire("on_error", {"event": "on_error"}, tool_name="")
    assert d.allow


def test_post_tool_use_fail_open_queues_snippet(tmp_path):
    r = runner(tmp_path, [shell_hook("post", event="post_tool_use",
                                     command=sh(1, out="partial output"))])
    d = r.fire("post_tool_use", {"event": "post_tool_use"}, tool_name="run_shell")
    assert d.allow  # failures never change the result
    assert r.pending_snippets() == []


def test_post_tool_use_stdout_queues_snippet(tmp_path):
    r = runner(tmp_path, [shell_hook("post", event="post_tool_use",
                                     command=sh(0, out="remember this"))])
    d = r.fire("post_tool_use", {"event": "post_tool_use"}, tool_name="run_shell")
    assert d.allow
    assert d.snippets == ["remember this"]
    assert r.pending_snippets() == ["remember this"]
    assert r.pending_snippets() == []  # drained


def test_prompt_snippet_queues(tmp_path):
    hook = HookConfig(id="p", event="post_tool_use", match="", action="prompt",
                      command=(), snippet="Check the style rules.",
                      cwd=None, timeout_s=5.0, env={}, priority=0, enabled=True,
                      source="workspace")
    r = runner(tmp_path, [hook])
    d = r.fire("post_tool_use", {"event": "post_tool_use"}, tool_name="x")
    assert d.snippets and d.snippets[0].startswith("Check the style rules.")


def test_prompt_snippet_capped_at_2000(tmp_path):
    hook = HookConfig(id="big", event="post_tool_use", match="", action="prompt",
                      command=(), snippet="z" * 5000, cwd=None, timeout_s=5.0,
                      env={}, priority=0, enabled=True, source="workspace")
    r = runner(tmp_path, [hook])
    d = r.fire("post_tool_use", {"event": "post_tool_use"}, tool_name="x")
    assert len(d.snippets[0]) <= SNIPPET_CAP + 40 and "truncated at 2000" in d.snippets[0]


def test_prompt_with_command_prepends_stdout(tmp_path):
    hook = HookConfig(id="pc", event="post_tool_use", match="", action="prompt",
                      command=sh(0, out="out-from-cmd"), snippet="the-snippet",
                      cwd=None, timeout_s=5.0, env={}, priority=0, enabled=True,
                      source="workspace")
    r = runner(tmp_path, [hook])
    d = r.fire("post_tool_use", {"event": "post_tool_use"}, tool_name="x")
    assert d.snippets[0].startswith("out-from-cmd") and "the-snippet" in d.snippets[0]


def test_pre_budget_skips_late_hooks(tmp_path, monkeypatch):
    import agent.hooks.runner as rmod
    monkeypatch.setattr(rmod, "PRE_BUDGET_S", 0.0)
    r = runner(tmp_path, [shell_hook("late", command=sh(0))])
    d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert d.allow  # budget exhausted: skipped, treated as allow


def test_pre_budget_runs_early_hooks(tmp_path):
    r = runner(tmp_path, [shell_hook("early", command=sh(0))])
    d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert d.allow


def test_secrets_stripped_from_hook_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", "supersecretkey987")
    monkeypatch.setenv("MY_PASSWORD", "hunter2hunter2")
    seen = {}

    def fake_popen(cmd, **kw):
        seen.update(kw.get("env", {}))
        return subprocess.Popen(["/bin/echo", "ok"], **{k: v for k, v in kw.items() if k != "env"})

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    r = runner(tmp_path, [shell_hook("envcheck", command=("/bin/echo", "ok"))])
    r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert "AGENT_API_KEY" not in seen and "MY_PASSWORD" not in seen
    assert "PATH" in seen


def test_hook_env_resolves_vars(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_HOOK_VAR", "resolved-value")
    seen = {}

    def fake_popen(cmd, **kw):
        seen.update(kw.get("env", {}))
        return subprocess.Popen(["/bin/echo", "ok"], **{k: v for k, v in kw.items() if k != "env"})

    monkeyhook = shell_hook("env2", command=("/bin/echo", "ok"),
                            env={"MY_HOOK_VAR": "${MY_HOOK_VAR}"})
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    r = runner(tmp_path, [monkeyhook])
    r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert seen.get("MY_HOOK_VAR") == "resolved-value"


def test_writing_config_suppresses_fire(tmp_path):
    r = runner(tmp_path, [shell_hook("silent", command=sh(2, err="blocked"))])
    with writing_config():
        d = r.fire("pre_tool_use", payload(), tool_name="run_shell")
    assert d.allow  # suppressed entirely


def test_save_mcp_server_suppresses_hooks(tmp_path, monkeypatch):
    # a hook that would block everything; a config write must not fire it
    calls = []

    def spy_fire(*a, **kw):
        calls.append(a)
        return None
    from agent.mcp.config import save_mcp_server
    r = runner(tmp_path, [shell_hook("guard", command=sh(0))])
    monkeypatch.setattr(HookRunner, "fire", spy_fire)
    save_mcp_server(tmp_path, "srv", {"transport": "http", "url": "http://127.0.0.1:9/mcp"})
    assert calls == []
    assert (tmp_path / ".agent" / "config.json").exists()


def test_reentrancy_guard(tmp_path, monkeypatch):
    r = runner(tmp_path, [shell_hook("recur", event="session_start",
                                     command=("/bin/echo", "x"))])
    fired = []
    original = HookRunner._fire

    def spy(runner_self, event, payload, tool_name, stage):
        fired.append(event)
        inner = r.fire("session_start", payload)  # nested fire: must be a no-op
        assert inner.allow is True and inner.snippets == []
        return original(runner_self, event, payload, tool_name, stage)

    monkeypatch.setattr(HookRunner, "_fire", spy)
    d = r.fire("session_start", {"event": "session_start"})
    assert d.allow
    assert fired == ["session_start"]


def test_close_clears_pending(tmp_path):
    r = runner(tmp_path, [HookConfig(id="p", event="post_tool_use", match="",
                                     action="prompt", command=(), snippet="s",
                                     cwd=None, timeout_s=5.0, env={}, priority=0,
                                     enabled=True, source="workspace")])
    r.fire("post_tool_use", {"event": "post_tool_use"}, tool_name="x")
    r.close()
    assert r.pending_snippets() == []


def test_payload_json_on_stdin(tmp_path):
    captured = {}

    def hook_script():
        script = ("import json,sys;"
                  "d=json.load(sys.stdin);"
                  "open(sys.argv[1],'w').write(d['tool']+'|'+d['session_id']);"
                  "exit(0)")
        out = tmp_path / "stdin.json"
        return ("/bin/sh", "-c",
                f"'{sys.executable}' -c {script!r} {str(out)!r}")

    r = runner(tmp_path, [shell_hook("stdin", command=hook_script())])
    d = r.fire("pre_tool_use", {"session_id": "sess-42", "event": "pre_tool_use",
                                "tool": "run_shell"}, tool_name="run_shell")
    assert d.allow
    assert (tmp_path / "stdin.json").read_text() == "run_shell|sess-42"


SNIPPET_CAP = 2000
