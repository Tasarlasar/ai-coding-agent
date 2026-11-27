import threading
import time

import pytest

from agent.factory.checkpoints import CheckpointController
from agent.factory.events import EventBus


def make(enabled=None, auto=False):
    cancel = threading.Event()
    bus = EventBus("r")
    return CheckpointController(bus, enabled or {"design": True}, auto, cancel), bus, cancel


def ask_in_thread(c, stage="design", can_reject=True):
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("d", c.request(stage, ["design.md"], "s", can_reject)))
    t.start()
    for _ in range(100):
        if c.pending():
            break
        time.sleep(0.01)
    return t, out


def test_disabled_and_auto_approve_return_at_once():
    c, bus, _ = make({"design": False})
    assert c.request("design", [], "s").action == "approve" and bus.since(0) == []
    c, bus, _ = make({"design": True}, auto=True)
    assert c.request("design", [], "s").action == "approve"
    assert [e.type for e in bus.since(0)] == ["checkpoint_requested", "checkpoint_resolved"]


def test_pause_then_approve_from_another_thread():
    c, _, _ = make()
    t, out = ask_in_thread(c)
    assert "d" not in out and c.pending()[0].id == "ckpt-design-1"
    c.resolve("ckpt-design-1", "approve")
    t.join(2)
    assert out["d"].action == "approve"


def test_reject_needs_note_and_respects_limit():
    c, _, _ = make()
    t, out = ask_in_thread(c, can_reject=True)
    with pytest.raises(ValueError):
        c.resolve("ckpt-design-1", "reject", "  ")
    c.resolve("ckpt-design-1", "reject", "split the task")
    t.join(2)
    assert (out["d"].action, out["d"].note) == ("reject", "split the task")
    c2, _, _ = make()
    t, out = ask_in_thread(c2, can_reject=False)
    with pytest.raises(ValueError):
        c2.resolve("ckpt-design-1", "reject", "x")
    c2.resolve("ckpt-design-1", "abort")
    t.join(2)
    assert out["d"].action == "abort"


def test_unknown_and_double_resolve_raise_keyerror():
    c, _, _ = make()
    with pytest.raises(KeyError):
        c.resolve("nope", "approve")
    t, _ = ask_in_thread(c)
    c.resolve("ckpt-design-1", "approve"); t.join(2)
    with pytest.raises(KeyError):
        c.resolve("ckpt-design-1", "approve")
    with pytest.raises(ValueError):
        c.resolve("x", "maybe")


def test_cancel_while_waiting_aborts():
    c, _, cancel = make()
    t, out = ask_in_thread(c)
    cancel.set(); t.join(3)
    assert out["d"].action == "abort"
