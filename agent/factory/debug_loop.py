"""The bounded test -> debug -> retest loop and the debugger scope. Pure."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Mapping

from agent.factory.formats import Document
from agent.factory.testrun import TestRun

DEFAULT_MAX_ROUNDS = 5


@dataclass
class DebugOutcome:
    """Result of the loop: passed, debug_limit, debugger_failed or cancelled."""
    outcome: str
    rounds: int
    last: TestRun


class DebugLoop:
    """Runs at most `max_rounds` Debugger rounds, retesting after each one."""

    def __init__(self, initial: TestRun, run_tests: Callable[[], TestRun],
                 run_debugger: Callable[[int, TestRun], bool], max_rounds: int = DEFAULT_MAX_ROUNDS,
                 bus_emit: Callable[[str, dict], None] | None = None, start_round: int = 0,
                 cancelled: Callable[[], bool] = lambda: False) -> None:
        self.initial, self.run_tests, self.run_debugger = initial, run_tests, run_debugger
        self.max_rounds, self.emit, self.start_round, self.cancelled = max_rounds, bus_emit, start_round, cancelled

    def run(self) -> DebugOutcome:
        """Round 0 is the initial result. Stops at the first pass or after `max_rounds` rounds."""
        rounds, last = self.start_round, self.initial
        outcome = None
        while not last.passed and rounds < self.max_rounds:
            if self.cancelled():
                return DebugOutcome("cancelled", rounds, last)
            rounds += 1
            if self.emit:
                self.emit("debug_round", {"round": rounds, "max": self.max_rounds, "passed": False})
            if not self.run_debugger(rounds, last):
                outcome = "debugger_failed" if not self.cancelled() else "cancelled"
                break
            last = self.run_tests()
            if self.emit:
                self.emit("debug_round", {"round": rounds, "max": self.max_rounds, "passed": last.passed,
                                          "retested": True})
        if outcome is None:
            outcome = "passed" if last.passed else "debug_limit"
        return DebugOutcome(outcome, rounds, last)


_FAILED = re.compile(r"^FAILED\s+([^\s:]+)", re.M)
_LOC = re.compile(r"^([\w./-]+\.py):\d+", re.M)


def failing_files(output: str) -> list[str]:
    """Test files named in failing pytest output."""
    found = _FAILED.findall(output) + _LOC.findall(output)
    return sorted(set(found))


def debug_scope(output: str, docs: Mapping[str, Document]) -> tuple[list[str], list[str]]:
    """Return (TASK ids, owned paths) the Debugger may change, never including tests/."""
    tests = docs.get("tests.md")
    tasks = docs.get("tasks.md")
    all_tasks = [e for e in (tasks.entries if tasks else []) if e.type == "TASK"]
    failing = failing_files(output)
    reqs: set[str] = set()
    if tests:
        for t in tests.entries:
            if t.type == "TEST" and str(t.fields.get("file", "")) in failing:
                reqs.update(t.list_field("verifies"))
    chosen = [t for t in all_tasks if reqs & set(t.list_field("reqs"))] or all_tasks
    owns: list[str] = []
    for t in chosen:
        for p in t.list_field("owns"):
            if p not in owns and not p.startswith("tests/"):
                owns.append(p)
    return [t.id for t in chosen], owns
