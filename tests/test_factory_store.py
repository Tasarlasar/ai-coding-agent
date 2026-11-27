import threading

import pytest

from agent.factory.formats import parse_document
from agent.factory.store import (OwnershipError, RunStore, UserTouched, owner_of, snapshot_hashes,
                                 valid_run_id)
from agent.factory.testrun import TestRun
from factory_fixtures import SPEC


class N:
    def __init__(self, id): self.id, self.stage, self.role = id, "s", "Analyst"


def test_run_id_validation():
    assert valid_run_id("20261201-101500-ab12")
    for bad in ("../../x", "20261201-101500-AB12", "x", "20261201-101500-ab12/.."):
        assert not valid_run_id(bad)
    with pytest.raises(ValueError):
        RunStore.open(__import__("pathlib").Path("."), "../../x")


def test_create_write_stamp_and_owner(tmp_path):
    s = RunStore.create(tmp_path)
    s.write_artifact("spec.md", SPEC, "Analyst")
    assert "updated:" in s.read("spec.md") and not parse_document(s.read("spec.md")).errors
    with pytest.raises(OwnershipError):
        s.write_artifact("spec.md", "x", "Tester")
    assert owner_of("handoffs/coding.md") == "runtime" and owner_of("reviews/design.md") == "Reviewer"
    assert owner_of("handoffs/design.md") == "Architect"


def test_threads_leave_parseable_file(tmp_path):
    s = RunStore.create(tmp_path)
    def w(i):
        for _ in range(20):
            s.write_artifact("spec.md", SPEC.replace("Word counter.", f"v{i}"), "Analyst")
    ts = [threading.Thread(target=w, args=(i,)) for i in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not parse_document(s.read("spec.md")).errors and len(parse_document(s.read("spec.md")).entries) == 3


def test_unknown_and_answer(tmp_path):
    s = RunStore.create(tmp_path)
    assert s.add_unknown("which format?", "json", "Architect") == "UNKNOWN-1"
    assert s.add_unknown("q2", "d2", "Analyst") == "UNKNOWN-2"
    assert len(s.open_unknowns()) == 2
    s.answer_unknowns("use csv")
    assert s.open_unknowns() == []


def test_status_under_load_never_partial(tmp_path):
    s = RunStore.create(tmp_path)
    stop = threading.Event()
    errors = []
    def reader():
        for _ in range(500):
            text = (s.dir / "status.md").read_text() if (s.dir / "status.md").exists() else None
            if text and (not text.startswith("---") or "| node |" not in text):
                errors.append(text)
    def writer(i):
        for k in range(30):
            s.update_extras(corrections={f"n{i}": k})
    s.set_snapshot([(N("a"), "pending", 0, None, None)])
    ts = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    r = threading.Thread(target=reader)
    [t.start() for t in ts]; r.start(); [t.join() for t in ts]; r.join()
    assert not errors
    assert s.read_status()["_rows"][0][0] == "a"
    with pytest.raises(ValueError):
        s.update_extras(bogus=1)


def test_audit_flags_tamper_missing_unrecorded(tmp_path):
    s = RunStore.create(tmp_path)
    s.write_artifact("spec.md", SPEC, "Analyst")
    assert s.audit_run_dir() == []
    (s.dir / "spec.md").write_text("tampered")
    (s.dir / "rogue.md").write_text("x")
    s.write_runtime("trace.md", "t")
    (s.dir / "trace.md").unlink()
    assert s.audit_run_dir() == ["rogue.md", "spec.md", "trace.md"]


def test_test_run_roundtrip(tmp_path):
    s = RunStore.create(tmp_path)
    s.write_test_run(TestRun(False, 1, "FAILED x\n2 failed", 3, 2, 1, "pytest -q"))
    s2 = RunStore.open(tmp_path, s.run_id)
    r = s2.read_test_run()
    assert (r.passed, r.exit_code, r.total, r.failed_n) == (False, 1, 3, 2) and "FAILED x" in r.output


def test_snapshot_bound_and_user_touched(tmp_path):
    for i in range(5):
        (tmp_path / f"f{i}.txt").write_text(str(i))
    assert len(snapshot_hashes(tmp_path, lambda p: False)) == 5
    assert snapshot_hashes(tmp_path, lambda p: False, max_files=3) is None
    u = UserTouched(); u.add("src/a.py")
    assert u.contains("src/a.py") and not u.contains("src/b.py")
