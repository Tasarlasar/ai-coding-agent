"""Exercise the evaluator without a model or a downloaded dataset."""
import json
import sys

import pytest

from agent.factory.stub_scripts import tc
from agent.providers import ProviderError, Response
from agent.providers.fake import FakeProvider
from scripts import benchmark_polyglot as bench


def test_wrong_archive_rejected_before_loading(tmp_path):
    archive = tmp_path / "invalid"
    archive.write_bytes(b"")
    with pytest.raises(ValueError, match="pinned"):
        bench._cases(archive)


def test_trial_exposes_only_local_file_tools(monkeypatch):
    fake = FakeProvider([
        Response(tool_calls=[tc(1, "run_shell", command="echo should-never-run")]),
        Response(tool_calls=[tc(2, "write_file", path="answer.py", content="x = 42")]),
    ])
    monkeypatch.setattr(bench, "OllamaProvider", lambda seed: fake)
    run = bench._trial("answer.py", "x = None", "instructions " * 500, 17, max_steps=2)
    assert run["source"] == "x = 42"
    assert run["calls"] == 2 and "failed" in run["trace"][0]
    assert "x = None" in fake.calls[0][1]["content"]
    assert {t["function"]["name"] for t in fake.tools_seen[0]} == {"read_file", "edit_file", "write_file"}
    system = fake.calls[0][0]["content"]
    assert "counts as inspection" in system and "public API" in system
    assert "delegate a self-contained objective" not in system


def test_partial_implementation_gets_feedback_before_last_call(monkeypatch):
    fake = FakeProvider([
        Response(tool_calls=[tc(1, "write_file", path="a.py", content="def first(): return 1\ndef second(): pass")]),
        Response(tool_calls=[tc(2, "edit_file", path="a.py", old_text="pass", new_text="return 2")]),
    ])
    monkeypatch.setattr(bench, "OllamaProvider", lambda seed: fake)
    run = bench._trial("a.py", "def first(): pass\ndef second(): pass", "Complete both", 17, max_steps=2)
    assert "second (line 2)" in fake.calls[1][-1]["content"]
    assert run["source"] == "def first(): return 1\ndef second(): return 2"


def test_trial_aborts_on_missing_server(monkeypatch):
    fake = FakeProvider([ProviderError("Cannot reach local Ollama.")])
    monkeypatch.setattr(bench, "OllamaProvider", lambda seed: fake)
    with pytest.raises(RuntimeError, match="unavailable"):
        bench._trial("x.py", "pass", "Implement x.py", 17)


def test_trial_records_a_generation_timeout_without_losing_an_edit(monkeypatch):
    fake = FakeProvider([Response(tool_calls=[tc(1, "write_file", path="a.py", content="answer = 2")]),
                         ProviderError("Local generation timed out.")])
    monkeypatch.setattr(bench, "OllamaProvider", lambda seed: fake)
    row = bench._trial("a.py", "answer = None", "Complete a.py", 17)
    assert row["outcome"] == "provider_error" and row["source"] == "answer = 2"
    assert row["errors"] == ["Local generation timed out."]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS evaluator")
def test_grade_checks_pass_failure_empty_and_isolation():
    tests = {"demo_test.py": "import unittest, demo\nclass T(unittest.TestCase):\n"
             "    def test_value(self): self.assertEqual(demo.x, 42)\n"}
    good = bench._grade({**tests, "demo.py": "x = 42"})
    assert good["passed"] and good["count"] == 1
    assert not bench._grade({**tests, "demo.py": "x = 0"})["passed"]
    assert not bench._grade({"demo.py": "x = 42"})["passed"]
    assert not bench._grade({**tests, "demo.py": "raise SystemExit(0)"})["passed"]
    blocked = bench._grade({**tests, "demo.py": "open('unexpected', 'w')\nx = 42"})
    assert not blocked["passed"] and "PermissionError" in blocked["failure"]


def test_score_requires_all_tests_and_changed_source(monkeypatch, capsys):
    monkeypatch.setattr(bench.sys, "platform", "darwin")
    monkeypatch.setattr(bench, "_cases", lambda _: {"sample": ("f.py", "stub", "docs", {}, "ref")})
    monkeypatch.setattr(bench, "_grade", lambda files: {"passed": True, "count": 1 if files["f.py"] == "few" else 2})
    for source in ("stub", "few", "valid"):
        monkeypatch.setattr(bench, "_trial", lambda *_, value=source: {"source": value})
        assert bench.main(["input"]) == 0
        row = json.loads(capsys.readouterr().out)
        assert row["score"]["passed"] is (source == "valid")
        assert row["edited"] is (source != "stub") and row["max_steps"] == 10


