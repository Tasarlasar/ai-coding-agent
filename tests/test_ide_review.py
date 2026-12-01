"""Review modes (supervised / auto) for chat and factory writes, and what reject means for factory writes."""
import asyncio
import json
import shutil
import subprocess
import threading
import pytest
from agent.factory.stub_scripts import StubProviderFactory
from agent.ide.changes import ChangeStore
from agent.ide.files import FileError, FileService
from agent.providers import Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.tools import ToolContext, build_tools
from agent.workspace import Workspace
from tests.ide_helpers import connect, is_event, run, running, send, until
def call(i, name, **a):
    return ToolCall(f"c{i}", name, a, json.dumps(a))
@pytest.fixture
def store(tmp_path):
    ws = Workspace.validate(str(tmp_path))
    return ChangeStore(FileService(ws)), ws
def _write(tools, ws, path, content):
    from agent.config import load_settings
    return tools["write_file"].run({"path": path, "content": content, "reason": "x"},
                                   ToolContext(ws, load_settings(ws.root).settings))
# ---- unit: modes and status ----
def test_supervised_records_are_pending_until_every_hunk_is_decided(store, tmp_path):
    cs, ws = store
    (tmp_path / "f.txt").write_text("a\nb\nc\nd\ne\nf\ng\n")
    _write(cs.wrap_tools(build_tools(), "Developer", "TASK-1", "supervised", "run-1"), ws, "f.txt", "a\nB\nc\nd\ne\nF\ng\n")
    rec = cs.list()[0]
    assert rec.mode == "supervised" and rec.to_json()["status"] == "pending" and cs.pending_count() == 1
    cs.decide(rec.id, {"0": "accept"})
    assert rec.to_json()["status"] == "pending"
    cs.decide(rec.id, {"1": "accept"})
    assert rec.to_json()["status"] == "reviewed" and cs.pending_count() == 0
def test_auto_records_are_applied_and_never_pending_but_can_still_be_undone(store, tmp_path):
    cs, ws = store
    _write(cs.wrap_tools(build_tools(), None, "chat-1", "auto", "chat-1"), ws, "n.txt", "hi\n")
    rec = cs.list()[0]
    assert rec.to_json()["status"] == "applied" and cs.pending_count() == 0 and (tmp_path / "n.txt").exists()
    cs.decide(rec.id, {"0": "reject"})
    assert not (tmp_path / "n.txt").exists()
def test_invalid_mode_is_refused(store):
    with pytest.raises(ValueError):
        store[0].wrap_tools(build_tools(), None, None, "yolo")
def test_accept_only_decisions_never_conflict_or_touch_the_disk(store, tmp_path):
    cs, ws = store
    _write(cs.wrap_tools(build_tools()), ws, "a.txt", "1\n")
    rec = cs.list()[0]
    (tmp_path / "a.txt").write_text("user edit\n")
    cs.decide(rec.id, {"0": "accept"})            # accepting a changed file is fine
    assert (tmp_path / "a.txt").read_text() == "user edit\n"
    with pytest.raises(FileError) as err:
        cs.decide(rec.id, {"0": "reject"})
    assert err.value.code == "conflict"
def test_accept_pending_accepts_only_undecided_hunks(store, tmp_path):
    cs, ws = store
    (tmp_path / "f.txt").write_text("a\nb\nc\nd\ne\nf\ng\n")
    tools = cs.wrap_tools(build_tools(), None, None, "supervised", "r")
    _write(tools, ws, "f.txt", "a\nB\nc\nd\ne\nF\ng\n")
    _write(tools, ws, "g.txt", "x\n")
    first = cs.list()[1]
    cs.decide(first.id, {"1": "reject"})          # reject F on the older record? newer exists only for same path; g differs
    assert (tmp_path / "f.txt").read_text() == "a\nB\nc\nd\ne\nf\ng\n"
    done = cs.accept_pending()
    assert {r.path for r in done} == {"f.txt", "g.txt"}
    assert first.decisions == {0: "accept", 1: "reject"} and cs.pending_count() == 0
def test_factory_record_cannot_be_rejected_while_the_run_is_active(store, tmp_path):
    cs, ws = store
    active = [True]
    cs.run_active = lambda: active[0]
    _write(cs.wrap_tools(build_tools(), "Developer", "TASK-1", "supervised", "20261201-101500-ab12"), ws, "m.py", "x = 1\n")
    rec = cs.list()[0]
    cs.decide(rec.id, {"0": "accept"})            # accepting is always allowed
    with pytest.raises(FileError) as err:
        cs.decide(rec.id, {"0": "reject"})
    assert err.value.status == 409 and err.value.code == "run_active" and (tmp_path / "m.py").exists()
    active[0] = False
    cs.decide(rec.id, {"0": "reject"})
    assert not (tmp_path / "m.py").exists()
