import pytest

from agent.ide.hunks import apply_decisions, compute_hunks
from agent.ide.changes import ChangeStore
from agent.ide.files import FileError, FileService
from agent.tools import build_tools, ToolContext
from agent.workspace import Workspace

BEFORE = "a\nb\nc\nd\ne\nf\ng\n"
AFTER = "a\nB\nc\nd\ne\nF\ng\n"


def test_two_hunks_found():
    hunks = compute_hunks(BEFORE, AFTER)
    assert [h.index for h in hunks] == [0, 1]
    assert hunks[0].before_lines == ("b\n",) and hunks[0].after_lines == ("B\n",)


def test_apply_all_or_none():
    assert apply_decisions(BEFORE, AFTER, set()) == AFTER
    assert apply_decisions(BEFORE, AFTER, {0, 1}) == BEFORE


def test_reject_one_hunk_restores_only_it():
    assert apply_decisions(BEFORE, AFTER, {1}) == "a\nB\nc\nd\ne\nf\ng\n"
    assert apply_decisions(BEFORE, AFTER, {0}) == "a\nb\nc\nd\ne\nF\ng\n"


def test_missing_trailing_newline_and_crlf():
    assert apply_decisions("x", "x\ny", set()) == "x\ny"
    assert apply_decisions("x", "x\ny", {0}) == "x"
    crlf_before, crlf_after = "a\r\nb\r\n", "a\r\nc\r\n"
    assert apply_decisions(crlf_before, crlf_after, {0}) == crlf_before


def test_created_file_has_one_hunk():
    assert len(compute_hunks("", "new\n")) == 1
    assert compute_hunks("same\n", "same\n") == []


@pytest.fixture
def store(tmp_path):
    ws = Workspace.validate(str(tmp_path))
    files = FileService(ws)
    return ChangeStore(files), ws


def _run(tools, name, ws, **args):
    from agent.config import load_settings
    ctx = ToolContext(ws, load_settings(ws.root).settings)
    return tools[name].run(args, ctx)


def test_wrap_records_and_rejects_one_hunk(store, tmp_path):
    cs, ws = store
    (tmp_path / "f.txt").write_text(BEFORE)
    tools = cs.wrap_tools(build_tools(), "Developer", "TASK-1")
    assert _run(tools, "write_file", ws, path="f.txt", content=AFTER, reason="x").ok
    rec = cs.list()[0]
    assert rec.role == "Developer" and len(rec.to_json()["hunks"]) == 2
    cs.decide(rec.id, {"1": "reject", "0": "accept"})
    assert (tmp_path / "f.txt").read_text() == "a\nB\nc\nd\ne\nf\ng\n"


def test_reject_created_file_deletes_it_and_conflict_is_409(store, tmp_path):
    cs, ws = store
    tools = cs.wrap_tools(build_tools())
    assert _run(tools, "write_file", ws, path="new.txt", content="hi\n", reason="x").ok
    rec = cs.list()[0]
    (tmp_path / "new.txt").write_text("user edit\n")
    with pytest.raises(FileError) as err:
        cs.decide(rec.id, {"0": "reject"})
    assert err.value.status == 409
    (tmp_path / "new.txt").write_text("hi\n")
    cs.decide(rec.id, {"0": "reject"})
    assert not (tmp_path / "new.txt").exists()


def test_only_newest_record_of_a_file_can_be_rejected(store, tmp_path):
    cs, ws = store
    tools = cs.wrap_tools(build_tools())
    _run(tools, "write_file", ws, path="g.txt", content="1\n", reason="x")
    _run(tools, "write_file", ws, path="g.txt", content="2\n", reason="x")
    older = cs.list()[1]
    with pytest.raises(FileError) as err:
        cs.decide(older.id, {"0": "reject"})
    assert err.value.code == "superseded"


def test_no_records_for_factory_or_agent_paths(store, tmp_path):
    cs, ws = store
    tools = cs.wrap_tools(build_tools())
    _run(tools, "write_file", ws, path=".factory/x.md", content="x", reason="x")
    assert cs.list() == []
