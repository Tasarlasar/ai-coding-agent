import pytest

from agent.factory.graph import Node
from agent.factory.scheduler import Scheduler, SchedulerStuck, Status


def N(id, deps=(), owns=(), order=None, stage="coding", kind="agent"):
    num = int(id.split("-")[1]) if "-" in id and id.split("-")[1].isdigit() else 0
    return Node(id, stage, kind, "Developer", tuple(deps), frozenset(owns), order if order is not None else 2000 + num)


def ids(nodes):
    return [n.id for n in nodes]


def test_cap_limits_ready():
    s = Scheduler([N(f"TASK-{i}") for i in range(1, 6)], cap=3)
    assert ids(s.ready()) == ["TASK-1", "TASK-2", "TASK-3"]
    s.mark_running("TASK-1")
    assert ids(s.ready()) == ["TASK-2", "TASK-3"]
    s2 = Scheduler([N(f"TASK-{i}") for i in range(1, 6)], cap=2)
    assert len(s2.ready()) == 2


def test_dependencies_gate_start():
    s = Scheduler([N("TASK-1"), N("TASK-2", deps=["TASK-1"])], cap=3)
    assert ids(s.ready()) == ["TASK-1"]
    s.mark_running("TASK-1"); s.mark_done("TASK-1")
    assert ids(s.ready()) == ["TASK-2"]


def test_same_file_serialized_lower_first():
    s = Scheduler([N("TASK-3", owns=["a.py"]), N("TASK-2", owns=["a.py"]), N("TASK-4", owns=["b.py"])], cap=3)
    assert ids(s.ready()) == ["TASK-2", "TASK-4"]
    s.mark_running("TASK-2"); s.mark_running("TASK-4")
    assert s.ready() == []
    s.mark_done("TASK-2")
    assert ids(s.ready()) == ["TASK-3"]


def test_directory_ownership_intersects():
    s = Scheduler([N("TASK-1", owns=["src/"]), N("TASK-2", owns=["src/x.py"])], cap=3)
    assert ids(s.ready()) == ["TASK-1"]


def test_failure_skips_dependents_only():
    s = Scheduler([N("TASK-1"), N("TASK-2", deps=["TASK-1"]), N("TASK-3", deps=["TASK-2"]), N("TASK-4")], cap=3)
    s.mark_running("TASK-1")
    assert s.mark_failed("TASK-1") == ["TASK-2", "TASK-3"]
    assert s.status("TASK-4") == Status.PENDING and s.status("TASK-3") == Status.SKIPPED


def test_cycles_and_deadlock_rejected_by_add_nodes():
    with pytest.raises(SchedulerStuck):
        Scheduler([N("TASK-1", owns=["a.py"], deps=["TASK-2"]), N("TASK-2", owns=["a.py"])], cap=3)
    with pytest.raises(SchedulerStuck):  # indirect, through a directory
        Scheduler([N("TASK-1", owns=["a/y.py"], deps=["TASK-3"]), N("TASK-2", owns=["a/"]),
                   N("TASK-3", owns=["a/x.py"])], cap=3)
    with pytest.raises(ValueError):
        Scheduler([N("TASK-1", deps=["TASK-2"]), N("TASK-2", deps=["TASK-1"])], cap=3)


def test_set_deps_only_pending_and_no_cycle():
    s = Scheduler([N("TASK-1"), N("TASK-2")], cap=3)
    s.set_deps("TASK-2", ["TASK-1"])
    with pytest.raises(ValueError):
        s.set_deps("TASK-1", ["TASK-2"])
    s.mark_running("TASK-1")
    with pytest.raises(ValueError):
        s.set_deps("TASK-1", [])


def gate_graph():
    return [N("TASK-1"), N("TASK-2", deps=["TASK-1"]), N("TASK-3"),
            Node("coding:gate", "coding", "gate", "Reviewer", ("TASK-1", "TASK-2", "TASK-3"), frozenset(), 2999)]


def test_reset_requires_running_gate_and_resets_dependents():
    s = Scheduler(gate_graph(), cap=3)
    for i in ("TASK-1", "TASK-3"):
        s.mark_running(i); s.mark_done(i)
    s.mark_running("TASK-2"); s.mark_done("TASK-2")
    with pytest.raises(ValueError):
        s.reset(["TASK-1"])
    s.mark_running("coding:gate")
    s.reset(["TASK-1", "coding:gate"])
    assert s.status("TASK-1") == Status.PENDING and s.status("TASK-2") == Status.PENDING
    assert s.status("TASK-3") == Status.DONE and s.status("coding:gate") == Status.PENDING
    assert s.attempts("TASK-2") == 1


def test_cancel_all_and_snapshot_order():
    s = Scheduler([N("TASK-2"), N("TASK-1")], cap=1)
    assert [n.id for n, _ in s.snapshot()] == ["TASK-1", "TASK-2"]
    s.mark_running("TASK-1")
    assert s.cancel_all() == ["TASK-2"] and not s.finished()


def test_check_stuck():
    s = Scheduler([N("TASK-1", deps=["TASK-9"]), N("TASK-9", deps=[])], cap=1)
    s.mark_running("TASK-9"); s.mark_failed("TASK-9")
    assert s.finished()
