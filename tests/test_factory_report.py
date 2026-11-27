from agent.factory.metrics import RunSummary
from agent.factory.report import read_changes, render_report


def test_read_changes_parses_role_lines_and_skips_old_format(tmp_path):
    (tmp_path / "TASK-1.log").write_text(
        "# task TASK-1 | req\n2026-01-01T00:00:00 | write | a.py | why | role=Developer | task=TASK-1\n"
        "2026-01-01T00:00:01 | write | old.py | legacy\n#> Task done: 1 change(s)\n")
    assert read_changes(tmp_path) == [{"ts": "2026-01-01T00:00:00", "role": "Developer", "task_id": "TASK-1", "action": "write",
                                       "path": "a.py", "reason": "why"}]


def test_report_has_required_sections():
    s = RunSummary("r1", "idea", "debug_limit", 1, "a", "b", 3.2, tests={"pass_rate": 0.5},
                   calls_total=4, calls_per_role={"Developer": 4}, tokens_per_role={"Developer": None},
                   debug_rounds=5, changes=[{"role": "Developer", "task_id": "TASK-1", "action": "write", "path": "a.py", "reason": "why"}],
                   unresolved_unknowns=["UNKNOWN-1"], failed_tasks=["TASK-2"]).to_dict()
    text = render_report(s, ["scope warning"], "FAILED x", "/run")
    for needle in ("debug_limit", "5/5", "50%", "tokens n/a", "[Developer TASK-1] write a.py: why",
                   "UNKNOWN-1", "TASK-2", "scope warning", "FAILED x", "/run"):
        assert needle in text, needle
