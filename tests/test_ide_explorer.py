"""Explorer endpoints: rename/move, delete, create and change polling stay inside the workspace."""
import os

import pytest

from tests.ide_helpers import run, running


def hdr(base):
    return {"Origin": base}


def test_rename_move_and_refusals(tmp_path):
    ws = tmp_path / "ws"
    (ws / "a" / "sub").mkdir(parents=True)
    (ws / "a" / "f.txt").write_text("x")
    (ws / "dest").mkdir()
    (ws / "taken.txt").write_text("t")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            h = hdr(base)
            async with s.post(base + "/api/fs/rename", json={"from": "a/f.txt", "to": "dest/f.txt"}, headers=h) as r:
                assert r.status == 200 and (await r.json())["path"] == "dest/f.txt"
            async with s.post(base + "/api/fs/rename", json={"from": "a", "to": "a/sub/a"}, headers=h) as r:
                assert r.status == 400 and (await r.json())["error"] == "invalid"
            async with s.post(base + "/api/fs/rename", json={"from": "a", "to": "a"}, headers=h) as r:
                assert r.status in (400, 409)
            async with s.post(base + "/api/fs/rename", json={"from": "dest/f.txt", "to": "taken.txt"}, headers=h) as r:
                assert r.status == 409
            async with s.post(base + "/api/fs/rename", json={"from": "missing", "to": "z"}, headers=h) as r:
                assert r.status == 404
            async with s.post(base + "/api/fs/rename", json={"from": ".", "to": "z"}, headers=h) as r:
                assert r.status == 403
    run(go())
    assert (ws / "dest" / "f.txt").read_text() == "x" and (ws / "a" / "sub").is_dir()


@pytest.mark.parametrize("src,dst", [("a.txt", "../x.txt"), ("a.txt", "d/../../x.txt"), ("a.txt", "/tmp/x.txt"),
                                    ("../a.txt", "b.txt"), ("a.txt", "link_out/x.txt"), ("link_out/secret.txt", "b.txt")])
def test_rename_traversal_and_symlink_escape(tmp_path, src, dst):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("a")
    os.symlink(outside, ws / "link_out")

    async def go():
        async with (
            running(tmp_path) as (_server, s, base),
            s.post(base + "/api/fs/rename", json={"from": src, "to": dst}, headers=hdr(base)) as r,
        ):
            assert r.status in (400, 403)
    run(go())
    assert (outside / "secret.txt").read_text() == "secret" and not (outside / "x.txt").exists()
    assert (ws / "a.txt").exists() and not (tmp_path / "x.txt").exists()


def test_protected_dirs_refuse_create_rename_delete_both_ways(tmp_path):
    ws = tmp_path / "ws"
    (ws / ".factory").mkdir(parents=True)
    (ws / ".factory" / "state.md").write_text("s")
    (ws / ".agent").mkdir()
    (ws / "ok.txt").write_text("o")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            h = hdr(base)
            for body in ({"from": ".factory/state.md", "to": "moved.md"}, {"from": "ok.txt", "to": ".factory/ok.txt"},
                         {"from": "ok.txt", "to": ".agent/ok.txt"}, {"from": ".factory", "to": "f2"}):
                async with s.post(base + "/api/fs/rename", json=body, headers=h) as r:
                    assert r.status == 403 and (await r.json())["error"] == "read_only", body
            for path in (".factory/state.md", ".factory", ".agent"):
                async with s.delete(base + "/api/fs", params={"path": path}, headers=h) as r:
                    assert r.status == 403, path
            for kind in ("file", "dir"):
                async with s.post(base + "/api/fs/create", json={"path": ".agent/n", "kind": kind}, headers=h) as r:
                    assert r.status == 403
    run(go())
    assert (ws / ".factory" / "state.md").exists() and (ws / ".agent").is_dir() and not (ws / "moved.md").exists()


def test_mkdir_and_delete_traversal(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    ws = tmp_path / "ws"
    ws.mkdir()
    os.symlink(outside, ws / "link_out")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            h = hdr(base)
            for path in ("../newdir", "x/../../newdir", "link_out/newdir", "/abs"):
                async with s.post(base + "/api/fs/create", json={"path": path, "kind": "dir"}, headers=h) as r:
                    assert r.status in (400, 403), path
            for path in ("../outside", "link_out/keep.txt", "x/../../outside/keep.txt"):
                async with s.delete(base + "/api/fs", params={"path": path}, headers=h) as r:
                    assert r.status in (400, 403, 404), path
            async with s.post(base + "/api/fs/create", json={"path": "good/nested", "kind": "dir"}, headers=h) as r:
                assert r.status == 201
            async with s.post(base + "/api/fs/create", json={"path": "good", "kind": "dir"}, headers=h) as r:
                assert r.status == 409
    run(go())
    assert (outside / "keep.txt").read_text() == "keep" and not (outside / "newdir").exists()
    assert (ws / "good" / "nested").is_dir() and not (tmp_path / "newdir").exists()


def test_mutations_need_origin_and_token(tmp_path):
    (tmp_path / "ws").mkdir()

    async def go():
        async with running(tmp_path) as (_server, s, base):
            calls = [("post", "/api/fs/create", {"json": {"path": "n", "kind": "file"}}),
                     ("post", "/api/fs/rename", {"json": {"from": "n", "to": "m"}}),
                     ("delete", "/api/fs", {"params": {"path": "n"}})]
            for method, url, kw in calls:
                async with getattr(s, method)(base + url, headers={"Origin": "http://evil.example"}, **kw) as r:
                    assert r.status == 403, url
                async with getattr(s, method)(base + url, **kw) as r:   # no Origin header at all
                    assert r.status in (400, 403), url
        async with running(tmp_path, authed=False) as (_server, s, base):
            for method, url, kw in calls + [("get", "/api/fs/changed", {})]:
                async with getattr(s, method)(base + url, headers=hdr(base), **kw) as r:
                    assert r.status == 401, url
    run(go())
    assert not (tmp_path / "ws" / "n").exists()


def test_changed_polling_reports_only_changed_dirs_and_validates(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    ws = tmp_path / "ws"
    (ws / "a").mkdir(parents=True)
    (ws / "b").mkdir()
    os.symlink(outside, ws / "link_out")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            async def poll(since, dirs):
                async with s.get(base + "/api/fs/changed", params={"since": str(since), "dirs": dirs}) as r:
                    return r.status, await r.json()
            st, first = await poll(0, ".,a,b")
            assert st == 200 and first["changed"] == []
            (ws / "a" / "new.txt").write_text("n")
            st, second = await poll(first["token"], ".,a,b")
            assert second["changed"] == ["a"] and second["token"] > first["token"]
            st, third = await poll(second["token"], ".,a,b")
            assert third["changed"] == []
            (ws / "b").rmdir()
            st, gone = await poll(third["token"], "b")
            assert st == 200 and gone["changed"] == ["b"]
            for bad, status in (("../outside", 403), ("link_out", 403), ("/etc", 400), ("a/../../outside", 403)):
                st, _body = await poll(0, bad)
                assert st == status, bad
            st, _body = await poll(0, ",".join(f"d{i}" for i in range(51)))
            assert st == 400
            async with s.get(base + "/api/fs/changed", params={"since": "abc"}) as r:
                assert r.status == 400
    run(go())
