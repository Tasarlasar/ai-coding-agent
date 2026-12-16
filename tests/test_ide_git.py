"""Source control endpoints on a temp repo: status, stage, diff, commit, discard, path safety, and the Python syntax check."""
import shutil
import subprocess

import pytest

from agent.ide.git import GitService, check_python
from tests.ide_helpers import run, running

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
ID = {"GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com"}
def hdr(base):
    return {"Origin": base}
def g(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True, env={**__import__("os").environ, **ID}).stdout
def repo(tmp_path):
    root = tmp_path / "ws"
    root.mkdir(exist_ok=True)
    g(root, "init", "-q", "-b", "main")
    (root / "a.txt").write_text("one\n")
    (root / "b.txt").write_text("keep\n")
    g(root, "add", "."); g(root, "commit", "-q", "-m", "init")
    return root
async def post(s, base, path, **body):
    async with s.post(base + path, json=body, headers=hdr(base)) as r:
        return r.status, await r.json()
async def get(s, base, path):
    async with s.get(base + path) as r:
        return r.status, await r.json()
@pytest.fixture(autouse=True)
def identity(monkeypatch):
    for k, v in ID.items():
        monkeypatch.setenv(k, v)
def test_status_stage_diff_commit_branch(tmp_path):
    async def go():
        root = repo(tmp_path)
        async with running(tmp_path) as (_srv, s, base):
            (root / "a.txt").write_text("one\ntwo\n")
            (root / "new.txt").write_text("n\n")
            (root / "b.txt").unlink()
            st, d = await get(s, base, "/api/git/status")
            by = {f["path"]: f for f in d["files"]}
            assert d["repo"] and d["branch"] == "main"
            assert by["a.txt"]["worktree"] == "M" and by["new.txt"]["untracked"] and by["b.txt"]["worktree"] == "D"
            st, d = await get(s, base, "/api/git/diff?path=a.txt")
            assert d["original"] == "one\n" and d["modified"] == "one\ntwo\n" and not d["binary"]
            st, d = await get(s, base, "/api/git/diff?path=new.txt")
            assert d["original"] == "" and d["new"]
            st, d = await get(s, base, "/api/git/diff?path=b.txt")
            assert d["original"] == "keep\n" and d["deleted"]
            assert (await post(s, base, "/api/git/stage", paths=["a.txt", "new.txt"]))[0] == 200
            st, d = await get(s, base, "/api/git/status")
            by = {f["path"]: f for f in d["files"]}
            assert by["a.txt"]["index"] == "M" and by["new.txt"]["index"] == "A"
            st, d = await get(s, base, "/api/git/diff?path=a.txt&staged=1")
            assert d["modified"] == "one\ntwo\n"
            assert (await post(s, base, "/api/git/unstage", paths=["new.txt"]))[0] == 200
            st, d = await get(s, base, "/api/git/status")
            assert {f["path"]: f for f in d["files"]}["new.txt"]["untracked"]
            st, d = await post(s, base, "/api/git/commit", message="second; $(touch pwn) `x`")
            assert st == 200 and d["commit"]
            assert g(root, "log", "-1", "--format=%s").strip() == "second; $(touch pwn) `x`"
            assert not (root / "pwn").exists()
            st, d = await post(s, base, "/api/git/commit", message="again")
            assert st == 409 and d["error"] == "nothing_to_commit"
            st, d = await get(s, base, "/api/git/branch")
            assert d["branch"] == "main" and "main" in d["branches"]
    run(go())
def test_commit_validation_and_identity(tmp_path, monkeypatch):
    async def go():
        root = repo(tmp_path)
        async with running(tmp_path) as (_srv, s, base):
            (root / "a.txt").write_text("x\n")
            await post(s, base, "/api/git/stage", paths=["a.txt"])
            for bad in ("", "   ", None, 5, "x" * 5001, "a\0b"):
                st, d = await post(s, base, "/api/git/commit", message=bad)
                assert st == 400, bad
            for k in ID:
                monkeypatch.delenv(k)
            monkeypatch.setenv("HOME", str(tmp_path / "nohome"))
            monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
            monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
            monkeypatch.setenv("EMAIL", "")
            st, d = await post(s, base, "/api/git/commit", message="m")
            if st != 200:   # a machine-wide identity could still make the commit succeed
                assert d["error"] == "no_identity"
    run(go())
