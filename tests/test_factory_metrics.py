from agent.factory.metrics import RunSummary, parse_pytest_summary
from agent.factory.recorder import MetricsRecorder
from agent.factory.testrun import TestRun


def test_parse_pytest_summary():
    assert parse_pytest_summary("x\n3 failed, 12 passed in 0.4s") == (12, 3, 0)
    assert parse_pytest_summary("===== 5 passed in 0.1s =====") == (5, 0, 0)
    assert parse_pytest_summary("1 passed, 2 errors in 1s") == (1, 0, 2)
    assert parse_pytest_summary("nothing here") is None


def info():
    return dict(run_id="r", idea="i", outcome="passed", exit_code=0, started="s", ended="e", wall_seconds=1.5)


def test_sums_and_null_tokens():
    rec = MetricsRecorder()
    rec.record_call("Analyst", "a", "m", 10, 0.1)
    rec.record_call("Analyst", "a", "m", 5, 0.1)
    rec.record_call("Tester", "t", "m", None, 0.1)
    rec.record_retry("Tester")
    rec.record_test(TestRun(True, 0, "3 passed in 0.1s", 3, 0, 3, "pytest"))
    s = rec.finish(**info())
    d = s.to_dict()
    assert d["tokens"]["per_role"] == {"Analyst": 15, "Tester": None} and d["tokens"]["total"] == 15
    assert d["tokens"]["complete"] is False and d["calls"]["total"] == 3
    assert sum(d["calls"]["per_role"].values()) == d["calls"]["total"]
    assert d["tests"]["pass_rate"] == 1.0 and d["retries"]["total"] == 1
    assert d["schema_version"] == 2 and "n/a" in s.render_md()


def test_all_null_tokens_and_unparseable_pass_rate():
    rec = MetricsRecorder()
    rec.record_call("A", None, "m", None, 0.0)
    rec.record_test(TestRun(False, 1, "garbled", None, None, None, "x"))
    d = rec.finish(**info()).to_dict()
    assert d["tokens"]["total"] is None and d["tests"]["pass_rate"] is None
    assert "unknown" in rec.finish(**info()).render_md()
