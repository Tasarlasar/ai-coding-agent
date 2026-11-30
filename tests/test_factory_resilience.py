import random
import threading
import pytest
from agent.factory import errors
from agent.factory.clock import FakeClock
from agent.factory.metrics import merge_parallel, parallel_stats
from agent.factory.provider_wrap import CallSpacer, MeteredProvider
from agent.factory.recorder import MetricsRecorder
from agent.factory.retry import RetryPolicy
from agent.providers import ProviderError, Response
from agent.providers.fake import FakeProvider
from factory_fixtures import make_runner


def wrap(script, retries=5, clock=None, rec=None, spacer=None, stage="coding"):
    return MeteredProvider(FakeProvider(script), "Developer", "TASK-1", "m", threading.BoundedSemaphore(2),
                           RetryPolicy(retries, 2.0, 30.0), clock or FakeClock(), random.Random(1),
                           rec or MetricsRecorder(), None, threading.Event(), None, spacer, stage)


def rate(after=None):
    return ProviderError("rate limited", retryable=True, code="provider_rate_limited", retry_after=after)


def test_retry_after_is_honored_and_clamped_to_the_cap():
    clock, rec = FakeClock(), MetricsRecorder()
    p = wrap([rate(7), rate(500), rate(None), Response(text="ok")], clock=clock, rec=rec)
    assert p.complete([], []).text == "ok"
    assert clock.sleeps[0] == 7 and clock.sleeps[1] == 30       # server value, then clamped to backoff_max_s
    assert 1.0 <= clock.sleeps[2] <= 8.0                         # computed backoff with jitter
    assert rec.totals()["retries"] == 3 and rec.snapshot()["stage_retries"] == {"coding": 3}


def test_five_rate_limits_survive_and_sixth_fails_with_code():
    clock = FakeClock()
    assert wrap([rate()] * 5 + [Response(text="ok")], clock=clock).complete([], []).text == "ok"
    assert len(clock.sleeps) == 5 and clock.now() > 1_800_000_000.0   # virtual time only, no real sleeping
    with pytest.raises(ProviderError) as ei:
        wrap([rate()] * 6, clock=FakeClock()).complete([], [])
    assert ei.value.code == "provider_rate_limited"


def test_timeout_is_retried_once_and_auth_never():
    t = ProviderError("timed out", retryable=True, code="provider_timeout")
    clock = FakeClock()
    assert wrap([t, Response(text="ok")], clock=clock).complete([], []).text == "ok" and len(clock.sleeps) == 1
    with pytest.raises(ProviderError):
        wrap([t, t, Response(text="never")], clock=FakeClock()).complete([], [])
    p = wrap([ProviderError("auth", code="provider_auth"), Response(text="never")])
    with pytest.raises(ProviderError):
        p.complete([], [])
    assert p.inner.script


def test_min_call_interval_spaces_calls_on_the_fake_clock():
    clock = FakeClock()
    spacer = CallSpacer(5.0, clock)
    p = wrap([Response(text="a"), Response(text="b"), Response(text="c")], clock=clock, spacer=spacer)
    for _ in range(3):
        p.complete([], [])
    assert clock.sleeps == [5.0, 5.0]                            # first call is immediate
    assert CallSpacer(0, clock).wait() is False


def test_queue_and_model_time_are_recorded():
    rec = MetricsRecorder()
    rec.record_call("A", None, "m", 1, 2.0, queue_seconds=0.5)
    snap = rec.snapshot()
    assert snap["model_wait"] == 2.0 and snap["queue_wait"] == 0.5


def test_parallel_stats_and_merge():
    s = parallel_stats([(0, 4), (2, 6), (10, 11)])
    assert s["max"] == 2 and s["overlap"] == 2 and s["busy"] == 7 and s["weighted"] == 9
    assert parallel_stats([])["max"] == 0
    m = merge_parallel(s, {"max": 3, "busy": 1, "weighted": 3, "overlap": 1})
    assert (m["max"], m["busy"], m["overlap"]) == (3, 8, 3)


def test_restore_keeps_resilience_metrics():
    rec = MetricsRecorder()
    rec.record_call("A", None, "m", 5, 3.0, queue_seconds=1.0)
    rec.record_retry("A", "design")
    rec.record_span(0, 4); rec.record_span(1, 3)
    snap = rec.snapshot()
    fresh = MetricsRecorder()
    fresh.restore(snap)
    fresh.record_span(0, 2)
    s = fresh.finish(run_id="r", idea="i", outcome="passed", exit_code=0, started="s", ended="e", wall_seconds=9)
    d = s.to_dict()
    assert d["time"]["model_wait"] == 3.0 and d["time"]["queue"] == 1.0 and d["per_stage_retries"] == {"design": 1}
    assert d["parallelism"]["max_observed"] == 2 and d["parallelism"]["overlap_seconds"] == 2.0
    assert d["schema"] == 2 and "parallel" in s.render_md()


def test_error_messages_are_one_line_and_secret_free():
    assert errors.message("provider_auth").startswith("provider_auth: ")
    text = errors.clean("Traceback\n  File x\nKeyError: sk-secret-123", ["sk-secret-123"])
    assert "\n" not in text and "sk-secret-123" not in text
    assert errors.from_outcome("provider_error", None, "provider_rate_limited").startswith("provider_rate_limited")
    assert errors.from_outcome("done", None) is None
    assert "--resume abc" in errors.resume_hint("abc")


class Flaky:
    """Wraps the stub factory: every agent run fails its first call with a rate limit carrying Retry-After."""
    def __init__(self, inner):
        self.inner, self.created = inner, inner.created

    def __call__(self, call):
        prov = self.inner(call)
        real, state = prov.complete, {"n": 0}

        def complete(messages, tools):
            state["n"] += 1
            if state["n"] == 1:
                raise ProviderError("rate limited by provider", retryable=True, code="provider_rate_limited",
                                    retry_after=3)
            return real(messages, tools)
        prov.complete = complete
        return prov


def test_full_run_survives_flaky_provider_without_real_sleeping(tmp_path):
    from agent.factory.stub_scripts import StubProviderFactory
    clock = FakeClock()
    runner, _ = make_runner(tmp_path, factory=Flaky(StubProviderFactory()), clock=clock)
    res = runner.run()
    assert res.outcome == "passed", res.report
    s = res.summary
    assert s["retries"]["total"] >= 10 and sum(s["per_stage_retries"].values()) == s["retries"]["total"]
    assert 3 in clock.sleeps and s["schema"] == 2 and s["parallelism"]["max_observed"] >= 1
    assert "model wait" in res.report and "resume with" not in res.report


def test_budget_exceeded_outcome_is_clear_and_resumable(tmp_path):
    runner, _ = make_runner(tmp_path, fs_over={"token_budget": 1000})
    res = runner.run()
    assert res.outcome != "passed"
    assert "token_budget" in res.report and "budget exceeded" in res.report
    assert f"agent factory --resume {runner.store.run_id}" in res.report
