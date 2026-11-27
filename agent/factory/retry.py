"""Backoff arithmetic and the clock/cancel protocols. Pure: no threading import."""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Protocol


class CancelLike(Protocol):
    """Anything with a cancel flag: threading.Event satisfies it."""

    def is_set(self) -> bool: ...
    def wait(self, timeout: float | None = None) -> bool: ...


class Clock(Protocol):
    """Time source. `sleep` returns True when cancelled early."""

    def now(self) -> float: ...
    def sleep(self, seconds: float, cancel: CancelLike | None = None) -> bool: ...


@dataclass(frozen=True)
class RetryPolicy:
    """Retry settings: number of retries, base delay, cap and jitter."""
    retries: int = 3
    base_s: float = 2.0
    max_s: float = 30.0
    jitter: float = 0.25


def backoff_delays(retries: int, base: float, max_s: float, jitter: float, rng: random.Random) -> list[float]:
    """Return `retries` delays: min(max_s, base * 2**n) reduced by up to `jitter` of itself."""
    out = []
    for n in range(retries):
        d = min(max_s, base * 2 ** n)
        out.append(d * (1 - jitter * rng.random()))
    return out
