from agent.factory.debug_loop import DebugLoop, debug_scope
from agent.factory.formats import parse_document
from agent.factory.testrun import TestRun
from factory_fixtures import TASKS, TESTS, SPEC, DESIGN


def fail(n=1): return TestRun(False, 1, f"FAILED tests/test_counter.py::t\n{n} failed")
PASS = TestRun(True, 0, "1 passed")


def drive(results, max_rounds=5, start=0, debugger_ok=True):
    tests, dbg = iter(results), []
    calls = {"tests": 0}

    def run_tests():
        calls["tests"] += 1
        return next(tests)
    loop = DebugLoop(fail(), run_tests, lambda r, last: dbg.append(r) or debugger_ok, max_rounds, None, start)
    out = loop.run()
    return out, dbg, calls["tests"]


def test_never_passing_stops_at_exactly_five_rounds():
    out, dbg, retests = drive([fail()] * 10)
    assert (out.outcome, out.rounds, dbg, retests) == ("debug_limit", 5, [1, 2, 3, 4, 5], 5)
    # one initial run by testing:run plus five retests = six executions in total
    assert retests + 1 == 6


def test_stops_early_when_tests_pass():
    out, dbg, retests = drive([fail(), PASS])
    assert (out.outcome, out.rounds, dbg, retests) == ("passed", 2, [1, 2], 2)


def test_initially_passing_runs_no_debugger():
    loop = DebugLoop(PASS, lambda: 1 / 0, lambda r, l: 1 / 0, 5)
    out = loop.run()
    assert (out.outcome, out.rounds) == ("passed", 0)


def test_configurable_cap_and_resume_start_round():
    assert drive([fail()] * 10, max_rounds=3)[0].rounds == 3
    out, dbg, _ = drive([fail()] * 10, start=3)
    assert dbg == [4, 5] and out.rounds == 5


def test_debugger_failure_and_cancel():
    out, dbg, _ = drive([fail()], debugger_ok=False)
    assert out.outcome == "debugger_failed" and dbg == [1]
    loop = DebugLoop(fail(), lambda: fail(), lambda r, l: True, 5, None, 0, lambda: True)
    assert loop.run().outcome == "cancelled"


def test_scope_maps_failures_to_tasks_and_never_includes_tests():
    docs = {k: parse_document(v) for k, v in {"spec.md": SPEC, "design.md": DESIGN, "tasks.md": TASKS, "tests.md": TESTS}.items()}
    ids, owns = debug_scope("FAILED tests/test_counter.py::t - assert", docs)
    assert ids == ["TASK-1"] and owns == ["pkg/counter.py"]
    ids, owns = debug_scope("collection error", docs)
    assert ids == ["TASK-1", "TASK-2"] and not any(o.startswith("tests/") for o in owns)