def test_discard_needs_confirm_and_untracked_clean(tmp_path):
    async def go():
        root = repo(tmp_path)
        async with running(tmp_path) as (_srv, s, base):
            (root / "a.txt").write_text("changed\n")
            (root / "tmp.txt").write_text("u\n")
            (root / "dir").mkdir(); (root / "dir" / "f.txt").write_text("u\n")
            for conf in (None, False, "true", 1):
                st, d = await post(s, base, "/api/git/discard", paths=["a.txt"], confirm=conf)
                assert st == 400 and d["error"] == "confirm_required"
            assert (root / "a.txt").read_text() == "changed\n"
            assert (await post(s, base, "/api/git/discard", paths=["a.txt", "tmp.txt", "dir/f.txt"], confirm=True))[0] == 200
            assert (root / "a.txt").read_text() == "one\n"
            assert not (root / "tmp.txt").exists() and not (root / "dir" / "f.txt").exists()
            for p in (".git/config", ".factory/x", ".agent/x"):
                st, d = await post(s, base, "/api/git/discard", paths=[p], confirm=True)
                assert st == 403
    run(go())
def test_hostile_paths(tmp_path):
    async def go():
        root = repo(tmp_path)
        outside = tmp_path / "outside.txt"
        outside.write_text("secret")
        async with running(tmp_path) as (_srv, s, base):
            for name in ("-rf", "--force", "-A", "a b;touch pwn", "$(touch pwn)", "`touch pwn`", "x|y&z", "*", ":(top)a.txt", "'q'"):
                (root / name).write_text("data\n")
                st, d = await post(s, base, "/api/git/stage", paths=[name])
                assert st == 200, (name, d)
            st, d = await get(s, base, "/api/git/status")
            staged = {f["path"] for f in d["files"] if f["index"] == "A"}
            assert {"-rf", "--force", "-A", "a b;touch pwn", "*", ":(top)a.txt"} <= staged
            assert not (root / "pwn").exists()
            assert (await post(s, base, "/api/git/unstage", paths=["-rf"]))[0] == 200
            assert (await post(s, base, "/api/git/unstage", paths=["*"]))[0] == 200   # literal, not a glob
            st, d = await get(s, base, "/api/git/status")
            assert {f["path"]: f for f in d["files"]}["--force"]["index"] == "A"
            st, d = await get(s, base, "/api/git/diff?path=--force")
            assert st == 200 and d["modified"] == "data\n"
            bad = ["../outside.txt", str(outside), "/etc/passwd", "a/../../outside.txt", "", ".", "..", "C:/x", "a\0b", 5, None, ".git/config", ".git"]
            for p in bad:
                for ep in ("stage", "unstage"):
                    st, d = await post(s, base, f"/api/git/{ep}", paths=[p])
                    assert st in (400, 403), (ep, p, st)
                st, d = await post(s, base, "/api/git/discard", paths=[p], confirm=True)
                assert st in (400, 403), p
            for q in ("../outside.txt", "/etc/passwd", ".git/config", ""):
                st, d = await get(s, base, "/api/git/diff?path=" + q)
                assert st in (400, 403), q
            for body in ({"paths": "a.txt"}, {"paths": []}, {"paths": ["a"] * 501}, {}):
                assert (await post(s, base, "/api/git/stage", **body))[0] == 400
            assert outside.read_text() == "secret"
    run(go())
def test_symlink_escape_refused(tmp_path):
    async def go():
        root = repo(tmp_path)
        (tmp_path / "out").mkdir()
        (tmp_path / "out" / "f.txt").write_text("x")
        (root / "link").symlink_to(tmp_path / "out")
        async with running(tmp_path) as (_srv, s, base):
            for p in ("link/f.txt", "link"):
                st, _d = await post(s, base, "/api/git/stage", paths=[p])
                assert st == 400, p
    run(go())
