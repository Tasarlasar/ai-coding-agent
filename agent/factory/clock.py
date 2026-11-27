"""Clock implementations: the real one and a deterministic fake for tests."""
from __future__ import annotations

import time

from agent.factory.retry import CancelLike


class SystemClock:
    """Wall clock with cancel-aware sleep."""

    def now(self) -> float:
        """Seconds since the epoch."""
        return time.time()

    def sleep(self, seconds: float, cancel: CancelLike | None = None) -> bool:
        """Sleep; return True if `cancel` fired first."""
        if cancel is None:
            time.sleep(seconds)
            return False
        return bool(cancel.wait(seconds))


class FakeClock:
    """Virtual time: sleeping advances the clock and records the request."""

    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self._now = start
        self.sleeps: list[float] = []

    def now(self) -> float:
        """Current virtual time."""
        return self._now

    def advance(self, seconds: float) -> None:
        """Move time forward."""
        self._now += seconds

    def sleep(self, seconds: float, cancel: CancelLike | None = None) -> bool:
        """Record the sleep and advance virtual time unless already cancelled."""
        if cancel is not None and cancel.is_set():
            return True
        self.sleeps.append(seconds)
        self._now += seconds
        return False
