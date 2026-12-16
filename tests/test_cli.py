from agent import config
from agent.cli import select_workspace


def stub(answers):
    it = iter(answers)

    def input_fn(prompt):
        try:
            return next(it)
        except StopIteration:
            raise EOFError
    return input_fn


def test_reprompts_on_bad_input(tmp_path):
    msgs = []
    ws = select_workspace(None, stub(["/does/not/exist", str(tmp_path / "f"), str(tmp_path)]), {}, msgs.append)
    assert ws.root == tmp_path.resolve() and len(msgs) == 2


def test_not_a_directory_rejected(tmp_path):
    f = tmp_path / "f"
    f.write_text("x")
    msgs = []
    ws = select_workspace(None, stub([str(f), str(tmp_path)]), {}, msgs.append)
    assert "not a directory" in msgs[0] and ws is not None


def test_enter_uses_remembered(tmp_path):
    ws = select_workspace(None, stub([""]), {"last_workspace": str(tmp_path)}, lambda m: None)
    assert ws.root == tmp_path.resolve()


def test_remembered_gone_is_dropped(tmp_path):
    prompts = []

    def input_fn(prompt):
        prompts.append(prompt)
        return str(tmp_path)
    select_workspace(None, input_fn, {"last_workspace": str(tmp_path / "gone")}, lambda m: None)
    assert "Enter" not in prompts[0]


def test_bad_flag_falls_through(tmp_path):
    msgs = []
    ws = select_workspace("/nope/nope", stub([str(tmp_path)]), {}, msgs.append)
    assert ws.root == tmp_path.resolve() and "--workspace" in msgs[0]


def test_good_flag_skips_prompt(tmp_path):
    assert select_workspace(str(tmp_path), stub([]), {}, print).root == tmp_path.resolve()


def test_eof_returns_none():
    assert select_workspace(None, stub([]), {}, lambda m: None) is None


def test_state_round_trip(tmp_path):
    config.save_last_workspace(str(tmp_path))
    assert config.load_state()["last_workspace"] == str(tmp_path)
def _run_main(monkeypatch, tmp_path, lines, extra=None):
    import builtins

    from agent import cli
    tasks, it = [], iter(lines)
    def fake_input(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None
    monkeypatch.setattr(builtins, "input", fake_input)
    monkeypatch.setattr(cli, "_run_task", lambda session, line: tasks.append(line))
    code = cli.main(["--workspace", str(tmp_path), "--model", "stub", *(extra or [])])
    return code, tasks


def test_clean_input_strips_control_characters_and_escape_sequences():
    from agent.textutil import clean_input
    assert clean_input("\x12") == ""                 # Ctrl-R
    assert clean_input("\x1b[A\x1b[B") == ""         # arrow keys
    assert clean_input("\x1bOP") == ""               # F1
    assert clean_input("fix \x12the\x1b[1;5C bug\x7f") == "fix the bug"
    assert clean_input("a\tb\nc") == "a\tb\nc"
    assert clean_input("héllo ✓") == "héllo ✓"


def test_control_only_lines_are_not_sent_as_tasks(monkeypatch, tmp_path, capsys):
    code, tasks = _run_main(monkeypatch, tmp_path, ["\x12", "  \x1b[A  ", "", "real task \x12", "/exit"])
    out = capsys.readouterr().out
    assert code == 0
    assert tasks == ["real task"]
    assert out.count("only control characters") == 2   # the empty line gets no hint


def test_commands_still_work_with_stray_control_characters(monkeypatch, tmp_path, capsys):
    code, tasks = _run_main(monkeypatch, tmp_path, ["\x1b[A/help", "/exit\x12"])
    assert code == 0 and tasks == []
    assert capsys.readouterr().out.count("Commands: /config") >= 2  # banner + /help


def test_skills_command_and_hash_pin(monkeypatch, tmp_path, capsys):
    code, tasks = _run_main(monkeypatch, tmp_path,
                            ["/skills", "#write-tests", "/skills", "real task", "/exit"])
    out = capsys.readouterr().out
    assert code == 0 and tasks == ["real task"]
    assert "write-tests:" in out          # the index lists builtins
    assert "pinned skill: write-tests" in out
    assert "pinned this session: write-tests" in out


def test_hash_unknown_name_stays_a_task(monkeypatch, tmp_path, capsys):
    code, tasks = _run_main(monkeypatch, tmp_path, ["#not-a-skill anywhere", "/exit"])
    out = capsys.readouterr().out
    assert code == 0 and tasks == ["#not-a-skill anywhere"]
    assert "pinned skill" not in out


def test_skill_flag_pins_and_unknown_fails(monkeypatch, tmp_path, capsys):
    code, _tasks = _run_main(monkeypatch, tmp_path, ["/skills", "/exit"],
                            extra=["--skill", "write-tests"])
    out = capsys.readouterr().out
    assert code == 0
    assert "pinned this session: write-tests" in out
    # unknown skill: hard startup error
    import builtins

    from agent import cli
    monkeypatch.setattr(builtins, "input", lambda prompt="": "/exit")
    code = cli.main(["--workspace", str(tmp_path), "--model", "stub", "--skill", "nope"])
    out = capsys.readouterr().out
    assert code == 2 and "unknown skill 'nope'" in out
