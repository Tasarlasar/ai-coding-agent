import json
import threading

from agent import config
from agent.factory.roles import ROLES
from agent.factory.store import RunStore
from agent.factory.tools_for_role import tools_for_role
from agent.tools import ToolContext
from agent.workspace import Workspace


def setup(tmp_path, role):
    store = RunStore.create(tmp_path)
    ws = Workspace.validate(str(tmp_path))
    ctx = ToolContext(ws, config.load_settings(tmp_path).settings)
    return store, tools_for_role(ROLES[role], store), ctx


def test_only_allowed_tools(tmp_path):
    _, tools, _ = setup(tmp_path, "Analyst")
    assert set(tools) == {"read_file", "list_dir", "search", "write_file", "unknown"}
    _, tools, _ = setup(tmp_path, "Developer")
    assert "run_shell" in tools and "edit_file" in tools
    _, tools, _ = setup(tmp_path, "Reviewer")
    assert set(tools) == {"read_file", "list_dir", "search", "write_file"}


def test_run_artifact_ownership_and_edit(tmp_path):
    store, tools, ctx = setup(tmp_path, "Tester")
    rel = f".factory/runs/{store.run_id}/"
    r = tools["write_file"].run({"path": rel + "spec.md", "content": "x"}, ctx)
    assert not r.ok and r.content == "ERROR: Tester does not own spec.md"
    assert not (store.dir / "spec.md").exists()
    r = tools["write_file"].run({"path": rel + "tests.md", "content": "---\nid: t\n---\nhello\n"}, ctx)
    assert r.ok and "updated:" in store.read("tests.md")
    r = tools["edit_file"].run({"path": rel + "tests.md", "old_text": "hello", "new_text": "bye"}, ctx)
    assert r.ok and "bye" in store.read("tests.md") and "updated:" in store.read("tests.md")
    store.write_artifact("spec.md", "---\nid: s\n---\nbody\n", "Analyst")
    before = store.read("spec.md")
    r = tools["edit_file"].run({"path": rel + "spec.md", "old_text": "body", "new_text": "x"}, ctx)
    assert r.content == "ERROR: Tester does not own spec.md" and store.read("spec.md") == before
    r = tools["write_file"].run({"path": rel + "status.md", "content": "x"}, ctx)
    assert not r.ok
    r = tools["write_file"].run({"path": ".factory/runs/other/spec.md", "content": "x"}, ctx)
    assert not r.ok


def test_reader_never_sees_partial_edit(tmp_path):
    store, tools, ctx = setup(tmp_path, "Tester")
    rel = f".factory/runs/{store.run_id}/tests.md"
    base = "---\nid: t\n---\n" + "line\n" * 500
    tools["write_file"].run({"path": rel, "content": base}, ctx)
    stop, bad = threading.Event(), []

    def reader():
        while not stop.is_set():
            text = store.read("tests.md")
            if not text.startswith("---") or text.count("line") != 500 and text.count("LINE") + text.count("line") != 500:
                bad.append(len(text))
    t = threading.Thread(target=reader)
    t.start()
    for i in range(40):
        tools["edit_file"].run({"path": rel, "old_text": "line\n" if i % 2 == 0 else "LINE\n", "new_text": "LINE\n" if i % 2 == 0 else "line\n"}, ctx)
    stop.set(); t.join()
    assert not bad


def test_agent_dir_and_symlink_guards(tmp_path):
    store, tools, ctx = setup(tmp_path, "Developer")
    assert "reserved" in tools["write_file"].run({"path": ".agent/x", "content": "x"}, ctx).content
    assert "reserved" in tools["edit_file"].run({"path": ".agent/x", "old_text": "a", "new_text": "b"}, ctx).content
    outside = tmp_path.parent / "o.txt"
    outside.write_text("s")
    (tmp_path / "link").symlink_to(outside)
    assert "escapes" in tools["write_file"].run({"path": "link", "content": "x"}, ctx).content
    assert "exceeds" in tools["write_file"].run({"path": "big", "content": "x" * 1_000_001}, ctx).content


def test_unknown_tool_length_caps_and_record(tmp_path):
    store, tools, ctx = setup(tmp_path, "Analyst")
    assert tools["unknown"].run({"question": "q" * 301, "default": "d"}, ctx).content == "ERROR: question exceeds 300 characters"
    assert tools["unknown"].run({"question": "q", "default": "d" * 201}, ctx).content == "ERROR: default exceeds 200 characters"
    assert store.open_unknowns() == []
    assert tools["unknown"].run({"question": "which?", "default": "x"}, ctx).content == "recorded UNKNOWN-1"
    assert json.dumps(tools["unknown"].schema)
