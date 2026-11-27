"""Project 1 guarantees still hold when the same tools run through the factory path."""
import os

from agent.factory import stub_scripts as ss
from agent.factory.stub_scripts import script, tc
from agent.providers import ProviderError, Response
from factory_fixtures import make_runner


def all_text(runner):
    out = [str(e.to_json()) for e in runner.bus.since(0)]
    for p in runner.store.dir.rglob("*"):
        if p.is_file():
            out.append(p.read_text(errors="replace"))
    return "\n".join(out) + (runner.result.report if runner.result else "")


def test_symlink_escape_and_agent_dir_refused(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    runner, factory = make_runner(tmp_path)
    ws = tmp_path / "ws"
    os.symlink(outside, ws / "textstats_link.txt")
    factory.overrides[("Developer", "TASK-2", 1)] = [
        Response(tool_calls=[tc(1, "write_file", path="textstats_link.txt", content="pwn", reason="x"),
                             tc(2, "write_file", path=".agent/x", content="pwn", reason="x")]),
        Response(text="done")]
    runner.run()
    assert outside.read_text() == "keep" and not (ws / ".agent" / "x").exists()


def test_secret_env_not_in_shell_and_events(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_API_KEY", "sk-very-secret-value-1234")
    runner, factory = make_runner(tmp_path)
    factory.overrides[("Developer", "TASK-1", 1)] = script(
        ("textstats/counter.py", ss.COUNTER_PY, "c"), ("textstats/__init__.py", "", "i"))[:-1] + [
        Response(tool_calls=[tc(9, "run_shell", command="env | grep -i secret || echo SHELLTEXT_XYZ", reason="check")]),
        Response(text="done")]
    runner.run()
    assert "sk-very-secret-value-1234" not in all_text(runner)


def test_provider_error_is_scrubbed_everywhere(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_API_KEY", "sk-very-secret-value-1234")
    runner, factory = make_runner(tmp_path)
    factory.overrides[("Analyst", "requirements", 1)] = [ProviderError("auth failed key sk-very-secret-value-1234")]
    res = runner.run()
    assert res.outcome == "stage_failed"
    assert "sk-very-secret-value-1234" not in all_text(runner)


def test_no_shell_command_text_in_change_logs(tmp_path):
    runner, factory = make_runner(tmp_path)
    factory.overrides[("Developer", "TASK-1", 1)] = script(
        ("textstats/counter.py", ss.COUNTER_PY, "c"), ("textstats/__init__.py", "", "i"))[:-1] + [
        Response(tool_calls=[tc(9, "run_shell", command="echo SHELLTEXT_XYZ", reason="check")]), Response(text="done")]
    runner.run()
    for p in list((tmp_path / "ws").rglob("*.log")):
        assert "SHELLTEXT_XYZ" not in p.read_text()


def test_deny_still_wins_over_role_scope(tmp_path):
    runner, factory = make_runner(tmp_path, perms={"read": "allow", "write": "deny", "edit": "deny", "shell": "deny"})
    res = runner.run()
    assert res.outcome == "stage_failed"
    assert not (tmp_path / "ws/textstats").exists()


def test_ask_mode_prompts_are_prefixed_with_role_and_serialized(tmp_path):
    prompts = []
    runner, _ = make_runner(tmp_path, perms={"read": "allow", "write": "ask", "edit": "ask", "shell": "allow"},
                            confirm=lambda p: prompts.append(p) or "always")
    runner.run()
    assert prompts and all(p.startswith("[") for p in prompts)