def test_compare_requires_paired_complete_results(tmp_path, capsys):
    from scripts import compare_polyglot

    rows = [{"case": str(i), "prompt_hash": str(i), "seed": 17, "revision": bench._REV, "calls": 2,
             "model": "local", "window": 4096, "reply": 768, "outcome": "step_limit", "wall_seconds": 1,
             "score": {"expected": n, "count": n, "passed": i == 1}}
            for i, n in enumerate([17] * 33 + [23])]
    before, after = tmp_path / "before", tmp_path / "after"

    def save(path, data):
        path.write_text("".join(json.dumps(row) + "\n" for row in data))

    save(before, rows)
    for row in rows:
        row["edited"] = row["score"]["passed"]
        row["score"]["successes"] = row["score"]["expected"] if row["edited"] else 1
    save(after, rows)
    assert compare_polyglot.main([str(after)]) == 0
    out = capsys.readouterr().out
    assert "1/34 files changed" in out and "17 of 17" in out and "33 tests passed on unchanged" in out
    extended = [dict(row, max_steps=10, calls=7) for row in rows]
    save(after, extended)
    assert compare_polyglot.main([str(after)]) == 0
    with pytest.raises(ValueError, match="Unmatched max_steps"):
        compare_polyglot.main([str(before), str(after)])
    save(after, [*extended[:-1], rows[-1]])
    with pytest.raises(ValueError, match="mixed call caps"):
        compare_polyglot.main([str(after)])
    rows[1]["edited"] = False
    save(after, rows)
    with pytest.raises(ValueError, match="Invalid edit"):
        compare_polyglot.main([str(after)])
    rows[2]["edited"] = True
    rows[2]["score"]["successes"] = 17
    rows[1]["score"]["passed"] = False
    rows[2]["score"]["passed"] = True
    args = [str(before), str(after)]
    save(after, rows)
    assert compare_polyglot.main(args) == 0
    assert "New passes ['2']\nRegressions ['1']" in capsys.readouterr().out
    save(after, rows[:-1])
    with pytest.raises(ValueError, match="34 unique"):
        compare_polyglot.main(args)
    rows[0]["seed"] = 73
    save(after, rows)
    with pytest.raises(ValueError, match="Unmatched seed"):
        compare_polyglot.main(args)
    rows[0]["track"] = "repair"
    save(after, rows)
    with pytest.raises(ValueError, match="test feedback"):
        compare_polyglot.main(args)


def test_repair_rechecks_saved_code_and_only_retries_failed_edits(monkeypatch, tmp_path, capsys):
    import hashlib

    monkeypatch.setattr(bench.sys, "platform", "darwin")
    cases = {name: ("demo.py", "stub", "instructions", {"demo_test.py": "private checks"}, "reference")
             for name in ("failed", "passed", "unchanged")}
    monkeypatch.setattr(bench, "_cases", lambda _: cases)
    digest = hashlib.sha256(bench._goal("demo.py", "stub", "instructions").encode()).hexdigest()
    saved = tmp_path / "run.jsonl"
    rows = [{"case": name, "source": source, "revision": bench._REV, "seed": 17,
             "window": bench.WINDOW, "reply": bench.REPLY, "model": bench.MODEL, "prompt_hash": digest,
             "score": {"passed": True, "failure": "untrusted old result"}}
            for name, source in zip(cases, ("broken", "works", "stub"), strict=True)]
    saved.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def grade(files):
        assert files["demo_test.py"] == "private checks"
        return {"count": 1, "passed": files["demo.py"] in ("works", "reference"), "failure": "actual failure"}

    monkeypatch.setattr(bench, "_grade", grade)
    fake = FakeProvider([Response(tool_calls=[tc(1, "edit_file", path="demo.py", old_text="broken",
                                                 new_text="works")]), Response("applied")])
    monkeypatch.setattr(bench, "OllamaProvider", lambda seed: fake)
    args = ["archive", "--repair-from", str(saved)]
    assert bench.main(args) == 0
    first, second, third = map(json.loads, capsys.readouterr().out.splitlines())
    assert first["max_steps"] == first["first_max_steps"] == 2
    assert first["attempted"] and first["edited"] and first["track"] == "repair"
    assert not first["first_score"]["passed"] and first["score"]["passed"]
    assert not second["attempted"] and second["score"]["passed"]
    assert not third["attempted"] and not third["score"]["passed"]
    assert len(fake.calls) == 2
    prompt = fake.calls[0][1]["content"]
    assert "actual failure" in prompt and "broken" in prompt
    assert all(s not in prompt for s in ("untrusted old result", "private checks", "reference"))
    with pytest.raises(SystemExit):
        bench.main([*args, "--seed", "42"])
    assert "Unmatched" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        bench.main([*args, "--legacy-input"])
    assert "Unmatched" in capsys.readouterr().err
    for row in rows:
        row.update(window=4096, reply=768)
    saved.write_text("".join(json.dumps(row) + "\n" for row in rows))
    submissions, cap = bench._submissions(saved, cases, 17, legacy=True)
    assert submissions["failed"] == "broken" and cap == 2
    with pytest.raises(ValueError, match="Unmatched"):
        bench._submissions(saved, cases, 17)
    with pytest.raises(SystemExit):
        bench.main(["archive", "--legacy-input"])
    assert "requires" in capsys.readouterr().err
    saved.write_text(json.dumps(rows[0]) + "\n")
    with pytest.raises(SystemExit):
        bench.main(args)
    assert "complete first" in capsys.readouterr().err


def test_trial_can_recover_beyond_two_calls(monkeypatch):
    fake = FakeProvider([
        Response(tool_calls=[tc(1, "read_file", path="a.py")]),
        Response(tool_calls=[tc(2, "read_file", path="a.py")]),
        Response(tool_calls=[tc(3, "write_file", path="a.py", content="x = 1")]),
        Response("Applied"),
    ])
    monkeypatch.setattr(bench, "OllamaProvider", lambda seed: fake)
    run = bench._trial("a.py", "x = None", "Set x to one", 17)
    assert run["calls"] == 4 and run["source"] == "x = 1"
