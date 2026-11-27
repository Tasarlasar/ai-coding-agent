import json
import threading
import time

import pytest

from agent.factory import stub_scripts as ss
from agent.factory.formats import parse_document
from agent.factory.stub_scripts import StubProviderFactory, handoff, script, tc
from agent.factory.testrun import TestRun
from agent.providers import Response
from factory_fixtures import make_runner


def types(runner, *names):
    return [e for e in runner.bus.since(0) if e.type in names]


def no_stray_threads():
    return not [t for t in threading.enumerate() if t.name.startswith(("ThreadPool", "factory-coordinator"))]


def test_full_stub_run_passes_in_stage_order(tmp_path):
    runner, factory = make_runner(tmp_path)
    res = runner.run()
    assert res.outcome == "passed" and res.exit_code == 0, res.report
    d = runner.store.dir
    for name in ("idea.md", "spec.md", "design.md", "tasks.md", "tests.md", "docs.md", "trace.md",
                 "status.md", "summary.json", "summary.md", "reviews/design.md", "handoffs/coding.md"):
        assert (d / name).exists(), name
    started = [e.stage for e in types(runner, "stage_started")]
    assert started.index("requirements") < started.index("design") < started.index("coding")
    # valid IDs and traceability
    trace = (d / "trace.md").read_text()
    assert "| REQ-1 | DES-1 | TASK-1 | TEST-1 | DOC-1 |" in trace and "- none" in trace
    spec = parse_document((d / "spec.md").read_text())
    assert [e.id for e in spec.entries] == ["REQ-1", "REQ-2", "REQ-3"]
    # the generated project's own tests pass
    summary = json.loads((d / "summary.json").read_text())
    assert summary["tests"]["pass_rate"] == 1.0 and summary["debug"]["rounds"] == 0
    assert (tmp_path / "ws/textstats/counter.py").exists() and no_stray_threads()


def test_invalid_design_is_rejected_and_corrected(tmp_path):
    runner, factory = make_runner(tmp_path)
    res = runner.run()
    assert res.outcome == "passed"
    arch = [(c, p) for c, p in zip(factory.created, factory.providers) if c.role == "Architect"]
    assert [c.author_run for c, _ in arch] == [1, 2]
    second = json.dumps(arch[1][1].calls[0])
    assert "Your previous output was rejected" in second and "REQ-9" in second
    assert "REQ-9" not in json.dumps(arch[0][1].calls[0])
    vals = [e for e in types(runner, "validation") if e.stage == "design"]
    assert vals[0].data["ok"] is False and vals[-1].data["ok"] is True
    assert (runner.store.dir / "history").glob("design.md.v1.md")


def test_persistent_bad_output_fails_stage_nonzero(tmp_path):
    bad = script((".factory/runs/RID/design.md", ss.design_md(True), "bad"))
    runner, factory = make_runner(tmp_path)
    for run in (1, 2, 3):
        factory.overrides[("Architect", "design", run)] = script(
            (f".factory/runs/{runner.store.run_id}/design.md", ss.design_md(True), "bad"),
            (f".factory/runs/{runner.store.run_id}/tasks.md", ss.TASKS, "tasks"))
    res = runner.run()
    assert res.outcome == "stage_failed" and res.exit_code == 1
    assert not (runner.store.dir / "tests.md").exists()


def test_parallel_tasks_overlap_and_cap_respected(tmp_path):
    barrier = threading.Barrier(2, timeout=10)
    lock, cur, peak = threading.Lock(), [0], [0]

    seen = set()

    def hook(role, node):
        if node in ("TASK-1", "TASK-2") and node not in seen:
            seen.add(node)
            barrier.wait()   # both Developers must be in flight at once
        with lock:
            cur[0] += 1; peak[0] = max(peak[0], cur[0])
        time.sleep(0.005)
        with lock:
            cur[0] -= 1
    runner, factory = make_runner(tmp_path, StubProviderFactory(before_call=hook))
    res = runner.run()
    assert res.outcome == "passed", res.report
    running = {e.task_id: e.ts for e in types(runner, "node_status") if e.data["status"] == "running"}
    assert running["TASK-3"] > running["TASK-1"] and running["testing:author"] < running["coding:gate"]
    assert peak[0] <= 3


