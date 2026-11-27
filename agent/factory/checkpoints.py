"""Human approval checkpoints. `request` blocks a worker; `resolve` is called from another thread."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Mapping, Sequence


@dataclass(frozen=True)
class CheckpointDecision:
    """approve | reject | abort, with the human's note."""
    action: str
    note: str = ""


@dataclass
class PendingCheckpoint:
    """A checkpoint waiting for a decision."""
    id: str
    stage: str
    artifacts: tuple
    summary: str
    can_reject: bool
    decision: CheckpointDecision | None = None


class CheckpointController:
    """Creates checkpoints, waits for decisions and records them in status.md via `store`."""

    def __init__(self, bus, enabled: Mapping[str, bool], auto_approve: bool, cancel: threading.Event,
                 store=None) -> None:
        self.bus, self.enabled, self.auto_approve, self.cancel, self.store = bus, enabled, auto_approve, cancel, store
        self._cond = threading.Condition()
        self._pending: dict[str, PendingCheckpoint] = {}
        self._counts: dict[str, int] = {}
        self.history: list[tuple[str, str, bool]] = []

    def request(self, stage: str, artifacts: Sequence[str], summary: str, can_reject: bool = True,
                force: bool = False) -> CheckpointDecision:
        """Return a decision. Disabled stages and auto-approve return approve at once."""
        on = force or bool(self.enabled.get(stage, False))
        with self._cond:
            self._counts[stage] = self._counts.get(stage, 0) + 1
            cid = f"ckpt-{stage}-{self._counts[stage]}"
        if not on or self.auto_approve:
            if on:
                self._emit("checkpoint_requested", cid, stage, artifacts, summary, can_reject, auto=True)
                self.bus.publish("checkpoint_resolved", stage=stage, checkpoint_id=cid, action="approve", note="", auto=True)
                self.history.append((stage, "approve", True))
            return CheckpointDecision("approve")
        cp = PendingCheckpoint(cid, stage, tuple(artifacts), summary, can_reject)
        with self._cond:
            self._pending[cid] = cp
        if self.store is not None:
            self.store.update_extras(pending_checkpoint=stage, state="waiting_checkpoint")
        self._emit("checkpoint_requested", cid, stage, artifacts, summary, can_reject, auto=False)
        with self._cond:
            while cp.decision is None:
                if self.cancel.is_set():
                    cp.decision = CheckpointDecision("abort", "cancelled")
                    break
                self._cond.wait(0.2)
            self._pending.pop(cid, None)
        if self.store is not None:
            self.store.update_extras(pending_checkpoint="", state="running")
        self.bus.publish("checkpoint_resolved", stage=stage, checkpoint_id=cid, action=cp.decision.action,
                         note=cp.decision.note, auto=False)
        self.history.append((stage, cp.decision.action, False))
        return cp.decision

    def _emit(self, type_: str, cid: str, stage: str, artifacts, summary: str, can_reject: bool, auto: bool) -> None:
        self.bus.publish(type_, stage=stage, checkpoint_id=cid, artifacts=list(artifacts), summary=summary,
                         can_reject=can_reject, auto=auto)

    def resolve(self, checkpoint_id: str, action: str, note: str = "") -> None:
        """Record the human decision. Raises KeyError for an unknown id and ValueError for a bad request."""
        if action not in ("approve", "reject", "abort"):
            raise ValueError("action must be approve, reject or abort")
        with self._cond:
            cp = self._pending.get(checkpoint_id)
            if cp is None:
                raise KeyError(checkpoint_id)
            if action == "reject":
                if not note.strip():
                    raise ValueError("a note is required to reject")
                if not cp.can_reject:
                    raise ValueError("the revision limit is reached; approve or abort")
            cp.decision = CheckpointDecision(action, note.strip())
            self._cond.notify_all()

    def pending(self) -> list[PendingCheckpoint]:
        """Checkpoints waiting for a decision."""
        with self._cond:
            return [p for p in self._pending.values() if p.decision is None]
