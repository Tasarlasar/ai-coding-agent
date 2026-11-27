import random
import threading

import pytest

from agent.factory.clock import FakeClock
from agent.factory.events import EventBus
from agent.factory.provider_wrap import MeteredProvider, RunCancelled
from agent.factory.recorder import MetricsRecorder
from agent.factory.retry import RetryPolicy, backoff_delays
from agent.providers import ProviderError, Response
from agent.providers.fake import FakeProvider


def wrap(script, retries=3, cancel=None, cap=3, clock=None, rec=None, bus=None):
    return MeteredProvider(FakeProvider(script), "Developer", "TASK-1", "m", threading.BoundedSemaphore(cap),
                           RetryPolicy(retries), clock or FakeClock(), random.Random(1),
                           rec or MetricsRecorder(), bus, cancel or threading.Event())


def test_delay_bounds_and_cap():
    d = backoff_delays(6, 2, 30, 0.25, random.Random(0))
    for n, x in enumerate(d):
        full = min(30, 2 * 2 ** n)
        assert 0.75 * full <= x <= full


def test_retry_then_success_records_retries():
    rec, clock, bus = MetricsRecorder(), FakeClock(), EventBus("r")
    p = wrap([ProviderError("rate", retryable=True), ProviderError("rate", retryable=True), Response(text="ok", usage_total_tokens=7)],
             rec=rec, clock=clock, bus=bus)
    assert p.complete([], []).text == "ok"
    assert len(clock.sleeps) == 2 and rec.totals()["retries"] == 2 and rec.totals()["tokens"] == 7
    assert [e.type for e in bus.since(0)] == ["backoff", "backoff"]


def test_third_retry_exhausts_and_nonretryable_raises_at_once():
    err = ProviderError("rate limited", retryable=True)
    p = wrap([err] * 4)
    with pytest.raises(ProviderError) as ei:
        p.complete([], [])
    assert str(ei.value) == "rate limited"
    p = wrap([ProviderError("auth failed"), Response(text="never")])
    with pytest.raises(ProviderError):
        p.complete([], [])
    assert p.inner.script  # second item untouched


def test_cancel_before_call_and_during_backoff():
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(RunCancelled):
        wrap([Response(text="x")], cancel=cancel).complete([], [])
    cancel2 = threading.Event()
    clock = FakeClock()
    orig = clock.sleep
    clock.sleep = lambda s, c=None: (cancel2.set(), True)[1]
    with pytest.raises(RunCancelled):
        wrap([ProviderError("r", retryable=True)], cancel=cancel2, clock=clock).complete([], [])


def test_limiter_never_exceeds_cap():
    cap, inflight, peak = 2, [0], [0]
    lock = threading.Lock()

    class Slow:
        def complete(self, m, t):
            with lock:
                inflight[0] += 1; peak[0] = max(peak[0], inflight[0])
            threading.Event().wait(0.02)
            with lock:
                inflight[0] -= 1
            return Response(text="x")
    sem = threading.BoundedSemaphore(cap)
    ps = [MeteredProvider(Slow(), "R", None, "m", sem, RetryPolicy(0), FakeClock(), None, None, None, threading.Event())
          for _ in range(6)]
    ts = [threading.Thread(target=p.complete, args=([], [])) for p in ps]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert peak[0] <= cap