def test_concurrency_one_is_serial_and_still_completes(tmp_path):
    runner, _ = make_runner(tmp_path, fs_over={"concurrency": 1})
    inflight, peak = [0], [0]
    def watch(e):
        if e.type == "node_status":
            inflight[0] += {"running": 1, "done": -1, "failed": -1}.get(e.data["status"], 0)
            peak[0] = max(peak[0], inflight[0])
    runner.bus.subscribe(watch)
    assert runner.run().outcome == "passed" and peak[0] == 1


def test_tester_and_writer_overlap_coding(tmp_path):
    barrier = threading.Barrier(3, timeout=10)

    seen = set()

    def hook(role, node):
        if node in ("TASK-1", "testing:author", "documentation:draft") and node not in seen:
            seen.add(node)
            barrier.wait()
    runner, _ = make_runner(tmp_path, StubProviderFactory(before_call=hook))
    assert runner.run().outcome == "passed"


def test_tool_scope_rejects_out_of_scope_write_and_task_is_corrected(tmp_path):
    runner, factory = make_runner(tmp_path)
    factory.overrides[("Developer", "TASK-2", 1)] = [
        Response(tool_calls=[tc(1, "write_file", path="tests/evil.py", content="x", reason="oops")]),
        Response(text="done")]
    res = runner.run()
    assert res.outcome == "passed", res.report
    assert not (tmp_path / "ws/tests/evil.py").exists()
    assert any(e.type == "scope_violation" and e.data["path"] == "tests/evil.py" for e in runner.bus.since(0))
    assert [c.author_run for c in factory.created if c.node_id == "TASK-2"] == [1, 2]
    assert runner.result.summary["corrections"].get("coding") == 1


def test_shell_write_outside_scope_fails_stage(tmp_path):
    runner, factory = make_runner(tmp_path)
    factory.overrides[("Developer", "TASK-1", 1)] = script(
        ("textstats/counter.py", ss.COUNTER_PY, "c"), ("textstats/__init__.py", "", "i")
    )[:-1] + [Response(tool_calls=[tc(9, "run_shell", command="echo hi > evil.py", reason="oops")]),
              Response(text="done")]
    res = runner.run()
    assert res.outcome == "stage_failed"
    assert any(e.type == "scope_violation" and e.data.get("via") == "shell" for e in runner.bus.since(0))


def test_unknown_goes_to_questions_file_and_report(tmp_path):
    runner, factory = make_runner(tmp_path)
    run = f".factory/runs/{runner.store.run_id}/"
    factory.overrides[("Analyst", "requirements", 1)] = [
        Response(tool_calls=[tc(1, "unknown", question="Which language?", default="English")])] + script(
        (run + "spec.md", ss.SPEC, "spec"), (run + "handoffs/requirements.md", handoff("requirements", "Analyst", "s"), "h"))
    res = runner.run()
    assert res.outcome == "passed"
    assert "UNKNOWN-1" in (runner.store.dir / "questions.md").read_text()
    assert res.summary["unresolved_unknowns"] == ["UNKNOWN-1"] and "assumed defaults" in res.report


def test_stage_order_from_config(tmp_path):
    runner, factory = make_runner(tmp_path, fs_over={"stages": ("requirements", "design", "coding")})
    res = runner.run()
    assert res.outcome == "passed"
    assert {c.role for c in factory.created} == {"Analyst", "Architect", "Developer", "Reviewer"}


