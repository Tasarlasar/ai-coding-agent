"""Slice 13: iterate (maintenance) mode: change requests, affected set, selective re-run, changelog."""
import json
import re
import subprocess
import sys

import pytest

from agent import cli
from agent.factory import iterate
from agent.factory import stub_scripts as ss
from agent.factory.formats import parse_document
from agent.factory.stub_scripts import StubProviderFactory, script
from factory_fixtures import make_runner

CR_TEXT = ss.ITERATE_CR_TEXT


def build_base(tmp_path):
    runner, _ = make_runner(tmp_path)
    res = runner.run()
    assert res.outcome == "passed", res.report
    return runner


def iterate_runner(tmp_path, base, n=1, factory=None, text=CR_TEXT, **kw):
    factory = factory or StubProviderFactory(iterate_cr=f"CR-{n}")
    runner, factory = make_runner(tmp_path, factory=factory, idea="", iterate_of=base.store.run_id,
                                  change_request=text, **kw)
    return runner, factory


def started(runner):
    return [e.task_id for e in runner.bus.since(0) if e.type == "agent_started"]


# ---- pure helpers ----
def doc(text):
    return parse_document(text)


def test_cr_numbering_and_status_update(tmp_path):
    assert iterate.next_cr_number("") == 1
    a = iterate.append_cr(tmp_path, "20261201-101500-ab12", "20261201-111500-ab13", "first\nline two")
    b = iterate.append_cr(tmp_path, "20261201-101500-ab12", "20261201-121500-ab14", "### CR-9: forged heading")
    assert (a, b) == ("CR-1", "CR-2")
    assert iterate.peek_next_cr(tmp_path) == "CR-3"
    assert iterate.read_cr_status(tmp_path, "CR-1") == "open"
    assert iterate.set_cr_status(tmp_path, "CR-1", "applied")
    assert iterate.read_cr_status(tmp_path, "CR-1") == "applied" and iterate.read_cr_status(tmp_path, "CR-2") == "open"
    assert "> ### CR-9" in (tmp_path / ".factory/changerequests.md").read_text()


def test_affected_follows_the_links_and_leaves_the_rest():
    old = {"spec.md": doc(ss.SPEC), "design.md": doc(ss.design_md(False)), "tasks.md": doc(ss.TASKS),
           "tests.md": doc(ss.TESTS_MD), "docs.md": doc(ss.DOCS_MD)}
    new = {"spec.md": doc(ss.iterate_spec("CR-1")), "design.md": doc(ss.iterate_design("CR-1")),
           "tasks.md": doc(ss.iterate_tasks("CR-1")), "tests.md": old["tests.md"], "docs.md": old["docs.md"]}
    a = iterate.affected(old, new)
    assert a.added_reqs == ["REQ-4"] and a.changed_reqs == ["REQ-3"] and a.reqs == {"REQ-3", "REQ-4"}
    assert a.des == {"DES-3"} and a.tasks == {"TASK-3"}
    assert a.tests == {"TEST-3"} and a.docs == {"DOC-1"}
    assert iterate.affected(old, old).empty


def test_dependents_of_an_affected_task_are_affected():
    old = {"tasks.md": doc(ss.TASKS)}
    changed = ss.TASKS.replace("### TASK-1: Counter module", "### TASK-1: Counter module v2")
    a = iterate.affected(old, {"tasks.md": doc(changed)})
    assert a.tasks == {"TASK-1", "TASK-3"}


def test_version_and_changelog_helpers(tmp_path):
    assert iterate.bump_minor("0.1.0") == "0.2.0" and iterate.bump_minor("1.4.7") == "1.5.0"
    assert iterate.bump_minor("junk") == "0.2.0"
    a = iterate.Affected(added_reqs=["REQ-4"], changed_reqs=["REQ-3"])
    sec = iterate.changelog_section("0.2.0", "CR-1", "add top", a, {"REQ-3": "Command line", "REQ-4": "Limit"}, "2026-12-01")
    assert "## [0.2.0] - 2026-12-01" in sec and "- Limit (REQ-4, CR-1)" in sec and "- Command line (REQ-3, CR-1)" in sec
    merged = iterate.ensure_changelog(ss.CHANGELOG_MD, ss.CHANGELOG_MD, sec, "0.2.0")
    assert merged.index("## [0.2.0]") < merged.index("## [0.1.0]") and merged.startswith("# Changelog")
    # an agent that overwrote the old entries gets them back
    clobbered = iterate.ensure_changelog("# Changelog\n\n## [0.2.0]\nonly new\n", ss.CHANGELOG_MD, sec, "0.2.0")
    assert "## [0.1.0]" in clobbered and "Count words in a text file" in clobbered
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "0.1.0"\n')
    assert iterate.bump_manifests(tmp_path, "0.1.0", "0.2.0") == ["VERSION", "pyproject.toml"]
    assert 'version = "0.2.0"' in (tmp_path / "pyproject.toml").read_text()


