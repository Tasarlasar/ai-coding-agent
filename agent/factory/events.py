"""Ordered, thread-safe event bus shared by the CLI and the IDE."""
from __future__ import annotations

import sys
import threading
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class FactoryEvent:
    """One event. `seq` is strictly increasing per bus."""
    seq: int
    ts: str
    run_id: str
    type: str
    role: str | None
    task_id: str | None
    stage: str | None
    data: Mapping[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict:
        """Return a JSON-serializable dict."""
        return {"seq": self.seq, "ts": self.ts, "run_id": self.run_id, "type": self.type,
                "role": self.role, "task_id": self.task_id, "stage": self.stage, "data": dict(self.data)}


EventListener = Callable[[FactoryEvent], None]


def _scrub_value(value: Any, scrub: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, Mapping):
        return {k: _scrub_value(v, scrub) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(v, scrub) for v in value]
    return value


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ts * 1000) % 1000:03d}Z"


class EventBus:
    """Assigns sequence numbers under a lock and delivers events to listeners in order."""

    def __init__(self, run_id: str, now: Callable[[], float] | None = None,
                 scrub: Callable[[str], str] | None = None, history: int = 5000) -> None:
        import time
        self.run_id = run_id
        self._now = now or time.time
        self._scrub = scrub or (lambda s: s)
        self._lock = threading.Lock()
        self._deliver_lock = threading.Lock()
        self._seq = 0
        self._ring: deque[FactoryEvent] = deque(maxlen=history)
        self._pending: deque[FactoryEvent] = deque()
        self._listeners: list[EventListener] = []
        self._failed: set[int] = set()
        self._local = threading.local()

    def publish(self, type: str, *, role: str | None = None, task_id: str | None = None,
                stage: str | None = None, **data: Any) -> FactoryEvent:
        """Publish an event; every string in `data` is scrubbed first."""
        if getattr(self._local, "delivering", False):
            print("event bus: nested publish from a listener dropped", file=sys.stderr)
            return FactoryEvent(0, "", self.run_id, type, role, task_id, stage, {})
        clean = _scrub_value(data, self._scrub)
        with self._lock:
            self._seq += 1
            ev = FactoryEvent(self._seq, _iso(self._now()), self.run_id, type, role, task_id, stage, clean)
            self._ring.append(ev)
            self._pending.append(ev)
        failures: list[int] = []
        with self._deliver_lock:
            self._local.delivering = True
            try:
                while True:
                    with self._lock:
                        if not self._pending:
                            break
                        nxt = self._pending.popleft()
                        listeners = tuple(self._listeners)
                    for fn in listeners:
                        try:
                            fn(nxt)
                        except Exception:  # noqa: BLE001
                            if id(fn) not in self._failed:
                                self._failed.add(id(fn))
                                failures.append(id(fn))
            finally:
                self._local.delivering = False
        for _ in failures:
            self.publish("warning", message="an event listener failed and was ignored")
        return ev

    def subscribe(self, listener: EventListener) -> Callable[[], None]:
        """Add a listener; returns a function that removes it."""
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)
        return unsubscribe

    def since(self, seq: int) -> list[FactoryEvent]:
        """Events with a sequence number greater than `seq`, oldest first."""
        with self._lock:
            return [e for e in self._ring if e.seq > seq]

    def last_seq(self) -> int:
        """Highest sequence number issued."""
        with self._lock:
            return self._seq
