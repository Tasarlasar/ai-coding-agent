"""Stack templates, the run commands block, real runners (timeout, node skip) and the debug cap."""
import shlex
import shutil
import sys
import time

import pytest

from agent.factory import cli as fcli
from agent.factory.formats import parse_document
from agent.factory.metrics import parse_node_summary
from agent.factory.stacks import (STACK_PROFILES, STACKS, allowed_prefixes, apply_stack, architect_advice,
                                  parse_commands, requested_stack, tool_needed, validate_commands)
from agent.factory.testrun import TestRun
from agent.factory.validator import ValidationContext, validate_stage
from factory_fixtures import DESIGN, SPEC, TASKS, make_runner

FRONT = "---\nid: design\nstage: design\nauthor: Architect\nstatus: final\n---\n"


def design(block: str | None) -> str:
    body = "## Overview\nx\n## Decisions\n### DES-1: A\ncovers: [REQ-1]\ninterfaces: none\nText.\n"
    return FRONT + body + ("" if block is None else f"## Run commands\n```\n{block}\n```\n")


# ---- stack selection ----
def test_apply_stack_and_requested_stack_round_trip():
    for s in STACKS:
        assert requested_stack(apply_stack("build a thing", s)) == s
    assert apply_stack("build a thing", "auto") == "build a thing" and requested_stack("build a thing") is None
    with pytest.raises(ValueError):
        apply_stack("x", "cobol")


def test_every_profile_commands_pass_validation_and_node_stacks_use_node_test():
    for name, prof in STACK_PROFILES.items():
        cmds = {k: v for k, v in prof["commands"].items() if "<" not in v}
        assert validate_commands(cmds) == [], name
    assert STACK_PROFILES["node"]["commands"]["test_command"] == "node --test"
    assert STACK_PROFILES["python-cli"]["commands"]["test_command"].endswith("pytest -q")
    assert "pyproject.toml" in STACK_PROFILES["python-api"]["layout"]
    assert "package.json" in STACK_PROFILES["node"]["layout"]


def test_architect_advice_lists_one_or_all_stacks():
    assert "python-cli" in architect_advice(None) and "node" in architect_advice(None)
    one = architect_advice("node")
    assert "the user chose node" in one and "python-api" not in one


def test_cli_stack_flag_is_validated_and_added_to_the_idea(tmp_path, capsys):
    assert fcli.main(["x", "--stack", "cobol"]) == 2
    ws = tmp_path / "ws"
    ws.mkdir()
    seen = {}

    class Boom(Exception):
        pass

    class Fake:
        def __init__(self, workspace, base, fs, factory, idea, **kw):
            seen["idea"] = idea
            raise ValueError("stop here")

    orig = fcli.FactoryRunner
    fcli.FactoryRunner = Fake
    try:
        assert fcli.main(["tool", "--workspace", str(ws), "--stub", "--stack", "node"]) == 2
    finally:
        fcli.FactoryRunner = orig
    assert requested_stack(seen["idea"]) == "node"


# ---- commands block ----
def test_parse_commands_reads_the_block():
    cmds, problems = parse_commands(parse_document(design("stack: node\ntest_command: node --test\nrun_command: node src/index.js")))
    assert problems == [] and cmds == {"stack": "node", "test_command": "node --test", "run_command": "node src/index.js"}


def test_parse_commands_reports_structure_problems():
    assert "missing section" in parse_commands(parse_document(design(None)))[1][0]
    assert parse_commands(None)[1]
    _, problems = parse_commands(parse_document(design("stack: node\nstack: node\nbogus: 1\nnot a line")))
    assert len(problems) == 3


def test_validate_commands_rules():
    ok = {"stack": "node", "test_command": "node --test"}
    assert validate_commands(ok) == []
    assert any("required" in p for p in validate_commands({"stack": "node"}))
    assert any("stack must be one of" in p for p in validate_commands({"stack": "cobol", "test_command": "pytest"}))
    assert any("must be python-cli" in p for p in validate_commands(ok, "python-cli"))
    assert any("metacharacter" in p for p in validate_commands({**ok, "lint_command": "node --check a.js; rm x"}))
    assert any("allowed" in p for p in validate_commands({**ok, "test_command": "rm -rf /"}))
    assert validate_commands({**ok, "run_command": "python -m mytool --help"}) == []
    assert ("node", "--test") in allowed_prefixes()


