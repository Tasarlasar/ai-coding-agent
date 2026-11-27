import random
import threading
import time

from agent.factory.events import EventBus
from agent.factory.executor import NodeResult, ParallelExecutor
from agent.factory.graph import Node
from agent.factory.scheduler import Scheduler, Status


def N(id, deps=(), owns=(), stage="coding", kind="agent"):
    num = int(id.split("-")[1])
    return Node(id, stage, kind, "Developer", tuple(deps), frozenset(owns), 2000 + num)


def run(nodes, work, cap=3, cancel=None, **kw):
    cancel = cancel or threading.Event()
    ex = ParallelExecutor(Scheduler(nodes, cap), work, cancel, **kw)
    ex.run()
    return ex


def test_cap_three_all_in_flight_simultaneously():
    barrier = threading.Barrier(3, timeout=5)

    def work(node):
        barrier.wait()  # releases only when three are running at once
        return NodeResult(True)
    ex = run([N(f"TASK-{i}") for i in (1, 2, 3)], work)
    assert all(ex.scheduler.status(f"TASK-{i}") == Status.DONE for i in (1, 2, 3))


def test_cap_two_never_exceeds_two():
    lock, cur, peak = threading.Lock(), [0], [0]

    def work(node):
        with lock:
            cur[0] += 1; peak[0] = max(peak[0], cur[0])
        time.sleep(0.03)
        with lock:
            cur[0] -= 1
        return NodeResult(True)
    run([N(f"TASK-{i}") for i in range(1, 7)], work, cap=2)
    assert peak[0] == 2


def test_same_file_tasks_never_overlap_and_dependent_waits():
    lock, active, overlaps, order = threading.Lock(), set(), [], []

    def work(node):
        with lock:
            if any(a != node.id and a in ("TASK-1", "TASK-2") for a in active):
                overlaps.append(node.id)
            active.add(node.id); order.append(("start", node.id))
        time.sleep(0.03)
        with lock:
            active.discard(node.id); order.append(("end", node.id))
        return NodeResult(True)
    run([N("TASK-1", owns=["a.py"]), N("TASK-2", owns=["a.py"]), N("TASK-3", deps=["TASK-1", "TASK-2"])], work)
    assert overlaps == []
    assert order.index(("end", "TASK-1")) < order.index(("start", "TASK-2"))
    assert order.index(("end", "TASK-2")) < order.index(("start", "TASK-3"))


def test_deterministic_dispatch_merge_across_random_durations():
    nodes = [N("TASK-1"), N("TASK-2"), N("TASK-3", deps=["TASK-1"]), N("TASK-4", deps=["TASK-2"]),
             N("TASK-5", deps=["TASK-3", "TASK-4"])]
    rows = set()
    for seed in range(20):
        rng = random.Random(seed)
        delays = {n.id: rng.random() * 0.01 for n in nodes}

        def work(node):
            time.sleep(delays[node.id])
            return NodeResult(True)
        ex = run(nodes, work)
        rows.add(tuple((n.id, s.value) for n, s in ex.scheduler.snapshot()))
    assert len(rows) == 1


def test_failure_skips_dependents_siblings_finish_then_cancel_set():
    cancel = threading.Event()
    seen_cancel = {}
    gate = threading.Event()

    def work(node):
        if node.id == "TASK-1":
            raise RuntimeError("boom")
        if node.id == "TASK-2":
            gate.wait(2)
            seen_cancel["during_sibling"] = cancel.is_set()
        return NodeResult(True)
    nodes = [N("TASK-1"), N("TASK-2"), N("TASK-3", deps=["TASK-1"]),
             Node("coding:gate", "coding", "gate", "Reviewer", ("TASK-1", "TASK-2", "TASK-3"), frozenset(), 2999)]
    ex = ParallelExecutor(Scheduler(nodes, 3), work, cancel)
    threading.Timer(0.3, gate.set).start()
    ex.run()
    s = ex.scheduler
    assert s.status("TASK-1") == Status.FAILED and s.status("TASK-3") == Status.SKIPPED
    assert s.status("TASK-2") == Status.DONE and s.status("coding:gate") == Status.SKIPPED
    assert seen_cancel["during_sibling"] is False
    assert cancel.is_set() and ex.cancel_reason == "stage coding failed"
    assert threading.active_count() <= 2 + 1 and not [t for t in threading.enumerate() if t.name.startswith("ThreadPool")]


def test_cancel_stops_pending_and_joins_workers():
    cancel = threading.Event()

    def work(node):
        cancel.wait(5)
        return NodeResult(False, "cancelled")
    nodes = [N(f"TASK-{i}") for i in range(1, 6)]
    ex = ParallelExecutor(Scheduler(nodes, 2), work, cancel)
    threading.Timer(0.2, cancel.set).start()
    ex.run()
    sts = {i: ex.scheduler.status(i) for i in (f"TASK-{i}" for i in range(1, 6))}
    assert set(sts.values()) == {Status.CANCELLED}
    assert not [t for t in threading.enumerate() if t.name.startswith("ThreadPool")]


def test_markers_run_inline_and_after_done_expands():
    nodes = [Node("design:gate", "design", "gate", "Reviewer", (), frozenset(), 1999),
             Node("coding:expanded", "coding", "marker", None, ("design:gate",), frozenset(), 2000),
             Node("coding:gate", "coding", "gate", "Reviewer", ("coding:expanded",), frozenset(), 2999)]
    ran = []

    def after(node, res, sched):
        if node.id == "design:gate":
            sched.add_nodes([N("TASK-1", deps=["coding:expanded"])])
            sched.set_deps("coding:gate", ["coding:expanded", "TASK-1"])

    def work(node):
        ran.append(node.id)
        return NodeResult(True)
    run(nodes, work, after_done=after)
    assert ran.index("TASK-1") < ran.index("coding:gate")


def test_rerun_resets_through_coordinator():
    count = {"gate": 0, "t": 0}

    def work(node):
        if node.id == "TASK-1":
            count["t"] += 1
        if node.id == "coding:gate":
            count["gate"] += 1
            return NodeResult(True, rerun=("TASK-1",)) if count["gate"] == 1 else NodeResult(True)
        return NodeResult(True)
    nodes = [N("TASK-1"), Node("coding:gate", "coding", "gate", "Reviewer", ("TASK-1",), frozenset(), 2999)]
    ex = run(nodes, work)
    assert count == {"gate": 2, "t": 2} and ex.scheduler.attempts("TASK-1") == 2


def test_events_published_for_status_changes():
    bus = EventBus("r")
    run([N("TASK-1")], lambda n: NodeResult(True), bus=bus)
    assert [e.data["status"] for e in bus.since(0)] == ["running", "done"]