def test_chat_records_are_not_blocked_by_the_factory_flag(store, tmp_path):
    cs, ws = store
    cs.run_active = lambda: True
    _write(cs.wrap_tools(build_tools(), None, "chat-1", "supervised", "chat-1"), ws, "c.txt", "x\n")
    cs.decide(cs.list()[0].id, {"0": "reject"})
    assert not (tmp_path / "c.txt").exists()
def test_mark_committed_flags_only_the_matching_records(store, tmp_path):
    cs, ws = store
    _write(cs.wrap_tools(build_tools(), "Developer", "TASK-1", "supervised", "r1"), ws, "one.py", "1\n")
    _write(cs.wrap_tools(build_tools(), "Developer", "TASK-2", "supervised", "r1"), ws, "two.py", "2\n")
    cs.mark_committed("r1", "TASK-1", ["one.py", "two.py"], "abcdef1234567890")
    by = {r.path: r for r in cs.list()}
    assert by["one.py"].committed == "abcdef123456" and by["two.py"].committed is None
def test_parallel_wrapped_writes_to_different_files_are_all_recorded(store, tmp_path):
    cs, ws = store
    tools = cs.wrap_tools(build_tools(), "Developer", "T", "supervised", "r")
    threads = [threading.Thread(target=_write, args=(tools, ws, f"p{i}.txt", f"{i}\n")) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(r.path for r in cs.list()) == sorted(f"p{i}.txt" for i in range(8))
    assert all(r.before == "" and r.after == f"{r.path[1]}\n" for r in cs.list())
# ---- integration: a real stub factory run through the IDE ----
async def _factory_run(ws, send_data):
    await send(ws, "factory.start", {"idea": "a text statistics tool", "yes_checkpoints": True, **send_data}, "f")
    await until(ws, is_event("run_finished"), 120)
    await until(ws, is_event("factory_idle"), 30)
def test_supervised_factory_writes_become_reviewable_hunks_and_reject_reverts(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await _factory_run(ws, {"review_mode": "supervised"})
            async with s.get(base + "/api/changes") as r:
                changes = (await r.json())["changes"]
            roles = {c["role"] for c in changes}
            assert {"Developer", "Tester", "Writer"} <= roles
            bad = [c for c in changes if not (c["mode"] == "supervised" and c["status"] == "pending" and c["run_id"])]
            assert not bad, [(c["path"], c["status"], c["hunks"]) for c in bad]
            assert all(not c["path"].startswith((".factory", ".agent")) for c in changes)
            dev = next(c for c in changes if c["role"] == "Developer")
            root = server.config.workspace.root
            assert (root / dev["path"]).exists()
            # reject a created file after the run finished: it is removed, the rest stays
            async with s.post(f"{base}/api/changes/{dev['id']}/hunks", json={"decisions": {"0": "reject"}},
                              headers={"Origin": base}) as r:
                assert r.status == 200, await r.text()
                assert (await r.json())["decisions"] == {"0": "reject"}
            assert not (root / dev["path"]).exists()
            async with s.post(base + "/api/changes/accept_all", json={}, headers={"Origin": base}) as r:
                body = await r.json()
                assert body["pending"] == 0 and dev["id"] not in body["accepted"] and body["accepted"]
            async with s.get(base + "/api/changes") as r:
                assert all(c["status"] in ("reviewed", "applied") for c in (await r.json())["changes"])
            async with s.post(base + "/api/changes/accept_all", json={"ids": ["x"]}, headers={"Origin": base}) as r:
                assert r.status == 400
    run(go())
def test_auto_mode_factory_writes_are_recorded_but_not_pending(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await _factory_run(ws, {"review_mode": "auto"})
            async with s.get(base + "/api/changes") as r:
                changes = (await r.json())["changes"]
            assert changes and all(c["mode"] == "auto" and c["status"] == "applied" for c in changes)
            assert server.services.changes.pending_count() == 0
    run(go())
def test_reject_is_refused_while_the_run_is_still_going_and_parallel_ownership_holds(tmp_path):
    release = threading.Event()
    seen = threading.Event()
    def hook(role, node):
        if role == "Tester":                 # the Developers have written by now; hold the run open
            seen.set()
            release.wait(30)
    async def go():
        async with running(tmp_path, provider_factory=StubProviderFactory(before_call=hook)) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "factory.start", {"idea": "x", "yes_checkpoints": True, "review_mode": "supervised"}, "f")
            for _ in range(600):
                if seen.is_set():
                    break
                await asyncio.sleep(0.05)
            assert seen.is_set()
            # the Tester starts while Developers may still be writing (parallel
            # pipeline); poll briefly for the first Developer change record
            devs = []
            for _ in range(600):
                async with s.get(base + "/api/changes") as r:
                    devs = [c for c in (await r.json())["changes"] if c["role"] == "Developer"]
                if devs:
                    break
                await asyncio.sleep(0.05)
            assert devs
            async with s.post(f"{base}/api/changes/{devs[0]['id']}/hunks", json={"decisions": {"0": "reject"}},
                              headers={"Origin": base}) as r:
                assert r.status == 409 and (await r.json())["error"] == "run_active"
            async with s.post(f"{base}/api/changes/{devs[0]['id']}/hunks", json={"decisions": {"0": "accept"}},
                              headers={"Origin": base}) as r:
                assert r.status == 200
            release.set()
            await until(ws, is_event("run_finished"), 120)
            await until(ws, is_event("factory_idle"), 30)
    run(go())
def test_factory_wrapper_keeps_scopes_and_artifacts_out_of_the_review(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await _factory_run(ws, {})
            async with s.get(base + "/api/changes") as r:
                changes = (await r.json())["changes"]
            by_role = {}
            for c in changes:
                by_role.setdefault(c["role"], []).append(c["path"])
            assert all(p.startswith("tests/") for p in by_role["Tester"])
            assert all(p.startswith("docs/") or p == "README.md" for p in by_role["Writer"])
            assert not any(p.startswith("tests/") or p.startswith("docs/") for p in by_role["Developer"])
            events = server.services.factory.runner.bus.since(0)
            assert not [e for e in events if e.type == "scope_violation"]
    run(go())
@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_commit_is_marked_and_reject_leaves_history_alone(tmp_path):
    async def go():
        root = tmp_path / "ws"
        root.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        async with running(tmp_path) as (server, s, base):
            server.services.factory  # settings: commit each task
            from agent.factory.config import save_factory_setting
            save_factory_setting("global", "git_commits", True, root)
            ws = await connect(s, base)
            await _factory_run(ws, {})
            async with s.get(base + "/api/changes") as r:
                changes = (await r.json())["changes"]
            dev = [c for c in changes if c["role"] == "Developer"]
            assert dev and all(c["committed"] for c in dev)
            before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout
            async with s.post(f"{base}/api/changes/{dev[0]['id']}/hunks", json={"decisions": {"0": "reject"}},
                              headers={"Origin": base}) as r:
                assert r.status == 200
            after = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout
            assert before == after                       # history untouched
            status = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True).stdout
            assert dev[0]["path"] in status               # the revert is an uncommitted working-tree change
    run(go())
# ---- chat honours the mode ----
def test_chat_mode_decides_pending_or_applied(tmp_path):
    writer = [Response(tool_calls=[call(1, "write_file", path="a.txt", content="x\n", reason="r")]), Response(text="done")]
    async def go(mode):
        async with running(tmp_path / mode, chat_provider_factory=lambda st, key: FakeProvider(list(writer))) as (server, s, base):
            server.services.session_allow.add("write")
            ws = await connect(s, base)
            await send(ws, "chat.send", {"text": "x", "review_mode": mode})
            await until(ws, is_event("done"))
            async with s.get(base + "/api/changes") as r:
                return (await r.json())["changes"]
    (tmp_path / "supervised").mkdir(); (tmp_path / "auto").mkdir()
    sup = run(go("supervised"))
    auto = run(go("auto"))
    assert [(c["mode"], c["status"]) for c in sup] == [("supervised", "pending")]
    assert [(c["mode"], c["status"]) for c in auto] == [("auto", "applied")]
def test_bad_review_mode_is_rejected_over_the_socket(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            await send(ws, "chat.send", {"text": "x", "review_mode": "yolo"}, "a")
            assert (await until(ws, lambda f: f.get("id") == "a"))[-1]["code"] == "invalid"
            await send(ws, "factory.start", {"idea": "x", "review_mode": "yolo"}, "b")
            assert (await until(ws, lambda f: f.get("id") == "b"))[-1]["code"] == "invalid"
    run(go())
