"""Thread-safe collector of per-run metrics."""
from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

from agent.factory.metrics import RunSummary, parse_pytest_summary
from agent.factory.testrun import TestRun


class MetricsRecorder:
    """Collects calls, tokens, retries, stage times and debug/test results under one lock."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls: dict[str, int] = defaultdict(int)
        self.tokens: dict[str, int | None] = {}
        self.complete = True
        self.retries: dict[str, int] = defaultdict(int)
        self.stage_seconds: dict[str, float] = {}
        self.debug_rounds = 0
        self.debug_outcome = "not_run"
        self.test: TestRun | None = None
        self.models: dict[str, str] = {}

    def record_call(self, role: str, task_id: str | None, model: str | None, tokens: int | None, seconds: float) -> None:
        """Record one model call; tokens None means the provider did not report usage."""
        with self._lock:
            self.calls[role] += 1
            if model:
                self.models.setdefault(role, model)
            if tokens is None:
                self.complete = False
                self.tokens.setdefault(role, None)
            else:
                self.tokens[role] = (self.tokens.get(role) or 0) + tokens

    def record_retry(self, role: str) -> None:
        """Record one backoff retry."""
        with self._lock:
            self.retries[role] += 1

    def record_stage(self, stage: str, seconds: float) -> None:
        """Record the duration of a stage."""
        with self._lock:
            self.stage_seconds[stage] = seconds

    def record_debug(self, rounds: int, outcome: str) -> None:
        """Record the debug loop result."""
        with self._lock:
            self.debug_rounds, self.debug_outcome = rounds, outcome

    def record_test(self, run: TestRun) -> None:
        """Remember the newest test run."""
        with self._lock:
            self.test = run

    def totals(self) -> dict[str, Any]:
        """Return running totals for `metrics` events."""
        with self._lock:
            known = [v for v in self.tokens.values() if v is not None]
            return {"calls": sum(self.calls.values()), "tokens": sum(known) if known else None,
                    "retries": sum(self.retries.values())}

    def restore(self, calls: int = 0, tokens: int | None = None, retries: int = 0) -> None:
        """Restore totals from status.md after a resume, attributed to the pseudo role `previous`."""
        with self._lock:
            if calls:
                self.calls["previous"] += calls
            if tokens is not None:
                self.tokens["previous"] = tokens
            if retries:
                self.retries["previous"] += retries

    def finish(self, **info: Any) -> RunSummary:
        """Build the RunSummary; `info` supplies run id, idea, outcome, times and other facts."""
        with self._lock:
            known = [v for v in self.tokens.values() if v is not None]
            tests: dict[str, Any] = {}
            if self.test is not None:
                counts = parse_pytest_summary(self.test.output)
                if counts:
                    p, f, e = counts
                    total = p + f + e
                    tests = {"passed": p, "failed": f, "errors": e, "total": total,
                             "pass_rate": (p / total) if total else None}
                else:
                    tests = {"passed": None, "failed": None, "errors": None, "total": None,
                             "pass_rate": None}
                tests["command"] = self.test.command
                tests["exit_code"] = self.test.exit_code
            return RunSummary(
                calls_total=sum(self.calls.values()), calls_per_role=dict(self.calls),
                tokens_total=sum(known) if known else None, tokens_per_role=dict(self.tokens),
                tokens_complete=self.complete, models=dict(self.models),
                retries_total=sum(self.retries.values()), retries_per_role=dict(self.retries),
                stage_seconds=dict(self.stage_seconds), debug_rounds=self.debug_rounds,
                debug_outcome=self.debug_outcome, tests=tests, **info)
