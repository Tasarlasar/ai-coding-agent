import os

import pytest

from agent.ide.watcher import Watcher
from agent.workspace import Workspace
from tests.ide_helpers import run, running


def hdr(base):
    return {"Origin": base}


def test_full_file_cycle(tmp_path):
    async def go():
        async with running(tmp_path) as (_server, s, base):
            h = hdr(base)
            async with s.post(base + "/api/fs/create", json={"path": "src/a.py", "kind": "file"}, headers=h) as r:
                assert r.status == 201
            async with s.post(base + "/api/fs/create", json={"path": "src/a.py", "kind": "file"}, headers=h) as r:
                assert r.status == 409
            async with s.get(base + "/api/file", params={"path": "src/a.py"}) as r:
                etag = (await r.json())["etag"]
            async with s.put(base + "/api/file", json={"path": "src/a.py", "content": "x = 1\r\n", "if_match": etag}, headers=h) as r:
                assert r.status == 200
            assert (tmp_path / "ws/src/a.py").read_bytes() == b"x = 1\r\n"  # line endings kept
            async with s.put(base + "/api/file", json={"path": "src/a.py", "content": "y", "if_match": etag}, headers=h) as r:
                assert r.status == 409 and "current_etag" in await r.json()
            async with s.get(base + "/api/file", params={"path": "src/a.py"}) as r:
                body = await r.json()
                assert body["language"] == "python" and body["content"] == "x = 1\r\n"
            async with s.post(base + "/api/fs/rename", json={"from": "src/a.py", "to": "src/b.py"}, headers=h) as r:
                assert r.status == 200
            async with s.get(base + "/api/tree", params={"path": "src"}) as r:
                assert [e["name"] for e in (await r.json())["entries"]] == ["b.py"]
            async with s.delete(base + "/api/fs", params={"path": "src/b.py"}, headers=h) as r:
                assert r.status == 200
            async with s.delete(base + "/api/fs", params={"path": "src/b.py"}, headers=h) as r:
                assert r.status == 404
    run(go())


def test_tree_order_hidden_and_readonly(tmp_path):
    ws = tmp_path / "ws"
    for d in (".git", "zdir", "Adir", ".factory", "node_modules"):
        (ws / d).mkdir(parents=True)
    (ws / "b.txt").write_text("x")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            async with s.get(base + "/api/tree") as r:
                entries = (await r.json())["entries"]
            assert [e["name"] for e in entries] == [".factory", "Adir", "zdir", "b.txt"]
            assert entries[0]["readonly"] is True
            async with s.get(base + "/api/tree", params={"hidden": "1"}) as r:
                assert ".git" in [e["name"] for e in (await r.json())["entries"]]
    run(go())


@pytest.mark.parametrize("path,status,code", [
    ("../x", 403, "path_escape"), ("a/../../x", 403, "path_escape"), ("/etc/passwd", 400, "invalid_path"),
    ("C:\\x", 400, "invalid_path"), ("a\0b", 400, "invalid_path"), ("link_out/secret.txt", 403, "path_escape"),
    ("link_out", 403, "path_escape"),
])
def test_path_safety_table(tmp_path, path, status, code):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    ws = tmp_path / "ws"
    ws.mkdir()
    os.symlink(outside, ws / "link_out")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            h = hdr(base)
            async with s.get(base + "/api/file", params={"path": path}) as r:
                assert (r.status, (await r.json())["error"]) == (status, code)
            async with s.get(base + "/api/tree", params={"path": path}) as r:
                assert r.status == status
            async with s.put(base + "/api/file", json={"path": path, "content": "x"}, headers=h) as r:
                assert r.status == status
            async with s.post(base + "/api/fs/create", json={"path": path, "kind": "file"}, headers=h) as r:
                assert r.status in (status, 403, 409)  # a symlink itself is a valid, in-workspace name
            async with s.post(base + "/api/fs/rename", json={"from": path, "to": "ok.txt"}, headers=h) as r:
                assert r.status in (status, 403, 404, 200)
    run(go())
    assert (outside / "secret.txt").read_text() == "secret"
    assert not (tmp_path / "ok.txt").exists()