def test_pick_base_errors_are_clear(tmp_path):
    base, err = iterate.pick_base(tmp_path)
    assert base is None and "no .factory directory" in err
    (tmp_path / ".factory" / "runs" / "20261201-101500-ab12").mkdir(parents=True)
    base, err = iterate.pick_base(tmp_path)
    assert base is None and "did not finish" not in err and "no finished factory run" in err
    assert iterate.pick_base(tmp_path, force=True)[0] == "20261201-101500-ab12"
    assert "no such run" in iterate.pick_base(tmp_path, "20261201-101500-ffff")[1]


# ---- end to end with the stub provider ----
def test_iterate_end_to_end_reruns_only_affected_work(tmp_path):
    base = build_base(tmp_path)
    ws = tmp_path / "ws"
    base_cli = (ws / "textstats/cli.py").read_text()
    runner, factory = iterate_runner(tmp_path, base)
    res = runner.run()
    assert res.outcome == "passed", res.report
    ran = started(runner)
    assert "TASK-3" in ran and "TASK-1" not in ran and "TASK-2" not in ran      # unaffected tasks are not re-run
    assert not (ws / "textstats/never_TASK-1.py").exists()
    assert (ws / "textstats/cli.py").read_text() != base_cli and "--top" in (ws / "textstats/cli.py").read_text()
    # tests: only the affected test file was written, the whole suite ran as regression
    tester_writes = [c for c in factory.created if c.role == "Tester"]
    assert len(tester_writes) == 1 and (ws / "tests/test_cli_top.py").exists()
    assert (ws / "tests/test_counter.py").read_text() == ss.TEST_COUNTER
    assert res.summary["tests"]["pass_rate"] == 1.0
    # ground truth was updated incrementally, old IDs kept
    d = runner.store.dir
    spec = parse_document((d / "spec.md").read_text())
    assert [e.id for e in spec.entries] == ["REQ-1", "REQ-2", "REQ-3", "REQ-4"]
    assert spec.entry("REQ-4").fields["cr"] == ["CR-1"] and "cr" not in spec.entry("REQ-1").fields
    # the base run is untouched
    assert [e.id for e in parse_document((base.store.dir / "spec.md").read_text()).entries] == ["REQ-1", "REQ-2", "REQ-3"]
    assert "base_run: " + base.store.run_id in (d / "iterate.md").read_text()
    # traceability: trace.md has a CR column
    trace = (d / "trace.md").read_text()
    assert "| CR |" in trace and re.search(r"\| REQ-3 \| DES-3 \| TASK-3 \| TEST-3 \| DOC-1 \| CR-1 \|", trace)
    # change request file, changelog, version, delivery report
    assert iterate.read_cr_status(ws, "CR-1") == "applied"
    log = (ws / "CHANGELOG.md").read_text()
    assert log.index("## [0.2.0]") < log.index("## [0.1.0]") and "Count words in a text file (REQ-1)" in log
    assert "(REQ-4, CR-1)" in log and (ws / "VERSION").read_text().strip() == "0.2.0"
    rel = parse_document((d / "release.md").read_text())
    assert [e.fields["version"] for e in rel.entries] == ["0.1.0", "0.2.0"]
    delivery = (ws / "DELIVERY_REPORT.md").read_text()
    assert "## Change request CR-1" in delivery and "Tasks re-run: TASK-3" in delivery
    assert "TASK-1, TASK-2" in delivery
    assert "Change request CR-1 (applied)" in res.report
    status = (d / "status.md").read_text()
    assert f"iterate_of: {base.store.run_id}" in status and "cr: CR-1" in status


