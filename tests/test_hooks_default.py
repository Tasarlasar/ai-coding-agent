"""Defaults of the additive hooks reproduce the Project 1 behavior."""
import json

from agent import config
from agent.changelog import ChangeLog
from agent.context import ContextManager
from agent.loop import AgentLoop
from agent.permissions import PermissionGate
from agent.providers import Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.tools import build_tools
from agent.workspace import Workspace


def _run(tmp_path, **kw):
    events = []
    settings = config.load_settings(tmp_path, {"permissions": {"write": "allow"}}).settings
    ws = Workspace.validate(str(tmp_path))
    args = {"path": "a.txt", "content": "x", "reason": "r"}
    prov = FakeProvider([Response(tool_calls=[ToolCall("c1", "write_file", args, json.dumps(args))]),
                         Response(text="done")])
    loop = AgentLoop(prov, build_tools(), ws, settings,
                     PermissionGate(settings, lambda p: "no", set(), ws),
                     ContextManager(prov, settings), ChangeLog(ws),
                     lambda k, t: events.append((k, t)), **kw)
    res = loop.run_task("t")
    return res, events


def test_default_loop_events_unchanged(tmp_path):
    res, events = _run(tmp_path)
    assert res.outcome == "done"
    assert [k for k, _ in events][:3] == ["tool", "result", "assistant"]


def test_changelog_default_lines_have_no_role(tmp_path):
    ws = Workspace.validate(str(tmp_path))
    log = ChangeLog(ws)
    log.begin_task("req")
    log.record("write", "a.py", "why")
    line = log.path.read_text().splitlines()[1]
    assert line.count("|") == 3 and "role=" not in line


def test_gate_without_scope_unchanged(tmp_path):
    settings = config.load_settings(tmp_path, {"permissions": {"write": "allow"}}).settings
    gate = PermissionGate(settings, lambda p: "no", set(), Workspace.validate(str(tmp_path)))
    assert gate.scope is None
    assert gate.check(build_tools()["write_file"], {"path": "a.txt", "content": ""}) == (True, "")
