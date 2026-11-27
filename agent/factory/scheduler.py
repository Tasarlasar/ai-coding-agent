"""Pure DAG scheduler state machine: no threads, no clock."""
from __future__ import annotations

from enum import Enum
from typing import Sequence

from agent.factory.graph import Node
from agent.factory.validator import find_cycle, owns_intersect


class Status(str, Enum):
    """Node status."""
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class SchedulerStuck(Exception):
    """Raised when pending work can never start (a deadlock in the declared graph)."""


def _intersect(a: Node, b: Node) -> bool:
    return any(owns_intersect(x, y) for x in a.owns for y in b.owns)


class Scheduler:
    """Tracks node status and decides which nodes may start, at most `cap` at once."""

    def __init__(self, nodes: Sequence[Node], cap: int) -> None:
        if cap < 1:
            raise ValueError("cap must be >= 1")
        self.cap = cap
        self._nodes: dict[str, Node] = {}
        self._status: dict[str, Status] = {}
        self._attempts: dict[str, int] = {}
        self.add_nodes(nodes)

    # ---- structure ----
    def add_nodes(self, nodes: Sequence[Node]) -> None:
        """Add nodes (dynamic expansion). Raises ValueError or SchedulerStuck on a bad graph."""
        for n in nodes:
            if n.id in self._nodes:
                raise ValueError(f"duplicate node {n.id}")
        pending = {n.id: n for n in nodes}
        for n in nodes:
            for d in n.deps:
                if d not in self._nodes and d not in pending:
                    raise ValueError(f"{n.id} depends on unknown {d}")
        self._nodes.update(pending)
        for n in nodes:
            self._status[n.id] = Status.PENDING
            self._attempts[n.id] = 0
        self._check_acyclic()

    def set_deps(self, node_id: str, deps: Sequence[str]) -> None:
        """Replace the dependencies of a PENDING node."""
        if self._status[node_id] != Status.PENDING:
            raise ValueError(f"{node_id} is not pending")
        for d in deps:
            if d not in self._nodes:
                raise ValueError(f"unknown dependency {d}")
        old = self._nodes[node_id]
        self._nodes[node_id] = Node(old.id, old.stage, old.kind, old.role, tuple(deps), old.owns, old.order)
        try:
            self._check_acyclic()
        except (SchedulerStuck, ValueError):
            self._nodes[node_id] = old
            raise

    def _live(self) -> list[Node]:
        return [n for n in self._nodes.values() if self._status[n.id] in (Status.PENDING, Status.RUNNING)]

    def _check_acyclic(self) -> None:
        edges = {n.id: [d for d in n.deps] for n in self._nodes.values()}
        cycle = find_cycle(edges)
        if cycle:
            raise ValueError("dependency cycle " + " -> ".join(cycle))
        live = self._live()
        wait = {n.id: [d for d in n.deps if self._status.get(d) in (Status.PENDING, Status.RUNNING)] for n in live}
        for a in live:
            for b in live:
                if a.id != b.id and a.owns and b.owns and b.order < a.order and _intersect(a, b):
                    wait[a.id].append(b.id)
        cycle = find_cycle(wait)
        if cycle:
            raise SchedulerStuck("ownership and dependencies deadlock: " + " -> ".join(cycle))

    def _dependents(self, node_id: str) -> set[str]:
        out: set[str] = set()
        frontier = [node_id]
        while frontier:
            cur = frontier.pop()
            for n in self._nodes.values():
                if cur in n.deps and n.id not in out:
                    out.add(n.id)
                    frontier.append(n.id)
        return out

    # ---- queries ----
    def node(self, node_id: str) -> Node:
        """Return a node."""
        return self._nodes[node_id]

    def status(self, node_id: str) -> Status:
        """Return a node's status."""
        return self._status[node_id]

    def attempts(self, node_id: str) -> int:
        """Return how many times the node has been started."""
        return self._attempts[node_id]

    def running(self) -> list[str]:
        """Ids of RUNNING nodes."""
        return [i for i, s in self._status.items() if s == Status.RUNNING]

    def finished(self) -> bool:
        """True when nothing is pending or running."""
        return not any(s in (Status.PENDING, Status.RUNNING) for s in self._status.values())

    def snapshot(self) -> list[tuple[Node, Status]]:
        """All nodes with their status in (order, id) order."""
        return [(n, self._status[n.id]) for n in sorted(self._nodes.values(), key=lambda n: (n.order, n.id))]

    def ready(self) -> list[Node]:
        """Nodes that may start now, deterministic order, at most cap minus running."""
        room = self.cap - len(self.running())
        if room <= 0:
            return []
        chosen: list[Node] = []
        busy = [self._nodes[i] for i in self.running()]
        for cand in sorted((self._nodes[i] for i, s in self._status.items() if s == Status.PENDING),
                           key=lambda n: (n.order, n.id)):
            if len(chosen) >= room:
                break
            if any(self._status[d] != Status.DONE for d in cand.deps):
                continue
            if cand.owns:
                if any(_intersect(cand, b) for b in busy + chosen):
                    continue
                dependents = self._dependents(cand.id)
                blocked = any(
                    o.id != cand.id and o.order < cand.order and o.owns and _intersect(cand, o)
                    and o.id not in dependents and self._status[o.id] in (Status.PENDING, Status.RUNNING)
                    for o in self._nodes.values())
                if blocked:
                    continue
            chosen.append(cand)
        return chosen

    # ---- transitions ----
    def mark_running(self, node_id: str) -> None:
        """PENDING -> RUNNING."""
        if self._status[node_id] != Status.PENDING:
            raise ValueError(f"{node_id} is not pending")
        self._status[node_id] = Status.RUNNING
        self._attempts[node_id] += 1

    def mark_done(self, node_id: str) -> None:
        """RUNNING -> DONE."""
        self._status[node_id] = Status.DONE

    def mark_cancelled(self, node_id: str) -> None:
        """RUNNING -> CANCELLED."""
        self._status[node_id] = Status.CANCELLED

    def mark_failed(self, node_id: str) -> list[str]:
        """RUNNING -> FAILED; transitive PENDING dependents become SKIPPED and are returned."""
        self._status[node_id] = Status.FAILED
        skipped = []
        for dep in sorted(self._dependents(node_id)):
            if self._status[dep] == Status.PENDING:
                self._status[dep] = Status.SKIPPED
                skipped.append(dep)
        return skipped

    def reset(self, node_ids: Sequence[str]) -> None:
        """Send finished nodes of the stage back to PENDING. Legal only while that stage's gate runs."""
        ids = list(node_ids)
        if not ids:
            return
        stage = self._nodes[ids[0]].stage
        gates = [n for n in self._nodes.values()
                 if n.kind == "gate" and n.stage == stage and self._status[n.id] == Status.RUNNING]
        if not gates or any(self._nodes[i].stage != stage for i in ids):
            raise ValueError("reset is legal only while the stage gate is running, for nodes of that stage")
        targets: set[str] = set(ids)
        for i in ids:
            targets |= {d for d in self._dependents(i) if self._nodes[d].stage == stage}
        for i in sorted(targets):
            st = self._status[i]
            if st in (Status.DONE, Status.FAILED, Status.SKIPPED, Status.CANCELLED) or (
                    st == Status.RUNNING and self._nodes[i].kind == "gate"):
                self._status[i] = Status.PENDING

    def restore(self, node_id: str, status: Status, attempts: int = 0) -> None:
        """Resume support: set a node's status directly (RUNNING is never restored)."""
        self._status[node_id] = Status.PENDING if status == Status.RUNNING else status
        self._attempts[node_id] = attempts

    def cancel_all(self) -> list[str]:
        """PENDING -> CANCELLED. Running nodes are left for the executor."""
        out = []
        for i, s in self._status.items():
            if s == Status.PENDING:
                self._status[i] = Status.CANCELLED
                out.append(i)
        return sorted(out)

    def check_stuck(self) -> None:
        """Raise SchedulerStuck if work remains but nothing can start or is running."""
        if not self.finished() and not self.running() and not self.ready():
            pend = sorted(i for i, s in self._status.items() if s == Status.PENDING)
            raise SchedulerStuck("nothing can start; pending: " + ", ".join(pend))
