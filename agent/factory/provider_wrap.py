"""Provider wrapper: concurrency limiter, backoff on retryable errors, metering, cancellation."""
from __future__ import annotations

import random
import threading
import time

from agent.factory.clock import SystemClock
from agent.factory.recorder import MetricsRecorder
from agent.factory.retry import Clock, RetryPolicy, backoff_delays
from agent.providers import Provider, ProviderError, Response


class RunCancelled(ProviderError):
    """Raised instead of a provider failure when the run was cancelled."""

    def __init__(self, message: str = "cancelled") -> None:
        super().__init__(message, retryable=False)


class BudgetExceeded(ProviderError):
    """Raised before a model call when a role or run token budget is used up. Never retried."""
    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)
class CallSpacer:
    """Keeps at least `interval` seconds between call starts across threads (for requests-per-minute limits)."""
    def __init__(self, interval: float, clock: Clock | None = None) -> None:
        self.interval = interval
        self.clock = clock or SystemClock()
        self._lock = threading.Lock()
        self._next = 0.0
    def wait(self, cancel: threading.Event | None = None) -> bool:
        """Block until this caller's slot; return True when cancelled while waiting."""
        if self.interval <= 0:
            return False
        with self._lock:
            now = self.clock.now()
            slot = max(now, self._next)
            self._next = slot + self.interval
        delay = slot - now
        return bool(delay > 0 and self.clock.sleep(delay, cancel))
class MeteredProvider:
    """Wraps a Provider for one agent run."""

    def __init__(self, inner: Provider, role: str, task_id: str | None, model: str | None,
                 limiter: threading.BoundedSemaphore, retry: RetryPolicy, clock: Clock | None,
                 rng: random.Random | None, recorder: MetricsRecorder | None, bus,
                 cancel: threading.Event, budget=None, spacer: CallSpacer | None = None,
                 stage: str = "") -> None:
        self.inner, self.role, self.task_id, self.model = inner, role, task_id, model
        self.limiter, self.retry = limiter, retry
        self.clock = clock or SystemClock()
        self.rng = rng or random.Random()
        self.recorder, self.bus, self.cancel = recorder, bus, cancel
        self.budget = budget  # callable returning an error text when a budget is exhausted, else None
        self.budget_hit: str | None = None
        self.spacer, self.stage = spacer, stage
        self.last_error: ProviderError | None = None

    def complete(self, messages: list[dict], tools: list[dict]) -> Response:
        """Call the inner provider with limiter, retries and metering."""
        delays = backoff_delays(self.retry.retries, self.retry.base_s, self.retry.max_s,
                                self.retry.jitter, self.rng)
        attempt = 0
        timeouts = 0
        while True:
            if self.cancel.is_set():
                raise RunCancelled()
            if self.budget is not None:
                problem = self.budget()
                if problem:
                    self.budget_hit = problem
                    raise BudgetExceeded(problem)
            queued = time.monotonic()
            start = queued
            try:
                with self.limiter:
                    if self.spacer is not None and self.spacer.wait(self.cancel):
                        raise RunCancelled()
                    start = time.monotonic()
                    resp = self.inner.complete(messages, tools)
            except ProviderError as exc:
                self.last_error = exc
                if isinstance(exc, RunCancelled) or not exc.retryable or attempt >= len(delays):
                    raise
                if getattr(exc, "code", None) == "provider_timeout":
                    timeouts += 1
                    if timeouts > 1:  # a timeout is retried once: the call is slow, not flaky
                        raise
                delay = delays[attempt]
                asked = getattr(exc, "retry_after", None)
                if isinstance(asked, (int, float)) and asked > 0:
                    delay = min(float(asked), self.retry.max_s)  # honor Retry-After, clamped to the cap
                attempt += 1
                if self.bus is not None:
                    self.bus.publish("backoff", role=self.role, task_id=self.task_id,
                                     attempt=attempt, delay_s=round(delay, 3))
                if self.recorder is not None:
                    self.recorder.record_retry(self.role, self.stage)
                if self.clock.sleep(delay, self.cancel):
                    raise RunCancelled() from None
                continue
            if self.recorder is not None:
                self.recorder.record_call(self.role, self.task_id, self.model,
                                          resp.usage_total_tokens, time.monotonic() - start,
                                          queue_seconds=start - queued)
            return resp
