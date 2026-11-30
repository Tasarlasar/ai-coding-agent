"""Thread-safe collector of per-run metrics."""
from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any, Callable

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
        self.on_change: Callable[[], None] | None = None  # called after every update, outside the lock

    def _changed(self) -> None:
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception:  # noqa: BLE001
                pass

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
        self._changed()

    def record_retry(self, role: str) -> None:
        """Record one backoff retry."""
        with self._lock:
            self.retries[role] += 1
        self._changed()

    def record_stage(self, stage: str, seconds: float) -> None:
        """Record the duration of a stage."""
        with self._lock:
            self.stage_seconds[stage] = seconds
        self._changed()

    def record_debug(self, rounds: int, outcome: str) -> None:
        """Record the debug loop result."""
        with self._lock:
            self.debug_rounds, self.debug_outcome = rounds, outcome
        self._changed()

    def record_test(self, run: TestRun) -> None:
        """Remember the newest test run."""
        with self._lock:
            self.test = run

    def role_tokens(self, role: str) -> int:
        """Tokens the provider reported for one role so far."""
        with self._lock:
            return self.tokens.get(role) or 0
    def total_tokens(self) -> int:
        """Tokens the provider reported for the whole run so far."""
        with self._lock:
            return sum(v for v in self.tokens.values() if v)
    def totals(self) -> dict[str, Any]:
        """Return running totals for `metrics` events."""
        with self._lock:
            known = [v for v in self.tokens.values() if v is not None]
            return {"calls": sum(self.calls.values()), "tokens": sum(known) if known else None,
                    "retries": sum(self.retries.values())}

    def snapshot(self) -> dict[str, Any]:
        """Cumulative numbers in a JSON-safe form, persisted in status.md so a resumed run keeps them."""
        with self._lock:
            return {"calls": dict(self.calls), "tokens": dict(self.tokens), "complete": self.complete,
                    "retries": dict(self.retries), "stage_seconds": dict(self.stage_seconds),
                    "debug_rounds": self.debug_rounds, "debug_outcome": self.debug_outcome,
                    "models": dict(self.models)}
    def restore(self, data: Any) -> None:
        """Restore the numbers saved by `snapshot()` after a resume. Malformed data is ignored."""
        if not isinstance(data, dict):
            return
        def ints(raw: Any, nullable: bool = False) -> dict[str, int | None]:
            out: dict[str, int | None] = {}
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                        out[str(k)] = v
                    elif nullable and v is None:
                        out[str(k)] = None
            return out
        with self._lock:
            for k, v in ints(data.get("calls")).items():
                self.calls[k] += v or 0
            for k, v in ints(data.get("tokens"), True).items():
                self.tokens[k] = v  # restore runs on a fresh recorder, before any call is made
            for k, v in ints(data.get("retries")).items():
                self.retries[k] += v or 0
            raw = data.get("stage_seconds")
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        self.stage_seconds[str(k)] = float(v)
            if data.get("complete") is False:
                self.complete = False
            if isinstance(data.get("debug_rounds"), int) and not isinstance(data.get("debug_rounds"), bool):
                self.debug_rounds = data["debug_rounds"]
            if isinstance(data.get("debug_outcome"), str):
                self.debug_outcome = data["debug_outcome"]
            if isinstance(data.get("models"), dict):
                for k, v in data["models"].items():
                    if isinstance(v, str):
                        self.models.setdefault(str(k), v)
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