def test_binary_and_large_diff(tmp_path):
    async def go():
        root = repo(tmp_path)
        (root / "bin.dat").write_bytes(b"\0\1\2")
        (root / "big.txt").write_text("x" * 2_100_000)
        async with running(tmp_path) as (_srv, s, base):
            st, d = await get(s, base, "/api/git/diff?path=bin.dat")
            assert d["binary"] is True
            st, d = await get(s, base, "/api/git/diff?path=big.txt")
            assert st == 413
    run(go())
def test_not_a_repo_and_nested_workspace(tmp_path):
    async def go():
        async with running(tmp_path) as (_srv, s, base):
            st, d = await get(s, base, "/api/git/status")
            assert st == 200 and d["repo"] is False
            for ep, body in (("stage", {"paths": ["a"]}), ("commit", {"message": "m"}), ("unstage", {"paths": ["a"]})):
                st, d = await post(s, base, f"/api/git/{ep}", **body)
                assert st == 409 and d["error"] == "not_a_repo"
            assert (await get(s, base, "/api/git/branch"))[0] == 409
    run(go())
    async def nested():   # the workspace is a subfolder of a repository: treated as not a repo
        sub = tmp_path / "parent"
        sub.mkdir()
        g(sub, "init", "-q")
        (sub / "ws").mkdir()
        svc = GitService(__import__("agent.workspace", fromlist=["Workspace"]).Workspace.validate(str(sub / "ws")))
        assert svc.status()["repo"] is False
    run(nested())
def test_unborn_repo_and_detached_head(tmp_path):
    async def go():
        root = tmp_path / "ws"
        root.mkdir()
        g(root, "init", "-q", "-b", "trunk")
        (root / "f.txt").write_text("x\n")
        async with running(tmp_path) as (_srv, s, base):
            _st, d = await get(s, base, "/api/git/status")
            assert d["branch"] == "trunk"
            await post(s, base, "/api/git/stage", paths=["f.txt"])
            assert (await post(s, base, "/api/git/unstage", paths=["f.txt"]))[0] == 200
            await post(s, base, "/api/git/stage", paths=["f.txt"])
            assert (await post(s, base, "/api/git/commit", message="first"))[0] == 200
            g(root, "checkout", "-q", "--detach")
            _st, d = await get(s, base, "/api/git/branch")
            assert d["detached"] and len(d["branch"]) >= 7
    run(go())
def test_endpoints_need_auth_and_origin(tmp_path):
    async def go():
        repo(tmp_path)
        async with running(tmp_path, authed=False) as (_srv, s, base):
            for path in ("/api/git/status", "/api/git/branch", "/api/git/diff?path=a.txt"):
                async with s.get(base + path) as r:
                    assert r.status == 401
            for path in ("stage", "unstage", "commit", "discard"):
                async with s.post(base + f"/api/git/{path}", json={}, headers=hdr(base)) as r:
                    assert r.status == 401
            async with s.post(base + "/api/check/python", json={"text": "x"}, headers=hdr(base)) as r:
                assert r.status == 401
        async with (
            running(tmp_path) as (_srv, s, base),
            s.post(base + "/api/git/stage", json={"paths": ["a.txt"]}, headers={"Origin": "http://evil.example"}) as r,
        ):
            assert r.status == 403
    run(go())
def test_check_python_endpoint_and_function(tmp_path):
    assert check_python("x = 1\n") == {"problems": []}
    p = check_python("def f(:\n    pass\n")["problems"]
    assert len(p) == 1 and p[0]["severity"] == "error" and p[0]["line"] == 1 and p[0]["endCol"] > p[0]["col"]
    assert check_python("if x:\npass\n")["problems"][0]["line"] == 2
    assert check_python("a = 1\x00\n")["problems"][0]["severity"] == "error"
    w = check_python("x = '\\d'\n")["problems"]
    assert w and w[0]["severity"] == "warning" and w[0]["line"] == 1
    sentinel = tmp_path / "ran"
    check_python(f"open({str(sentinel)!r}, 'w')\n")
    assert not sentinel.exists()
    async def go():
        async with running(tmp_path) as (_srv, s, base):
            st, d = await post(s, base, "/api/check/python", text="x = (\n")
            assert st == 200 and d["problems"][0]["severity"] == "error"
            assert (await post(s, base, "/api/check/python", text=5))[0] == 400
            assert (await post(s, base, "/api/check/python", text="x" * 1_050_000))[0] == 413
    run(go())
