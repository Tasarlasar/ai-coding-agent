"""Find in files and the file index: options, limits, ignore rules, symlinks and authentication."""
import os

import pytest

from agent.ide import search as S
from agent.ide.files import FileError
from agent.workspace import Workspace
from tests.ide_helpers import run, running


def hdr(base):
    return {"Origin": base}


def make(tmp_path):
    ws = tmp_path / "ws"
    (ws / "src").mkdir(parents=True)
    (ws / ".git").mkdir()
    (ws / "node_modules" / "m").mkdir(parents=True)
    (ws / ".venv").mkdir()
    (ws / "src" / "a.py").write_text("def Foo():\n    return foobar + foo\n")
    (ws / "src" / "b.txt").write_text("nothing\nFOO here\n")
    (ws / ".git" / "config").write_text("foo")
    (ws / "node_modules" / "m" / "i.js").write_text("foo")
    (ws / ".venv" / "x.py").write_text("foo")
    (ws / "bin.dat").write_bytes(b"foo\0\1\2")
    (ws / "huge.txt").write_text("foo\n" * 400_000)
    return ws


def find(tmp_path, q, **kw):
    return S.search(Workspace.validate(str(tmp_path / "ws")), q, **kw)


def paths(res):
    return sorted(r["path"] for r in res["results"])


def test_literal_case_insensitive_skips_ignored_binary_and_huge(tmp_path):
    make(tmp_path)
    res = find(tmp_path, "foo")
    assert paths(res) == ["src/a.py", "src/b.txt"]
    a = next(r for r in res["results"] if r["path"] == "src/a.py")
    assert [(m["line"], m["col"], m["len"]) for m in a["matches"]] == [(1, 4, 3), (2, 11, 3), (2, 20, 3)]
    assert res["total"] == 4 and not res["truncated"]


def test_case_word_and_regex_options(tmp_path):
    make(tmp_path)
    assert paths(find(tmp_path, "FOO", case=True)) == ["src/b.txt"]
    assert [m["col"] for r in find(tmp_path, "foo", word=True)["results"] if r["path"] == "src/a.py" for m in r["matches"]] == [4, 20]
    assert paths(find(tmp_path, r"fo+b\w+", regex=True)) == ["src/a.py"]
    assert find(tmp_path, "a.c")["total"] == 0           # literal: the dot is not a wildcard
    assert find(tmp_path, "f.o", regex=True)["total"] == 4


def test_invalid_empty_and_long_queries(tmp_path):
    make(tmp_path)
    with pytest.raises(FileError) as e:
        find(tmp_path, "(", regex=True)
    assert e.value.code == "invalid_regex"
    with pytest.raises(FileError):
        find(tmp_path, "")
    with pytest.raises(FileError):
        find(tmp_path, "x" * 501)


def test_zero_length_matches_are_ignored(tmp_path):
    ws = make(tmp_path)
    (ws / "z.txt").write_text("abc\n")
    assert find(tmp_path, "z*", regex=True)["total"] == 0


def test_include_exclude_globs(tmp_path):
    make(tmp_path)
    assert paths(find(tmp_path, "foo", include="*.py")) == ["src/a.py"]
    assert paths(find(tmp_path, "foo", exclude="*.py")) == ["src/b.txt"]
    assert paths(find(tmp_path, "foo", include="src")) == ["src/a.py", "src/b.txt"]
    assert paths(find(tmp_path, "foo", include="src/*.txt,*.md")) == ["src/b.txt"]


def test_result_cap_sets_truncated(tmp_path):
    ws = make(tmp_path)
    (ws / "many.txt").write_text("hit\n" * 50)
    res = find(tmp_path, "hit", max_results=10)
    assert res["total"] == 10 and res["truncated"] is True


def test_long_lines_get_a_preview_window(tmp_path):
    ws = make(tmp_path)
    (ws / "long.txt").write_text("x" * 1000 + "needle" + "y" * 1000 + "\n")
    m = find(tmp_path, "needle")["results"][0]["matches"][0]
    assert m["col"] == 1000 and len(m["text"]) <= S.PREVIEW_CHARS
    assert m["text"][m["col"] - m["ts"]:][:6] == "needle"


def test_symlinks_are_not_followed_outside_the_workspace(tmp_path):
    ws = make(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("foo secret")
    os.symlink(outside, ws / "link_dir")
    os.symlink(outside / "secret.txt", ws / "link_file.txt")
    os.symlink(ws / "src" / "b.txt", ws / "inside_link.txt")
    got = paths(find(tmp_path, "foo"))
    assert not any("link_dir" in p or p == "link_file.txt" for p in got)
    assert "inside_link.txt" in got
    assert "link_file.txt" not in S.list_files(Workspace.validate(str(ws)))["files"]


def test_file_index_skips_ignored_dirs_and_caps(tmp_path):
    make(tmp_path)
    files = S.list_files(Workspace.validate(str(tmp_path / "ws")))["files"]
    assert "src/a.py" in files and not any(f.startswith((".git/", ".venv/", "node_modules/")) for f in files)
    capped = S.list_files(Workspace.validate(str(tmp_path / "ws")), 2)
    assert len(capped["files"]) == 2 and capped["truncated"] is True


def test_endpoint_results_validation_and_auth(tmp_path):
    make(tmp_path)

    async def go():
        async with running(tmp_path) as (_server, s, base):
            async with s.get(base + "/api/search", params={"q": "FOO", "case": "1", "max": "5"}, headers=hdr(base)) as r:
                body = await r.json()
                assert r.status == 200 and [x["path"] for x in body["results"]] == ["src/b.txt"]
            async with s.get(base + "/api/search", params={"q": "(", "regex": "1"}, headers=hdr(base)) as r:
                assert r.status == 400 and (await r.json())["error"] == "invalid_regex"
            async with s.get(base + "/api/search", params={"q": ""}, headers=hdr(base)) as r:
                assert r.status == 400
            async with s.get(base + "/api/search", params={"q": "a", "max": "99999"}, headers=hdr(base)) as r:
                assert r.status == 400
            async with s.get(base + "/api/files/list", headers=hdr(base)) as r:
                assert r.status == 200 and "src/a.py" in (await r.json())["files"]
            for url in ("/api/search?q=foo", "/api/files/list"):
                async with s.get(base + url, headers={"Origin": "http://evil.example"}) as r:
                    assert r.status == 403
        async with running(tmp_path, authed=False) as (_server, s, base):
            for url in ("/api/search?q=foo", "/api/files/list"):
                async with s.get(base + url, headers=hdr(base)) as r:
                    assert r.status == 401
    run(go())