def test_design_validation_requires_and_checks_the_block():
    base = {"spec.md": parse_document(SPEC), "tasks.md": parse_document(TASKS)}
    def codes(text, stack=None):
        docs = dict(base, **{"design.md": parse_document(text)})
        return [p.code for p in validate_stage("design", docs, ctx=ValidationContext(stack=stack))
                if p.code in ("bad_run_commands", "missing_section")]
    assert "missing_section" in codes(design(None))
    assert codes(design("stack: node\ntest_command: node --test")) == []
    assert codes(design("stack: node")) == ["bad_run_commands"]
    assert codes(design("stack: node\ntest_command: node --test"), "python-api") == ["bad_run_commands"]
    assert "Run commands" in parse_document(DESIGN).section_names()


def test_parse_node_summary():
    out = "# tests 3\n# pass 2\n# fail 1\n"
    assert parse_node_summary(out) == (2, 1, 0)
    assert parse_node_summary("ℹ pass 4\nℹ fail 0\n") == (4, 0, 0)
    assert parse_node_summary("nothing") is None


def test_tool_needed():
    assert tool_needed("node --test") == "node" and tool_needed("npm test") == "npm"
    assert tool_needed("python -m pytest -q") is None


# ---- runner: timeout and node skip ----
def _runner(tmp_path, command, prefixes):
    runner, _ = make_runner(tmp_path, fs_over={"test_command": command, "test_command_prefixes": prefixes})
    return runner


def test_test_command_is_bound_by_a_timeout(tmp_path):
    runner = _runner(tmp_path, "python slow.py", (("python", "slow.py"),))
    (runner.workspace.root / "slow.py").write_text("import time\ntime.sleep(20)\n")
    runner.test_timeout_s = 1
    start = time.monotonic()
    run = runner._execute_tests()
    assert time.monotonic() - start < 10
    assert not run.passed and not run.skipped and "timed out after 1s" in run.output


def test_default_test_timeout_is_300_seconds(tmp_path):
    from agent.factory.runner import TEST_TIMEOUT_S, _with_timeout
    assert TEST_TIMEOUT_S == 300
    runner, _ = make_runner(tmp_path)
    assert _with_timeout(runner.base, 300).shell_timeout_s == 300
    assert _with_timeout(runner.base, 300).permissions == runner.base.permissions


def test_node_missing_skips_tests_with_a_note(tmp_path, monkeypatch):
    runner = _runner(tmp_path, "node --test", (("node", "--test"),))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    run = runner._execute_tests()
    assert run.passed and run.skipped and run.exit_code is None
    assert "skipped: node is not installed" in run.output
    runner.store.write_test_run(run)
    again = runner.store.read_test_run()
    assert again.skipped and again.passed
    warnings = [e for e in runner.bus.history() if e.type == "warning"] if hasattr(runner.bus, "history") else []
    assert all("node" in str(w.data) for w in warnings)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_node_tests_run_for_real_and_failures_are_counted(tmp_path):
    runner = _runner(tmp_path, "node --test", (("node", "--test"),))
    t = runner.workspace.root / "tests"
    t.mkdir()
    (t / "a.test.js").write_text("const test=require('node:test');const a=require('node:assert');\n"
                                 "test('T1: ok',()=>a.ok(true));test('T2: bad',()=>a.equal(1,2));\n")
    run = runner._execute_tests()
    assert not run.passed and (run.passed_n, run.failed_n, run.total) == (1, 1, 2)


def test_design_test_command_is_used_when_no_override(tmp_path):
    runner, _ = make_runner(tmp_path)
    runner.store.write_runtime("design.md", design("stack: python-cli\ntest_command: python -m pytest -q tests/unit"))
    assert runner._command().endswith("-m pytest -q tests/unit")
    assert runner._command().startswith(shlex.quote(sys.executable))


# ---- debug loop failure ----
def test_failing_tests_stop_the_run_after_exactly_five_debug_rounds_with_failed_status(tmp_path):
    fail = TestRun(False, 1, "FAILED tests/test_counter.py::t\n1 failed in 0.1s", 1, 1, 0, "pytest")
    calls = []

    def ex():
        calls.append(1)
        return fail

    runner, factory = make_runner(tmp_path, test_executor=ex)
    res = runner.run()
    assert res.outcome == "debug_limit" and res.exit_code == 1
    assert len([c for c in factory.created if c.role == "Debugger"]) == 5 and len(calls) == 6
    assert "tests still failing after 5 debug rounds" in res.report or "debug_limit" in res.report
