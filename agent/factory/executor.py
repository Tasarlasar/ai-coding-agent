"""Coordinator loop and worker pool that run the scheduler's ready nodes concurrently."""
from __future__ import annotations

import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from agent.factory.clock import SystemClock
from agent.factory.graph import Node
from agent.factory.scheduler import Scheduler, Status
from agent.factory.retry import Clock

RERUN_GATES = ("coding:gate", "testing:gate")


@dataclass
class NodeResult:
    """Outcome of one node. `rerun` is only valid for coding:gate and testing:gate."""
    ok: bool
    error: str | None = None
    outputs: tuple = ()
    rerun: tuple = ()


def _iso(ts: float) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class ParallelExecutor:
    """Single coordinator thread owns the Scheduler; workers only run `work(node)`."""

    def __init__(self, scheduler: Scheduler, work: Callable[[Node], NodeResult], cancel: threading.Event,
                 bus=None, clock: Clock | None = None, fail_fast: bool = False,
                 after_done: Callable[[Node, NodeResult, Scheduler], None] | None = None,
                 on_marker: Callable[[Node], None] | None = None,
                 on_change: Callable[[list], None] | None = None,
                 scrub: Callable[[str], str] | None = None,
                 pause: threading.Event | None = None) -> None:
        self.scheduler, self.work, self.cancel = scheduler, work, cancel
        self.bus, self.clock = bus, clock or SystemClock()
        self.fail_fast, self.after_done, self.on_marker = fail_fast, after_done, on_marker
        self.on_change, self.scrub = on_change, scrub or (lambda s: s)
        self.pause = pause
        self.started: dict[str, str] = {}
        self.ended: dict[str, str] = {}
        self.results: dict[str, NodeResult] = {}
        self.dispatch_order: list[str] = []
        self.cancel_reason: str | None = None
        self._q: queue.Queue = queue.Queue()
        self._cancel_applied = False

    # ---- helpers ----
    def _emit(self, node_id: str, status: Status, reason: str | None = None) -> None:
        if self.bus is not None:
            self.bus.publish("node_status", role=self.scheduler.node(node_id).role, task_id=node_id,
                             stage=self.scheduler.node(node_id).stage, node_id=node_id,
                             status=status.value, attempt=self.scheduler.attempts(node_id), reason=reason)

    def rows(self) -> list[tuple]:
        """Snapshot rows for status.md: (node, status, attempts, started, ended)."""
        return [(n, s, self.scheduler.attempts(n.id), self.started.get(n.id), self.ended.get(n.id))
                for n, s in self.scheduler.snapshot()]

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change(self.rows())

    def _wrapped(self, node: Node) -> None:
        try:
            res = self.work(node)
            if not isinstance(res, NodeResult):
                res = NodeResult(False, "internal error: worker returned no result")
        except BaseException as exc:  # noqa: BLE001
            res = NodeResult(False, self.scrub(f"{type(exc).__name__}: {exc}".split("\n")[0][:200]))
        self._q.put((node.id, res))

    def _apply_cancel(self) -> None:
        if not self._cancel_applied:
            self._cancel_applied = True
            for nid in self.scheduler.cancel_all():
                self._emit(nid, Status.CANCELLED, self.cancel_reason)
            self._changed()

    def _stage_failed_check(self) -> None:
        """Set the cancel flag once a stage with a failed node has fully settled (DES-12 rule b)."""
        if self.cancel.is_set():
            return
        by_stage: dict[str, list[Status]] = {}
        for n, s in self.scheduler.snapshot():
            by_stage.setdefault(n.stage, []).append(s)
        for stage, sts in by_stage.items():
            if Status.FAILED in sts and Status.PENDING not in sts and Status.RUNNING not in sts:
                self.cancel_reason = f"stage {stage} failed"
                self.cancel.set()
                return

    # ---- main loop ----
    def run(self) -> dict[str, NodeResult]:
        """Run until the scheduler is finished. Joins every worker before returning."""
        pool = ThreadPoolExecutor(max_workers=self.scheduler.cap)
        in_flight = 0
        try:
            while True:
                if self.cancel.is_set():
                    self._apply_cancel()
                elif self.pause is None or not self.pause.is_set():
                    progressed = True
                    while progressed:
                        progressed = False
                        for node in self.scheduler.ready():
                            self.scheduler.mark_running(node.id)
                            self.started[node.id] = _iso(self.clock.now())
                            self._emit(node.id, Status.RUNNING)
                            progressed = True
                            if node.kind == "marker":
                                if self.on_marker:
                                    self.on_marker(node)
                                self.scheduler.mark_done(node.id)
                                self.ended[node.id] = _iso(self.clock.now())
                                self.results[node.id] = NodeResult(True)
                                self._emit(node.id, Status.DONE)
                            else:
                                self.dispatch_order.append(node.id)
                                in_flight += 1
                                pool.submit(self._wrapped, node)
                    self._changed()
                if self.scheduler.finished():
                    break
                if in_flight == 0:
                    if self.cancel.is_set():
                        break
                    if self.pause is None or not self.pause.is_set():
                        self.scheduler.check_stuck()
                try:
                    node_id, res = self._q.get(timeout=0.2)
                except queue.Empty:
                    continue
                in_flight -= 1
                self._finish(node_id, res)
        finally:
            pool.shutdown(wait=True)
        return self.results

    def _finish(self, node_id: str, res: NodeResult) -> None:
        sched = self.scheduler
        node = sched.node(node_id)
        self.ended[node_id] = _iso(self.clock.now())
        if res.ok and res.rerun and node_id not in RERUN_GATES:
            res = NodeResult(False, "internal error: rerun is only valid for gate nodes")
        if res.ok and res.rerun:
            sched.reset(tuple(res.rerun) + (node_id,))
            self._emit(node_id, Status.PENDING, "rerun")
        elif res.ok:
            sched.mark_done(node_id)
            self.results[node_id] = res
            self._emit(node_id, Status.DONE)
            if self.after_done is not None:
                self.after_done(node, res, sched)
        elif res.error == "cancelled" or (self.cancel.is_set() and res.error in (None, "cancelled")):
            sched.mark_cancelled(node_id)
            self.results[node_id] = res
            self._emit(node_id, Status.CANCELLED, "cancelled")
        else:
            skipped = sched.mark_failed(node_id)
            self.results[node_id] = res
            self._emit(node_id, Status.FAILED, res.error)
            for s in skipped:
                self._emit(s, Status.SKIPPED, f"{node_id} failed")
            if self.fail_fast and not self.cancel.is_set():
                self.cancel_reason = f"{node_id} failed"
                self.cancel.set()
        self._stage_failed_check()
        self._changed()
