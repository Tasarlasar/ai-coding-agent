import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from agent import cli
from agent.factory import cli as fcli

ROOT = Path(__file__).resolve().parent.parent


def run(argv, tmp_path, **kw):
    out = []
    code = fcli.main(argv, out=out.append, **kw)
    return code, "\n".join(out)


def test_stub_demo_end_to_end_via_main_dispatch(tmp_path, capsys):
    ws = tmp_path / "ws"; ws.mkdir()
    code = cli.main(["factory", "a text statistics tool", "--workspace", str(ws), "--stub", "--yes-checkpoints"])
    out = capsys.readouterr().out
    assert code == 0 and "passed" in out and "validation design" in out
    # the generated project's own tests pass
    p = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ws, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout
    assert (ws / ".agent" / "changelog.log").read_text().count("factory:") == 1


def test_usage_errors_exit_2(tmp_path):
    ws = str(tmp_path)
    assert run([], tmp_path)[0] == 2
    assert run(["   ", "--workspace", ws], tmp_path)[0] == 2
    assert run(["x" * 4001, "--workspace", ws], tmp_path)[0] == 2
    assert run(["idea", "--workspace", ws, "--concurrency", "9"], tmp_path)[0] == 2
    assert run(["idea", "--workspace", ws, "--debug-rounds", "0"], tmp_path)[0] == 2
    assert run(["idea", "--workspace", ws, "--test-command", "pytest; rm -rf /"], tmp_path)[0] == 2


def test_resume_bad_id_and_missing_run_exit_2(tmp_path):
    code, out = run(["--resume", "../../x", "--workspace", str(tmp_path)], tmp_path)
    assert code == 2 and "invalid run id" in out
    code, out = run(["--resume", "20261201-101500-ab12", "--workspace", str(tmp_path)], tmp_path)
    assert code == 2 and "no such run" in out


def test_no_workspace_without_tty_fails(tmp_path, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda p="": (_ for _ in ()).throw(EOFError()))
    assert fcli.main(["idea", "--stub"], out=lambda s: None) == 1


def test_checkpoint_prompt_flow(tmp_path):
    answers = iter(["z", "a", "a", "a", "a", "a"])
    ws = tmp_path / "ws"; ws.mkdir()
    prompts = []
    code = fcli.main(["idea", "--workspace", str(ws), "--stub"], out=lambda s: None,
                     input_fn=lambda p: prompts.append(p) or next(answers, "a"))
    assert code == 0 and any("pprove" in p for p in prompts)


def test_checkpoint_eof_aborts_run(tmp_path):
    ws = tmp_path / "ws"; ws.mkdir()
    def eof(p): raise EOFError
    out = []
    assert fcli.main(["idea", "--workspace", str(ws), "--stub"], out=out.append, input_fn=eof) == 1


def test_missing_model_without_stub_reports_problem(tmp_path):
    ws = tmp_path / "ws"; ws.mkdir()
    code, out = run(["idea", "--workspace", str(ws)], tmp_path)
    assert code == 1 and "no model set" in out


def test_second_ctrl_c_forces_exit(tmp_path, monkeypatch):
    from agent.factory import runner as rmod
    ws = tmp_path / "ws"; ws.mkdir()
    import queue as q
    calls = {"n": 0}
    real_get = q.Queue.get
    def get(self, *a, **k):
        calls["n"] += 1
        if calls["n"] in (2, 3):
            raise KeyboardInterrupt
        return real_get(self, *a, **k)
    monkeypatch.setattr(q.Queue, "get", get)
    codes = []
    code = fcli.main(["idea", "--workspace", str(ws), "--stub"], out=lambda s: None, exit_fn=codes.append,
                     input_fn=lambda p: "a")
    assert codes == [130] and code == 130


FORBIDDEN = re.compile(r"refresh[ _-]?token|sso/cache|kiro-gateway|kiro-auth|unofficial prox|credential file", re.I)


def test_docs_have_no_vendor_token_or_proxy_instructions():
    for path in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        if path.name in ("DEMO_NARRATIVE.md", "REPORT.md", "SLIDES.md", "VIDEO_GUIDE.md", "SUBMISSION.md"):
            continue  # Project 1 submission material, outside this feature
        assert not FORBIDDEN.search(path.read_text(errors="replace")), path.name
