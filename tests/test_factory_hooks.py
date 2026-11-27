"""Hooks added for the factory: retryable errors, events, cancel, scope, changelog roles."""
import json
import shlex
import sys
import threading
import time

from agent import config
from agent.changelog import ChangeLog
from agent.context import ContextManager
from agent.loop import AgentLoop
from agent.permissions import PermissionGate
from agent.providers import ProviderError, Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.tools import ToolContext, build_tools
from agent.workspace import Workspace


def tc(i, name, **a):
    return ToolCall(f"c{i}", name, a, json.dumps(a))


def make(tmp_path, script, perms=None, **kw):
    events = []
    settings = config.load_settings(tmp_path, {"permissions": perms or {"write": "allow", "edit": "allow", "shell": "allow"}}).settings
    ws = Workspace.validate(str(tmp_path))
    prov = FakeProvider(script)
    gate = kw.pop("gate", None) or PermissionGate(settings, lambda p: "no", set(), ws)
    loop = AgentLoop(prov, build_tools(), ws, settings, gate, ContextManager(prov, settings),
                     ChangeLog(ws), lambda k, t: events.append((k, t)), **kw)
    return loop, events, ws, settings


def test_provider_error_str_and_retryable():
    assert str(ProviderError("x")) == "x"
    assert ProviderError("x").retryable is False
    assert ProviderError("x", retryable=True).retryable is True


def test_map_exception_retryable_classes():
    import litellm
    from agent.providers.litellm_provider import map_exception
    rl = litellm.RateLimitError("m", "p", "model")
    assert map_exception(rl, "m").retryable is True
    auth = litellm.AuthenticationError("m", "p", "model")
    assert map_exception(auth, "m").retryable is False


def test_on_event_kinds_and_raising_callback(tmp_path):
    kinds = []

    def cb(kind, data):
        kinds.append(kind)
        raise RuntimeError("ui broke")

    loop, _, _, _ = make(tmp_path, [Response(tool_calls=[tc(1, "write_file", path="a", content="x", reason="r")],
                                             usage_total_tokens=5), Response(text="ok")], on_event=cb)
    assert loop.run_task("t").outcome == "done"
    for k in ("step", "context", "usage", "tool", "result", "assistant"):
        assert k in kinds


def test_result_preview_scrubbed(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_SECRET", "supersecretvalue1")
    (tmp_path / "f.txt").write_text("supersecretvalue1\n")
    got = []
    loop, _, _, _ = make(tmp_path, [Response(tool_calls=[tc(1, "read_file", path="f.txt")]), Response(text="d")],
                         on_event=lambda k, d: got.append((k, d)))
    loop.run_task("t")
    previews = [d["preview"] for k, d in got if k == "result"]
    assert previews and "supersecretvalue1" not in previews[0]


def test_cancel_between_steps_and_tool_calls(tmp_path):
    cancel = threading.Event()
    cancel.set()
    loop, _, _, _ = make(tmp_path, [], cancel=cancel)
    assert loop.run_task("t").outcome == "cancelled"
    cancel2 = threading.Event()

    def cb(kind, data):
        if kind == "tool":
            cancel2.set()

    loop, _, _, _ = make(tmp_path, [Response(tool_calls=[tc(1, "list_dir"), tc(2, "list_dir")])],
                         cancel=cancel2, on_event=cb)
    res = loop.run_task("t")
    assert res.outcome == "cancelled"


def test_cancellable_shell_kill_and_timeout_message(tmp_path):
    settings = config.load_settings(tmp_path, {"shell_timeout_s": 1}).settings
    ws = Workspace.validate(str(tmp_path))
    tool = build_tools()["run_shell"]
    cancel = threading.Event()
    ctx = ToolContext(ws, settings, cancel=threading.Event())
    threading.Timer(0.5, cancel.set).start()
    t0 = time.monotonic()
    res = tool.run({"command": f"{shlex.quote(sys.executable)} -c 'import time; time.sleep(30)'", "timeout": 30}, ToolContext(ws, config.load_settings(tmp_path, {"shell_timeout_s": 30}).settings, cancel=cancel))
    assert res.content == "ERROR: cancelled" and time.monotonic() - t0 < 10
    res = tool.run({"command": "sleep 5"}, ctx)
    assert res.content.startswith("ERROR: command timed out after 1s")


def test_scope_narrows_and_deny_wins(tmp_path):
    settings = config.load_settings(tmp_path, {"permissions": {"write": "allow"}}).settings
    ws = Workspace.validate(str(tmp_path))
    prompts = []
    scope = lambda tool, rel, args: None if rel.startswith("ok/") else f"ERROR: out of scope {rel}"
    gate = PermissionGate(settings, lambda p: prompts.append(p) or "yes", set(), ws, scope=scope)
    w = build_tools()["write_file"]
    assert gate.check(w, {"path": "ok/a.txt"}) == (True, "")
    assert gate.check(w, {"path": "no/a.txt"}) == (False, "ERROR: out of scope no/a.txt")
    deny = config.load_settings(tmp_path, {"permissions": {"write": "deny"}}).settings
    gate2 = PermissionGate(deny, lambda p: "yes", set(), ws, scope=scope)
    assert gate2.check(w, {"path": "ok/a.txt"})[0] is False
    assert prompts == []


def test_changelog_rerun_suffix_roles_and_old_format(tmp_path):
    ws = Workspace.validate(str(tmp_path))
    path = tmp_path / "n.log"
    log = ChangeLog(ws, role="Developer", node_id="TASK-2", path=path, summary_recent=False)
    log.begin_task("one")
    log.record("write", "a.py", "why")
    log.end_task("x", "done")
    log.begin_task("two")
    log.end_task("x", "done")
    text = path.read_text()
    assert "# task TASK-2 |" in text and "# task TASK-2#1 |" in text
    assert "| role=Developer | task=TASK-2" in text
    assert "Recent tasks" not in log.project_summary()
    old = ChangeLog(ws)
    old.begin_task("req")
    old.end_task(None, "done")
    assert "Recent tasks" in old.project_summary()