def test_delete_symlink_keeps_target_and_agent_dir_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    ws = tmp_path / "ws"
    (ws / ".agent").mkdir(parents=True)
    os.symlink(outside, ws / "link_out")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            h = hdr(base)
            async with s.delete(base + "/api/fs", params={"path": "link_out"}, headers=h) as r:
                assert r.status == 200
            async with s.put(base + "/api/file", json={"path": ".agent/config.json", "content": "{}"}, headers=h) as r:
                assert r.status == 403 and (await r.json())["error"] == "read_only"
            async with s.post(base + "/api/fs/create", json={"path": ".factory/x", "kind": "file"}, headers=h) as r:
                assert r.status == 403
            async with s.delete(base + "/api/fs", params={"path": "."}, headers=h) as r:
                assert r.status == 403
    run(go())
    assert (outside / "keep.txt").read_text() == "keep" and not (ws / "link_out").exists()


def test_size_and_binary_limits(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "big.txt").write_bytes(b"a" * 2_100_000)
    (ws / "bin.dat").write_bytes(b"ab\0cd")
    (ws / "late_bad.txt").write_bytes(b"a" * 9000 + b"\xff\xfe")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            for name, status, code in (("big.txt", 413, "too_large"), ("bin.dat", 415, "binary"),
                                       ("late_bad.txt", 415, "binary")):
                async with s.get(base + "/api/file", params={"path": name}) as r:
                    assert (r.status, (await r.json())["error"]) == (status, code)
    run(go())


def test_factory_run_id_validation_and_artifacts(tmp_path):
    ws = tmp_path / "ws"
    rid = "20261201-101500-ab12"
    d = ws / ".factory" / "runs" / rid
    (d / "reviews").mkdir(parents=True)
    (d / "spec.md").write_text("---\nid: spec\n---\n# spec\n")
    (d / "notes.txt").write_text("x")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            for bad in ("..%2f..%2fx", "not-a-run", "20261201-101500-AB12"):
                async with s.get(f"{base}/api/factory/runs/{bad}") as r:
                    assert r.status == 400 and (await r.json())["error"] == "invalid_run", bad
            async with s.get(f"{base}/api/factory/runs/{rid}/artifact", params={"name": "spec.md"}) as r:
                assert r.status == 200 and "# spec" in (await r.json())["content"]
            for name in ("../../../etc/passwd", "notes.txt", "reviews/../spec.md", "secret.md"):
                async with s.get(f"{base}/api/factory/runs/{rid}/artifact", params={"name": name}) as r:
                    assert r.status in (400, 404), name
            async with s.get(f"{base}/api/factory/runs/{rid}") as r:
                snap = await r.json()
                assert r.status == 200 and snap["run_id"] == rid and snap["trace"] == []
            async with s.get(base + "/api/factory/runs") as r:
                assert [x["run_id"] for x in (await r.json())["runs"]] == [rid]
    run(go())


def test_changes_http_round_trip(tmp_path):
    from agent.config import load_settings
    from agent.tools import ToolContext, build_tools

    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = server.config.workspace
            (ws.root / "f.txt").write_text("a\nb\nc\nd\ne\nf\ng\n")
            tools = server.services.changes.wrap_tools(build_tools())
            ctx = ToolContext(ws, load_settings(ws.root).settings)
            tools["write_file"].run({"path": "f.txt", "content": "a\nB\nc\nd\ne\nF\ng\n", "reason": "x"}, ctx)
            async with s.get(base + "/api/changes") as r:
                cid = (await r.json())["changes"][0]["id"]
            async with s.post(f"{base}/api/changes/{cid}/hunks", json={"decisions": {"0": "reject"}}, headers=hdr(base)) as r:
                assert r.status == 200
            assert (ws.root / "f.txt").read_text() == "a\nb\nc\nd\ne\nF\ng\n"
            async with s.post(f"{base}/api/changes/{cid}/hunks", json={"decisions": {"9": "reject"}}, headers=hdr(base)) as r:
                assert r.status == 400
    run(go())


def test_watcher_detects_external_change(tmp_path):
    ws = Workspace.validate(str(tmp_path))
    (tmp_path / "a.txt").write_text("1")
    w = Watcher(ws)
    w.set_paths(["a.txt", ".", "../escape"])
    assert w.scan() == []
    (tmp_path / "a.txt").write_text("22")
    (tmp_path / "new.txt").write_text("n")
    assert set(w.scan()) == {"a.txt", "."}
    assert w.scan() == []