def test_per_role_models_reach_the_provider_factory(tmp_path):
    roles = {"Developer": {"model": "dev-model", "api_base": "http://dev/v1"}, "Tester": {"model": "test-model"}}
    runner, factory = make_runner(tmp_path, fs_over={"roles": roles})
    runner.run()
    seen = {c.role: c.spec.model for c in factory.created}
    assert seen["Developer"] == "dev-model" and seen["Tester"] == "test-model" and seen["Analyst"] == "stub-model"
    assert json.loads((runner.store.dir / "summary.json").read_text())["models"]["Developer"] == "dev-model"


# ---- debug loop through the runner ----

def failing_executor(results):
    it, calls = iter(results), []

    def run():
        calls.append(1)
        return next(it)
    return run, calls


FAIL = TestRun(False, 1, "FAILED tests/test_counter.py::t\n1 failed in 0.1s", 1, 1, 0, "pytest")
OK = TestRun(True, 0, "1 passed in 0.1s", 1, 0, 1, "pytest")


def test_debug_loop_stops_at_exactly_five_rounds(tmp_path):
    ex, calls = failing_executor([FAIL] * 20)
    runner, factory = make_runner(tmp_path, test_executor=ex)
    res = runner.run()
    assert res.outcome == "debug_limit" and res.exit_code == 1
    assert [c.node_id for c in factory.created if c.role == "Debugger"] == [f"DEBUG-{i}" for i in range(1, 6)]
    assert len(calls) == 6                           # testing:run + five retests
    assert res.summary["debug"]["rounds"] == 5 and "FAILED tests/test_counter.py" in res.report
    assert not any(c.node_id == "documentation:final" for c in factory.created)


def test_debug_loop_early_stop_and_zero_rounds(tmp_path):
    ex, calls = failing_executor([FAIL, FAIL, OK])
    runner, factory = make_runner(tmp_path, test_executor=ex)
    res = runner.run()
    assert res.outcome == "passed" and res.summary["debug"]["rounds"] == 2 and len(calls) == 3
    assert len([c for c in factory.created if c.role == "Debugger"]) == 2
    ex, calls = failing_executor([OK])
    runner, factory = make_runner(tmp_path / "b", test_executor=ex) if (tmp_path / "b").mkdir() is None else None
    assert runner.run().summary["debug"]["rounds"] == 0 and not [c for c in factory.created if c.role == "Debugger"]


def test_debug_max_rounds_configurable(tmp_path):
    ex, calls = failing_executor([FAIL] * 20)
    runner, factory = make_runner(tmp_path, fs_over={"debug_max_rounds": 3}, test_executor=ex)
    assert runner.run().summary["debug"]["rounds"] == 3 and len(calls) == 4


# ---- cancellation ----

def test_cancel_from_another_thread_stops_cleanly(tmp_path):
    release = threading.Event()
    started = threading.Event()

    def hook(role, node):
        started.set()
        release.wait(5)
    runner, _ = make_runner(tmp_path, StubProviderFactory(before_call=hook))
    handle = runner.start()
    assert started.wait(5)
    handle.cancel("stop")
    release.set()
    res = handle.wait(15)
    assert res.outcome == "cancelled" and res.exit_code == 1 and no_stray_threads()


def test_keyboard_interrupt_in_run_cancels(tmp_path):
    runner, _ = make_runner(tmp_path, StubProviderFactory(latency_s=0.05))
    orig = runner.start
    def start():
        h = orig()
        real_wait = h.wait
        state = {"n": 0}
        def wait(timeout=None):
            state["n"] += 1
            if state["n"] == 2:
                raise KeyboardInterrupt
            return real_wait(timeout)
        h.wait = wait
        return h
    runner.start = start
    res = runner.run()
    assert res.outcome == "cancelled" and no_stray_threads()


# ---- checkpoints ----