def test_second_iteration_increments_cr_and_appends_changelog_again(tmp_path):
    base = build_base(tmp_path)
    first, _ = iterate_runner(tmp_path, base)
    assert first.run().outcome == "passed"
    second, _ = iterate_runner(tmp_path, first, n=2, text="Make the --top error message friendlier")
    res = second.run()
    assert res.outcome == "passed", res.report
    ws = tmp_path / "ws"
    text = (ws / ".factory/changerequests.md").read_text()
    assert [int(n) for n in re.findall(r"(?m)^### CR-(\d+):", text)] == [1, 2]
    assert iterate.read_cr_status(ws, "CR-2") == "applied"
    log = (ws / "CHANGELOG.md").read_text()
    assert log.index("## [0.3.0]") < log.index("## [0.2.0]") < log.index("## [0.1.0]")
    assert (ws / "VERSION").read_text().strip() == "0.3.0"
    assert "TASK-1" not in started(second) and "TASK-2" not in started(second)
    assert (ws / ".factory/runs" / second.store.run_id / "iterate.md").read_text().count("friendlier") == 1


def test_agent_that_overwrites_the_changelog_cannot_drop_old_entries(tmp_path):
    base = build_base(tmp_path)
    run = ".factory/runs/RID/"
    bad = StubProviderFactory(iterate_cr="CR-1")
    runner, _ = iterate_runner(tmp_path, base, factory=bad)
    bad.overrides[("DevOps", "release", 1)] = script(
        ("CHANGELOG.md", "# Changelog\n\nrewritten\n", "oops"),
        (f".factory/runs/{runner.store.run_id}/release.md", ss.RELEASE_MD, "record"))
    assert runner.run().outcome == "passed"
    log = (tmp_path / "ws/CHANGELOG.md").read_text()
    assert "## [0.1.0]" in log and "Count words in a text file" in log and "## [0.2.0]" in log


def test_iterate_run_resumes_with_its_links(tmp_path):
    base = build_base(tmp_path)
    runner, _ = iterate_runner(tmp_path, base)
    runner.run()
    again, _ = make_runner(tmp_path, factory=StubProviderFactory(iterate_cr="CR-1"), idea="",
                           resume=runner.store.run_id)
    assert again.iterate_of == base.store.run_id and again.cr_id == "CR-1" and CR_TEXT in again.change_request


def test_runner_refuses_missing_factory_or_base(tmp_path):
    with pytest.raises(ValueError, match="no .factory directory"):
        make_runner(tmp_path, idea="", iterate_of="20261201-101500-ab12", change_request="x")
    (tmp_path / "ws/.factory/runs").mkdir(parents=True)
    with pytest.raises(ValueError, match="no such base run"):
        make_runner(tmp_path, idea="", iterate_of="20261201-101500-ab12", change_request="x")


# ---- command line ----
def run_cli(args, capsys):
    code = cli.main(["factory", *args])
    return code, capsys.readouterr().out


def test_cli_iterate_errors_without_factory_directory(tmp_path, capsys):
    ws = tmp_path / "plain"
    ws.mkdir()
    code, out = run_cli(["iterate", "add a thing", "--workspace", str(ws), "--stub"], capsys)
    assert code == 2 and "no .factory directory" in out
    code, out = run_cli(["iterate", "--workspace", str(ws), "--stub"], capsys)
    assert code == 2 and "change request is required" in out


def test_cli_iterate_end_to_end(tmp_path, capsys):
    ws = tmp_path / "ws"
    ws.mkdir()
    code, _ = run_cli(["a text statistics tool", "--workspace", str(ws), "--stub", "--yes-checkpoints"], capsys)
    assert code == 0
    code, out = run_cli(["iterate", CR_TEXT, "--workspace", str(ws), "--stub", "--yes-checkpoints"], capsys)
    assert code == 0 and "Change request CR-1 (applied)" in out and "tasks re-run: TASK-3" in out
    assert "tasks kept: TASK-1, TASK-2" in out
    p = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ws, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout
    code, out = run_cli(["iterate", "x", "--workspace", str(ws), "--stub", "--run", "20261201-101500-ab12"], capsys)
    assert code == 2 and "no such run" in out