def wait_pending(runner, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        p = runner.checkpoints.pending()
        if p:
            return p[0]
        time.sleep(0.01)
    raise AssertionError("no checkpoint")


def test_checkpoint_pauses_and_resumes(tmp_path):
    runner, factory = make_runner(tmp_path, auto_checkpoints=False)
    handle = runner.start()
    cp = wait_pending(runner)
    assert cp.stage == "requirements" and not handle.done
    assert runner.store.read_status().get("pending_checkpoint") == "requirements"
    runner.checkpoints.resolve(cp.id, "approve")
    cp2 = wait_pending(runner)
    assert cp2.stage == "design"
    runner.checkpoints.resolve(cp2.id, "approve")
    assert handle.wait(30).outcome == "passed"


def test_checkpoint_reject_note_reaches_next_call_and_abort(tmp_path):
    runner, factory = make_runner(tmp_path, auto_checkpoints=False)
    handle = runner.start()
    cp = wait_pending(runner)
    runner.checkpoints.resolve(cp.id, "reject", "add a priority field")
    cp = wait_pending(runner)
    assert cp.id == "ckpt-requirements-2"
    analyst = [p for c, p in zip(factory.created, factory.providers) if c.role == "Analyst"]
    assert "Human notes: add a priority field" in json.dumps(analyst[1].calls[0])
    runner.checkpoints.resolve(cp.id, "abort")
    res = handle.wait(30)
    assert res.outcome == "aborted" and res.exit_code == 1


def test_resume_after_dropping_the_runner(tmp_path):
    runner, _ = make_runner(tmp_path, auto_checkpoints=False)
    handle = runner.start()
    cp = wait_pending(runner)
    handle.cancel("restart")
    assert handle.wait(15).outcome == "cancelled"
    run_id = runner.store.run_id
    runner2, factory2 = make_runner(tmp_path, resume=run_id)
    res = runner2.run()
    assert res.outcome == "passed" and res.summary["resumed"] is True and runner2.store.run_id == run_id
    assert "Analyst" not in {c.role for c in factory2.created}


def test_resume_rejects_bad_ids(tmp_path):
    with pytest.raises(ValueError):
        make_runner(tmp_path, resume="../../x")
    with pytest.raises(FileNotFoundError):
        make_runner(tmp_path, resume="20261201-101500-ab12")


def test_failing_stage_cancels_siblings_after_they_finish(tmp_path):
    from agent.providers import ProviderError
    runner, factory = make_runner(tmp_path)
    factory.overrides[("Developer", "TASK-1", 1)] = [ProviderError("boom")]
    res = runner.run()
    assert res.outcome == "stage_failed" and "TASK-1" in res.summary["failed_tasks"]
    assert "TASK-3" in res.summary["skipped_tasks"] and (tmp_path / "ws/textstats/report.py").exists()
    assert not (tmp_path / "ws/textstats/cli.py").exists()


def test_developer_that_writes_nothing_fails_the_coding_gate(tmp_path):
    runner, factory = make_runner(tmp_path)
    for i in (1, 2, 3):
        factory.overrides[("Developer", "TASK-1", i)] = [Response(text="gave up")]
    res = runner.run()
    assert res.outcome == "stage_failed" and "coding:gate" in res.summary["failed_tasks"]
    assert "no_changes" in res.report
def test_git_commits_through_runner_share_one_lock(tmp_path):
    import shutil, subprocess
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    ws = tmp_path / "ws"
    ws.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    barrier = threading.Barrier(2, timeout=10)
    seen = set()
    def hook(role, node):
        if node in ("TASK-1", "TASK-2") and node not in seen:
            seen.add(node)
            barrier.wait()   # both Developers finish together, so both commit together
    runner, _ = make_runner(tmp_path, StubProviderFactory(before_call=hook), fs_over={"git_commits": True})
    res = runner.run()
    assert res.outcome == "passed", res.report
    assert runner.git_guard.max_active == 1
    assert subprocess.run(["git", "fsck"], cwd=ws).returncode == 0
    log = subprocess.run(["git", "log", "--format=%s"], cwd=ws, capture_output=True, text=True).stdout
    assert "TASK-1" in log and "TASK-2" in log
def test_redo_selects_named_tasks_and_falls_back_to_all(tmp_path):
    runner, _ = make_runner(tmp_path)
    assert runner.run().outcome == "passed"
    all_tasks = runner._task_ids()
    assert all_tasks == ["TASK-1", "TASK-2", "TASK-3"][:len(all_tasks)]
    res = runner._redo("TASK-2: handle empty input\nTASK-9: ignored", "Reviewer notes", all_tasks)
    assert res.rerun == ("TASK-2",)
    assert runner._task_notes["TASK-2"] == ["Reviewer notes: handle empty input"]
    res = runner._redo("general feedback", "Human notes", all_tasks)
    assert res.rerun == tuple(sorted(all_tasks))
    assert all(any("general feedback" in n for n in runner._task_notes[t]) for t in all_tasks)


def test_snapshot_limit_skips_audit_with_warning_and_run_passes(tmp_path):
    runner, _ = make_runner(tmp_path, fs_over={"snapshot_max_files": 1})
    res = runner.run()
    assert res.outcome == "passed", res.report
    assert any("snapshot limit" in e.data.get("message", "") for e in types(runner, "warning"))
def _interrupt_at_first_checkpoint(tmp_path):
    runner, factory = make_runner(tmp_path, auto_checkpoints=False)
    handle = runner.start()
    wait_pending(runner)
    before = runner.recorder.snapshot()
    totals = runner.recorder.totals()
    handle.cancel("restart")
    assert handle.wait(15).outcome == "cancelled"
    return runner, factory, before, totals


def test_resume_restores_cumulative_metrics(tmp_path):
    runner, _, before, totals = _interrupt_at_first_checkpoint(tmp_path)
    assert totals["calls"] >= 2 and totals["tokens"]
    saved = runner.store.read_status()["metrics"]           # persisted in status.md
    assert saved["calls"]["Analyst"] == before["calls"]["Analyst"] and saved["wall_seconds"] > 0
    runner2, factory2 = make_runner(tmp_path, resume=runner.store.run_id)
    res = runner2.run()
    assert res.outcome == "passed" and res.summary["resumed"] is True
    s = res.summary
    assert s["calls"]["per_role"]["Analyst"] == before["calls"]["Analyst"]      # Analyst did not re-run
    assert s["calls"]["total"] == sum(s["calls"]["per_role"].values()) > totals["calls"]
    assert s["tokens"]["total"] > totals["tokens"] and s["tokens"]["per_role"]["Analyst"] == before["tokens"]["Analyst"]
    assert s["wall_seconds"] >= saved["wall_seconds"]
    assert s["stage_seconds"]["requirements"] == before["stage_seconds"].get("requirements", s["stage_seconds"]["requirements"])
    assert s["tests"]["pass_rate"] == 1.0


def test_resume_reuses_a_finished_review_but_not_an_unfinished_one(tmp_path):
    runner, factory, _, _ = _interrupt_at_first_checkpoint(tmp_path)
    assert [c.node_id for c in factory.created if c.role == "Reviewer"] == ["requirements:review"]
    rid = runner.store.run_id
    runner2, factory2 = make_runner(tmp_path, resume=rid)
    res = runner2.run()
    assert res.outcome == "passed"
    reviews = [c.node_id for c in factory2.created if c.role == "Reviewer"]
    assert "requirements:review" not in reviews and "design:review" in reviews      # only the finished one is reused
    reused = [e for e in types(runner2, "review") if e.data.get("reused")]
    assert [e.stage for e in reused] == ["requirements"]


def test_resume_does_not_reuse_a_review_when_the_artifact_changed(tmp_path):
    runner, _, _, _ = _interrupt_at_first_checkpoint(tmp_path)
    spec = runner.store.dir / "spec.md"
    spec.write_text(spec.read_text() + "\nA late human note.\n")
    runner2, factory2 = make_runner(tmp_path, resume=runner.store.run_id)
    runner2.run()
    assert "requirements:review" in [c.node_id for c in factory2.created if c.role == "Reviewer"]
