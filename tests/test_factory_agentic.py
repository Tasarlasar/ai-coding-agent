import json
import threading

import pytest

from agent import config
from agent.factory.memory import ActionContext, _cost
from agent.factory.runner import FactoryRunner
from agent.factory.store import RunStore, valid_run_id
from agent.factory.stub_scripts import tc
from agent.providers import ProviderError, Response
from agent.providers.fake import FakeProvider
from agent.tools import build_tools
from agent.workspace import Workspace, WorkspaceError


def call(name, **args):
    return Response(tool_calls=[tc(1, name, **args)], usage_total_tokens=7)


def run(tmp_path, script, steps=10, **kwargs):
    ws = Workspace.validate(str(tmp_path))
    provider = FakeProvider(script)
    settings = config.load_settings(ws.root, {"max_steps": steps}).settings
    runner = FactoryRunner(ws, settings, provider, confirm=lambda _: "no",
                           session_allow={"write", "edit", "shell"}, **kwargs)
    return runner, runner.run("private parent objective")


def test_direct_answer_needs_no_stages(tmp_path):
    runner, result = run(tmp_path, [Response("a direct answer")], mode="interactive")
    assert (result.outcome, result.steps, runner.trace) == ("answered", 1, [])
    assert runner.summary["mode"] == "interactive"
    assert valid_run_id(runner.store.run_id)
    assert not valid_run_id("../x") and not valid_run_id(None)
    assert json.loads((runner.store.path / "summary.json").read_text()) == runner.summary
    with pytest.raises(ValueError):
        runner.run("cannot reuse a budget")
    with pytest.raises(ValueError):
        run(tmp_path, [], mode="wrong")


def test_specialist_context_permissions_and_return(tmp_path):
    runner, result = run(tmp_path, [
        call("delegate", role="reviewer", objective="check foo"),
        call("write_file", path="oops", content="x"), Response("read-only findings"),
        Response("review complete")])
    provider = runner.provider
    assert result.steps == 4 and runner.tokens == 14
    assert "private parent objective" not in str(provider.calls[1])
    assert "check foo" in str(provider.calls[1])
    assert "read-only findings" not in str(provider.calls[-1])
    assert "could not verify" in str(provider.calls[-1])
    assert result.outcome == "unresolved"
    assert {t["function"]["name"] for t in provider.tools_seen[1]} == {"read_file", "list_dir", "search"}
    assert not (tmp_path / "oops").exists()


def test_shared_budget_reserves_parent_response(tmp_path):
    runner, result = run(tmp_path, [
        call("delegate", role="explorer", objective="find foo"), call("list_dir"), Response("not found")], steps=3)
    assert len(runner.provider.calls) == result.steps == 3
    assert "step_limit" in str(runner.provider.calls[-1])


@pytest.mark.parametrize("role,objective", [("shell", "foo"), ("coder", " ")])
def test_invalid_delegation_is_an_observation(tmp_path, role, objective):
    runner, result = run(tmp_path, [call("delegate", role=role, objective=objective), Response("blocked")])
    assert runner.delegations == 0 and result.outcome == "unresolved"


def test_model_revises_after_failure_and_must_recheck(tmp_path):
    runner, result = run(tmp_path, [
        call("run_shell", command="exit 1"),
        call("write_file", path="fix.py", content="fixed = True"),
        call("run_shell", command="exit 0"),
        call("edit_file", path="fix.py", old_text="True", new_text="False"), Response("done"), Response("no verification")])
    assert "exit_code: 1" in str(runner.provider.calls[1])
    assert runner.last_exit is None and result.outcome == "unverified"
    assert runner.summary["changes"] == ["fix.py"]


def test_nonzero_command_stays_visible(tmp_path):
    runner, result = run(tmp_path, [call("run_shell", command="exit 2"), Response("passed"), Response("blocked")])
    assert result.outcome == "unresolved" and runner.last_exit == "exit_code: 2"
    assert "Reassess" in runner.provider.calls[-1][-1]["content"]


def test_isolated_history(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / ".factory").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises((ValueError, WorkspaceError)):
        RunStore(Workspace.validate(str(tmp_path)))


def test_compaction_pins_goal_and_pairs_without_extra_calls(tmp_path):
    provider = FakeProvider([])
    settings = config.load_settings(tmp_path).settings
    cm = ActionContext(provider, settings, build_tools(), ["write foo.py ok"])
    messages = cm.start_task("system", "summary", "preserve this")
    for n in range(16):
        messages.extend([{"role": "assistant", "tool_calls": [{"id": str(n)}]},
                         {"role": "tool", "tool_call_id": str(n), "content": "y" * 1200}])
    out = cm.prepare(messages)
    assert _cost(out) <= cm.limit and "preserve this" in str(out)
    assert out[-1]["tool_call_id"] == "15" and out[-2]["tool_calls"][0]["id"] == "15"
    assert len(out) < len(messages) and not provider.calls
    assert cm.prepare(out) == out
    messages[-1]["content"] = "z" * 20000
    clipped = cm.prepare(messages)
    assert "omitted" in clipped[-1]["content"] and clipped[-1]["tool_call_id"] == "15"
    assert _cost(clipped) <= cm.limit
    with pytest.raises(ProviderError):
        cm.prepare(cm.start_task("system", "", "x" * 50000))


def test_compaction_keeps_latest_check_edit_and_source_in_order(tmp_path):
    cm = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, {}, [])
    messages = cm.start_task("system", "", "fix it")
    cm.limit = 500
    for i, (name, content) in enumerate([
        ("edit_file", "changed x.py"), ("run_shell", "exit_code: 1\nAssertionError: price"),
        ("list_dir", "noise" * 500), ("read_file", "1\treturn cents"), ("search", "last result"),
    ]):
        messages.extend([{"role": "assistant", "tool_calls": [
            {"id": str(i), "function": {"name": name, "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": str(i), "content": content}])
    out = cm.prepare(messages)
    assert [m["tool_call_id"] for m in out if m["role"] == "tool"] == ["0", "1", "3", "4"]
    assert _cost(out) <= cm.limit and "AssertionError" in str(out)
    assert cm.prepare(out) == out


def test_compaction_keeps_both_sources_before_old_navigation(tmp_path):
    cm = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, {}, [])
    messages = cm.start_task("system", "", "trace this")
    for i, name in enumerate(["knowledge", "search", "read_file", "list_dir"]):
        messages.extend([{"role": "assistant", "tool_calls": [
            {"id": str(i), "function": {"name": name, "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": str(i), "content": name * 60}])
    assert cm.prepare(messages) == messages
    cm.limit = sum(_cost(messages[i:i+2]) for i in (0, 2, 6, 8))
    out = cm.prepare(messages)
    assert [m["tool_call_id"] for m in out if m["role"] == "tool"] == ["0", "2", "3"]


def test_duplicate_reads_only_collapse_across_unchanged_history(tmp_path):
    cm = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, {}, [])
    messages = cm.start_task("system", "", "inspect")
    for i, name in enumerate(["read_file", "read_file", "run_shell", "read_file", "read_file"]):
        messages.extend([{"role": "assistant", "tool_calls": [
            {"id": str(i), "function": {"name": name, "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": str(i), "content": "same" if i < 4 else "changed"}])
    out = cm.prepare(messages)
    assert [m["tool_call_id"] for m in out if m["role"] == "tool"] == ["1", "2", "3", "4"]


def test_large_write_keeps_result_even_if_arguments_do_not_fit(tmp_path):
    cm = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, {}, [])
    messages = cm.start_task("system", "", "implement")
    messages.extend([{"role": "assistant", "tool_calls": [
        {"id": "w", "function": {"name": "write_file", "arguments": "a" * 30000}}]},
        {"role": "tool", "tool_call_id": "w", "content": "ERROR: denied"}])
    out = cm.prepare(messages)
    assert "ERROR: denied" in out[-1]["content"] and _cost(out) <= cm.limit
    assert not any(m.get("tool_calls") for m in out)


def test_clipped_graph_rows_cannot_supply_false_line_evidence(tmp_path):
    cm = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, {}, [])
    messages = cm.start_task("system", "", "inspect")
    cm.pending["k"] = ("knowledge", "")
    cm.add_tool_result(messages, "k", "a.py:1 f | related: b.py\n1\tdef f():\n2\tret\n"
                       "... [omitted 800 chars of 900 total] ...\n8\tpartial\n9\tother file")
    cm.prepare(messages)
    assert cm.sources == {"a.py": {1: "def f():"}}


def test_cancellation_before_tool_execution(tmp_path):
    ready, release = threading.Event(), threading.Event()

    class Blocking:
        def complete(self, messages, tools):
            ready.set()
            release.wait(5)
            return call("write_file", path="late", content="x")

    runner = FactoryRunner(Workspace.validate(str(tmp_path)), config.load_settings(tmp_path).settings,
                           Blocking(), confirm=lambda _: "yes", session_allow=set())
    thread = threading.Thread(target=runner.run, args=("goal",))
    thread.start()
    assert ready.wait(5)
    runner.cancel.set()
    release.set()
    thread.join(5)
    assert not thread.is_alive() and runner.summary["outcome"] == "cancelled"
    assert not (tmp_path / "late").exists()


def test_factory_permission_denial_survives_followup_read(tmp_path):
    _runner, result = run(tmp_path, [call("write_file", path=".factory/history", content="override"),
                                    call("list_dir"), Response("finished")])
    assert not (tmp_path / ".factory/history").exists()
    assert result.outcome == "unresolved"


def test_interactive_does_not_force_retry(tmp_path):
    runner, result = run(tmp_path, [call("run_shell", command="exit 1"), Response("blocked")],
                         mode="interactive")
    assert result.steps == 2 and not runner.reconsidered


def test_direct_terminal_uses_local_by_default(tmp_path, monkeypatch):
    from agent import cli
    from agent.factory import runner
    provider = FakeProvider([Response("ok")])
    monkeypatch.setattr(runner, "OllamaProvider", lambda: provider)
    answers = iter(["look", "/exit"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert cli.main(["--workspace", str(tmp_path)]) == 0
    assert len(provider.calls) == 1
    assert "delegate" in {tool["function"]["name"] for tool in provider.tools_seen[0]}

def test_reviewer_only_returns_evidenced_result(tmp_path):
    (tmp_path / "sample.py").write_text("a = 1")
    runner, result = run(tmp_path, [
        call("delegate", role="reviewer", objective="check sample.py"),
        call("read_file", path="sample.py"), Response("sample.py:1 assigns 1"), Response("review complete")])
    assert result.outcome == "answered"
    assert tmp_path.name not in str(runner.provider.calls[1])
    assert "sample.py:1 assigns 1" in str(runner.provider.calls[-1])


def test_failed_reads_are_not_proof_of_missing_files(tmp_path):
    runner, result = run(tmp_path, [
        call("delegate", role="reviewer", objective="check sample.py"),
        call("read_file", path="wrong/sample.py"), Response("file is absent"), Response("blocked")])
    assert result.outcome == "unresolved"
    observation = runner.provider.calls[-1][-1]["content"]
    assert "wrong/sample.py" in observation and "file is absent" not in observation


def test_autonomous_rechecks_after_unverified_edit(tmp_path):
    runner, result = run(tmp_path, [
        call("write_file", path="demo.py", content="x = 1"),
        Response("tests should pass"), call("run_shell", command="exit 0"), Response("command succeeded")])
    assert result.outcome == "changed" and result.steps == 4
    assert "No command ran" in runner.provider.calls[2][-1]["content"]


def test_autonomous_does_not_repeat_denied_check(tmp_path):
    runner = FactoryRunner(Workspace.validate(str(tmp_path)), config.load_settings(tmp_path).settings,
                           FakeProvider([call("write_file", path="x", content="a"),
                                         call("run_shell", command="exit 0"), Response("permission refused")]),
                           confirm=lambda _: "no", session_allow={"write"})
    assert runner.run("example").outcome == "unresolved"
    assert not runner.reconsidered


def test_unseen_reference_retries_once_then_validates(tmp_path):
    (tmp_path / "logic.py").write_text("def calculate():\n    return 42\n")
    runner, result = run(tmp_path, [
        Response("logic.py:99"), call("read_file", path="logic.py"),
        Response("See `logic.py`, lines 1–2 for `calculate()`.")])
    assert result.outcome == "answered" and runner.reconsidered
    assert "No observed source" in runner.provider.calls[1][-1]["content"]


@pytest.mark.parametrize("end,outcome", [(2, "answered"), (3, "unverified")])
def test_colon_line_citations_still_require_observed_rows(tmp_path, end, outcome):
    (tmp_path / "lib.py").write_text("a = 1\nb = 2\n")
    _, result = run(tmp_path, [call("read_file", path="lib.py"),
                               Response(f"See `lib.py`: lines 1–{end}.")], mode="interactive")
    assert result.outcome == outcome


@pytest.mark.parametrize("answer", [
    "logic.py:1-3", "logic.py:0", "logic.py:2-1", "missing.py:1",
    "logic.py:1-999999999", "logic.py:1 has `invented()`", "logic.py:1 in test_never_ran",
    "logic.py:1, 3", "logic.py:1 and 3-4",
])
def test_unverified_source_does_not_pass_or_consume_extra_budget(tmp_path, answer):
    (tmp_path / "logic.py").write_text("one\ntwo\nthree\n")
    runner, result = run(tmp_path, [call("read_file", path="logic.py", end_line=2),
                                    Response(answer)], steps=2)
    assert result.outcome == "unverified" and result.steps == 2
    assert runner.summary["evidence_issue"] in result.final_text


def test_search_proves_only_matched_lines_and_writes_invalidate(tmp_path):
    (tmp_path / "a.py").write_text("match\nno\nmatch\n")
    _, result = run(tmp_path, [call("search", pattern="match"), Response("a.py:1-3")], mode="interactive")
    assert result.outcome == "unverified"
    _, result = run(tmp_path, [call("search", pattern="match"), Response("a.py:3")], mode="interactive")
    assert result.outcome == "answered"
    _, result = run(tmp_path, [call("read_file", path="a.py"), call("write_file", path="a.py", content="x"),
                               Response("a.py:2")], mode="interactive")
    assert result.outcome == "unverified" and "No observed source" in result.final_text


def test_graph_links_are_not_source_evidence(tmp_path, monkeypatch):
    from agent.factory.knowledge import KnowledgeGraph
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    monkeypatch.setattr(graph, "_ranked", lambda *_: [
        (1, "lib.py", 1, "compute", ["tests.py"], ["def compute(): return 1"])])
    runner, result = run(tmp_path, [call("knowledge", query="compute"), Response("tests.py:1"),
                                    Response("lib.py:1")], graph=graph)
    assert runner.reconsidered and result.outcome == "answered"
    runner, result = run(tmp_path, [call("knowledge", query="compute"), Response("tests.py:1"),
                                    Response("tests.py:2")], graph=graph)
    assert result.outcome == "unverified" and runner.calls == 3


def test_requested_citation_is_required_even_if_model_stops_early(tmp_path):
    ws = Workspace.validate(str(tmp_path))
    runner = FactoryRunner(ws, config.load_settings(tmp_path).settings, FakeProvider([
        Response("I'll look."), Response("It works.")]), confirm=lambda _: "no", session_allow=set())
    result = runner.run("Inspect this implementation and cite the file and lines.")
    assert result.outcome == "unverified" and "Missing source citation" in result.final_text


@pytest.mark.parametrize("goal,expected", [
    ("Fix read_value in parser.py", "read_value"),
    ("Implement api.calculate in api.py", "api.calculate"),
    ("Update parser.py", None),
    ("Fix parse(data) in parser.py", "parse"),
    ("Inspect Django's clean_name with 'my report.txt'.", "clean_name"),
    ('Explain "sub.example.org" as input to matches_host.', "matches_host"),
    ("Trace 'Client.open' in the source.", "Client.open"),
    ("Inspect parser.parse with 'id.v2'.", "parser.parse"),
    ("Rename 'a.b' to 'c.d'.", None),
    ("Where does the app compute tax? Cite lines.", "Where does the app compute tax"),
    ("Find the code that totals orders.", "Find the code that totals orders"),
])
def test_lookup_distinguishes_quoted_data_from_symbols(goal, expected):
    from agent.factory.runner import _initial_query

    assert _initial_query(goal) == expected


def test_automatic_context_is_observed_and_does_not_spend_an_inference(tmp_path, monkeypatch):
    from agent.factory.knowledge import KnowledgeGraph
    ws = Workspace.validate(str(tmp_path))
    graph = KnowledgeGraph(ws)
    monkeypatch.setattr(graph, "_ranked", lambda *_: [
        (1, "m.py", 1, "read", [], ["def read(): return 7"])])
    provider = FakeProvider([Response("It returns 7 at m.py:1.")])
    runner = FactoryRunner(ws, config.load_settings(tmp_path).settings, provider,
                           graph=graph, confirm=lambda _: "no", session_allow=set())
    result = runner.run("Inspect the source of Widget.read and cite its implementation.")
    assert result.outcome == "answered" and result.steps == 1
    assert runner.summary["context_lookups"] == 1
    messages = provider.calls[0]
    assert "Widget.read" in runner.trace[0] and "return 7" in messages[-2]["content"]
    assert messages[-2]["role"] == "tool" and messages[-1]["role"] == "user"
    assert "m.py:1-1" in messages[-1]["content"] and "Widget.read" in messages[-1]["content"]
    assert "tests.py" not in messages[-1]["content"]


def test_source_reminder_respects_budget_and_only_follows_initial_evidence(tmp_path):
    context = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, build_tools(), [])
    question = "Explain Widget.read and cite lines."
    messages = context.start_task("system", "", question)
    messages.extend([{"role": "assistant", "tool_calls": [{"id": "workspace_context"}]},
                     {"role": "tool", "tool_call_id": "workspace_context",
                      "content": "m.py:8 read | related: other.py\n8\tdef read(): return 7"}])
    context.pending["workspace_context"] = ("knowledge", "")
    context.limit = _cost(messages)
    assert context.prepare(messages) == messages
    context.limit += 500
    context.pending["workspace_context"] = ("knowledge", "")
    prepared = context.prepare(messages)
    assert len(prepared) == len(messages) + 1 and context.prepare(prepared) == prepared
    assert "m.py:8-8" in prepared[-1]["content"] and "other.py" not in prepared[-1]["content"]
    context.pending["workspace_context"] = ("knowledge", "")
    assert context.prepare([*messages, {"role": "user", "content": "[hook] extra"}])[-1]["content"] == "[hook] extra"


def test_focus_is_limited_to_initial_cited_questions(tmp_path):
    context = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, build_tools(), [])
    top = "m.py:1 start | related: x.py\n1\tstart()\nx.py:7 next | related: called by start\n7\tnext()"
    both = top + "\n\nb.py:12 start | related: \n12\tstart()"
    for goal, key, expected in (("Trace start. Cite lines.", "workspace_context", top),
                                ("Cite lines.", "manual", both),
                                ("Edit code.", "workspace_context", both)):
        messages = context.start_task("system", "", goal)
        context.add_tool_result(messages, key, both)
        assert messages[-1]["content"] == expected


def test_cited_discovery_preserves_all_visible_definitions(tmp_path):
    context = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, build_tools(), [])
    messages = context.start_task("system", "", "Where does the app compute tax? Cite lines.")
    context.pending["workspace_context"] = ("knowledge", "")
    text = "\n\n".join(f"{n}.py:1 tax | related: candidate\n1\tdef tax(): pass" for n in range(3))
    context.add_tool_result(messages, "workspace_context", text)
    context.prepare(messages)
    assert set(context.sources) == {"0.py", "1.py", "2.py"} and not context.focused


def test_context_keeps_hints_for_discovery_and_partial_implementations(tmp_path):
    context = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, build_tools(), [])
    source = "m.py:1 convert | related: hints.py\n1\tdef convert(x): return int(x)"
    example = "\ntest_m.py:5 test_convert | related: test example (not run)\n5\tassert convert('3') == 3"
    for goal, suffix, focused in (("Explain convert.", example, True), ("Find the converter.", "", False),
                                  ("Explain convert.", "\n[partial, read_file lines 2-9]", False),
                                  ("Explain convert.", "", True)):
        question = goal + " Cite lines. Under 60 words."
        messages = context.start_task("system", "", question)
        context.pending["workspace_context"] = ("knowledge", "")
        context.add_tool_result(messages, "workspace_context", source + suffix)
        prepared = context.prepare(messages)
        assert ("hints.py" not in prepared[-2]["content"]) == focused
        assert ("test expectations" in prepared[-1]["content"]) == focused
        assert prepared[-1]["content"].endswith(question)
        assert "hints.py" not in context.sources


@pytest.mark.parametrize("answer,expected", [
    ("It returns 1 (lines 1–2 in `x.py`).", "answered"),
    ("It returns 1 (line 3 of x.py).", "unverified"),
    ("Lines 1-2 in x.py", "unverified"),
    ("It returns 1. x.py:2 and line 1 of missing.py", "unverified"),
])
def test_reversed_citations_need_observed_evidence_and_prose(tmp_path, answer, expected):
    (tmp_path / "x.py").write_text("def one():\n    return 1\n")
    runner = FactoryRunner(Workspace.validate(str(tmp_path)), config.load_settings(tmp_path).settings,
                           FakeProvider([call("read_file", path="x.py"), Response(answer)]),
                           mode="interactive", confirm=lambda _: "no", session_allow=set())
    assert runner.run("What does one return? Cite lines.").outcome == expected


def test_initial_citation_focus_keeps_failure_and_numbered_source(tmp_path):
    context = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, build_tools(), [])
    for text in ("ERROR: index unavailable", "2\t# a.py:8 foo | related: keep this"):
        messages = context.start_task("system", "", "Cite the file. Under 60 words.")
        context.add_tool_result(messages, "workspace_context", text)
        assert messages[-1]["content"] == text


@pytest.mark.parametrize("permission,goal", [
    ("deny", "Inspect Widget.read"), ("ask", "Inspect Widget.read"), ("allow", "Hello"),
])
def test_no_unsolicited_lookup(tmp_path, monkeypatch, permission, goal):
    from dataclasses import replace

    from agent.factory.knowledge import KnowledgeGraph
    ws = Workspace.validate(str(tmp_path))
    settings = config.load_settings(tmp_path).settings
    settings = replace(settings, permissions={**settings.permissions, "read": permission})
    graph = KnowledgeGraph(ws)
    monkeypatch.setattr(graph, "_ranked", lambda *_: pytest.fail("unexpected lookup"))
    runner = FactoryRunner(ws, settings, FakeProvider([Response("No inspection.")]),
                           graph=graph, confirm=lambda _: "no", session_allow=set())
    assert runner.run(goal).outcome == "answered" and not runner.trace


def test_source_answer_requires_more_than_a_reference(tmp_path):
    ws = Workspace.validate(str(tmp_path))
    (tmp_path / "m.py").write_text("x = 1")
    provider = FakeProvider([call("read_file", path="m.py"), Response("Path: m.py:1"), Response("One. m.py:1")])
    runner = FactoryRunner(ws, config.load_settings(tmp_path).settings, provider,
                           confirm=lambda _: "no", session_allow=set())
    result = runner.run("What does x equal? Cite both implementation files.")
    assert result.outcome == "unverified" and "both files" in result.final_text
    provider = FakeProvider([call("read_file", path="m.py"), Response("Path: m.py:1"), Response("One. m.py:1")])
    runner = FactoryRunner(ws, config.load_settings(tmp_path).settings, provider,
                           confirm=lambda _: "no", session_allow=set())
    assert runner.run("What does x equal? Cite lines.").outcome == "answered"
    assert "Only references" in provider.calls[-1][-1]["content"]


def test_retry_lists_visible_ranges_without_bridging_gaps(tmp_path):
    (tmp_path / "m.py").write_text("foo\nfoo\nbar\nfoo")
    runner, result = run(tmp_path, [call("search", pattern="foo"), Response("See m.py:3"),
                                    Response("See m.py:1-2 and 4.")])
    assert result.outcome == "answered"
    assert "m.py:1-2, m.py:4-4" in runner.provider.calls[-1][-1]["content"]
    assert not runner.sources


def test_unavailable_graph_preserves_source_fallback(tmp_path, monkeypatch):
    from agent.factory.knowledge import KnowledgeGraph
    ws = Workspace.validate(str(tmp_path))
    (tmp_path / "m.py").write_text("def load_value(): return 7\n")
    graph = KnowledgeGraph(ws)
    monkeypatch.delenv("AIVAR_NEO4J_PASSWORD", raising=False)
    provider = FakeProvider([call("read_file", path="m.py"), Response("m.py:1 returns 7.")])
    runner = FactoryRunner(ws, config.load_settings(tmp_path).settings, provider,
                           graph=graph, confirm=lambda _: "no", session_allow=set())
    assert runner.run("Explain load_value and cite source").outcome == "answered"
    assert "knowledge · failed" in runner.trace[0]
    assert "index unavailable" in provider.calls[0][-1]["content"]


@pytest.mark.parametrize("steps", [1, 2, 3])
def test_proposed_code_needs_an_observed_edit(tmp_path, steps):
    ws = Workspace.validate(str(tmp_path))
    path = tmp_path / "size.py"
    path.write_text("def size(x): pass")
    proposal = Response("```python\ndef size(x): return len(x)\n```")
    provider = FakeProvider([proposal, call("edit_file", path="size.py", old_text="pass",
                                           new_text="return len(x)") if steps == 3 else proposal,
                             Response("Updated.")])
    runner = FactoryRunner(ws, config.load_settings(ws.root, {"max_steps": steps}).settings, provider,
                           confirm=lambda _: "yes", session_allow=set())
    result = runner.run("Implement size in size.py without extra dependencies.")
    assert result.steps == steps
    if steps > 1:
        assert "no file edit" in provider.calls[1][-1]["content"]
    if steps == 3:
        assert runner.summary["changes"] == ["size.py"] and "return len(x)" in path.read_text()
    else:
        assert result.outcome == "unverified" and "no file edit" in result.final_text
        assert path.read_text() == "def size(x): pass" and not runner.summary["changes"]


@pytest.mark.parametrize("goal, mode", [
    ("How would you implement size in size.py?", "autonomous"),
    ("Implement size in size.py. Read only.", "autonomous"),
    ("Implement size in size.py without modifying files.", "autonomous"),
    ("Implement size in size.py.", "interactive"),
    ("Explain this example.\n```\nFix size.py\n```", "autonomous"),
])
def test_request_for_example_does_not_trigger_edit(tmp_path, goal, mode):
    ws = Workspace.validate(str(tmp_path))
    provider = FakeProvider([Response("```python\nx = 1\n```")])
    runner = FactoryRunner(ws, config.load_settings(ws.root).settings, provider, mode=mode,
                           confirm=lambda _: "no", session_allow=set())
    assert runner.run(goal).outcome == "answered" and runner.calls == 1


def test_proposed_code_does_not_retry_a_denied_write(tmp_path):
    ws = Workspace.validate(str(tmp_path))
    provider = FakeProvider([call("write_file", path="x.py", content="pass"), Response("```python\npass\n```")])
    runner = FactoryRunner(ws, config.load_settings(ws.root).settings, provider,
                           confirm=lambda _: "no", session_allow=set())
    assert runner.run("Update x.py.").outcome == "unresolved"
    assert runner.calls == 2 and not (tmp_path / "x.py").exists()


def test_requested_check_runs_once_per_batch_then_checks_repair(tmp_path):
    import sys

    (tmp_path / "check.py").write_text(
        "from pathlib import Path\nassert Path('val').read_text() == '42', 'incorrect value'\n")
    initial = Response(tool_calls=[tc(1, "write_file", path="val", content="4"),
                                   tc(2, "write_file", path="other", content="x")])
    runner, result = run(tmp_path, [
        initial, call("edit_file", path="val", old_text="4", new_text="42"), Response("checked")
    ], check_command=f'"{sys.executable}" -ISB check.py')
    assert result.outcome == "changed" and runner.calls == 3
    failure, success = runner.provider.calls[1:]
    assert [m["role"] for m in failure[-5:]] == ["assistant", "tool", "tool", "assistant", "tool"]
    assert "AssertionError: incorrect value" in failure[-1]["content"]
    assert success[-1]["content"].startswith("exit_code: 0")
    assert runner.summary["check_results"] == ["exit_code: 1", "exit_code: 0"]
    assert not runner.summary["check_pending"]


def test_unrelated_command_cannot_mask_requested_failure(tmp_path):
    runner, result = run(tmp_path, [
        call("write_file", path="x", content="broken"), call("run_shell", command="exit 0"),
        Response("fixed"), Response("blocked")
    ], check_command="echo mismatch && exit 2")
    assert result.outcome == "unresolved"
    assert runner.summary["check_results"] == ["exit_code: 2"]
    assert "mismatch" in runner.provider.calls[-1][-1]["content"]


def test_check_denial_stops_automatic_execution(tmp_path):
    asks = []
    runner = FactoryRunner(Workspace.validate(str(tmp_path)), config.load_settings(tmp_path).settings,
                           FakeProvider([call("write_file", path="x", content="1"),
                                         call("write_file", path="x", content="2"), Response("blocked")]),
                           confirm=lambda question: asks.append(question) or "no",
                           session_allow={"write"}, check_command="echo no > forbidden")
    assert runner.run("update x").outcome == "unresolved"
    assert len(asks) == 1 and not (tmp_path / "forbidden").exists()
    assert runner.check_results == ["command unavailable"]


def test_explicit_matching_check_is_not_run_twice(tmp_path):
    runner, result = run(tmp_path, [
        Response(tool_calls=[tc(1, "write_file", path="x", content="1"), tc(2, "run_shell", command="exit 0")]),
        Response("done")
    ], check_command="exit 0")
    assert runner.check_results == ["exit_code: 0"] and result.outcome == "changed"


def test_check_limit_leaves_latest_edit_unverified(tmp_path):
    runner, result = run(tmp_path, [
        *(call("write_file", path="x", content=str(i)) for i in range(3)),
        call("run_shell", command="echo unrelated"), Response("done")
    ], check_command="exit 0")
    assert runner.summary["check_pending"] and len(runner.check_results) == 2
    assert result.outcome == "unverified"


def test_no_check_after_failed_write_or_read(tmp_path):
    runner, result = run(tmp_path, [
        call("list_dir"), call("write_file", path="../escapes", content="oops"), Response("blocked")
    ], check_command="echo no > forbidden")
    assert result.outcome == "unresolved" and runner.check_results == []
    assert not (tmp_path / "forbidden").exists()


@pytest.mark.parametrize("command", ["", "  ", "echo x\nexit 0", "x" * 201, 2])
def test_invalid_requested_command_rejected(tmp_path, command):
    with pytest.raises(ValueError, match="check command"):
        run(tmp_path, [], check_command=command)


def test_check_runs_for_coder_edit_and_respects_cancellation(tmp_path):
    runner, result = run(tmp_path, [
        call("delegate", role="coder", objective="make x"), call("write_file", path="x", content="1"),
        Response("changed x"), Response("complete")
    ], check_command="exit 0")
    assert result.outcome == "changed" and runner.check_results == ["exit_code: 0"]
    cancel = threading.Event()

    def stop(kind, data):
        if kind == "result" and data["name"] == "write_file":
            cancel.set()

    runner, result = run(tmp_path, [call("write_file", path="x", content="2")],
                         check_command="exit 0", cancel=cancel, on_event=stop)
    assert result.outcome == "cancelled" and runner.check_results == []


def test_requested_check_blocked_by_existing_hooks(tmp_path):
    from agent.hooks.runner import HookDecision, HookRunner

    class BlockShell(HookRunner):
        def fire(self, event, payload, **kwargs):
            if event == "pre_tool_use" and kwargs.get("tool_name") == "run_shell":
                return HookDecision(allow=False, block_reason="check denied")
            return HookDecision()

    runner, result = run(tmp_path, [call("write_file", path="a", content="a"), Response("blocked")],
                         check_command="echo forbidden > blocked", hook_runner=BlockShell([], tmp_path, "test"))
    assert result.outcome == "unresolved" and runner.check_results == ["command unavailable"]
    assert not (tmp_path / "blocked").exists()
    assert "check denied" in runner.provider.calls[1][-1]["content"]


def test_check_command_cli(tmp_path, monkeypatch, capsys):
    from agent import cli
    from agent.factory import cli as factory_cli

    monkeypatch.setenv("AGENT_CONFIG_DIR", str(tmp_path / "settings"))
    monkeypatch.delenv("AIVAR_NEO4J_PASSWORD", raising=False)
    monkeypatch.setattr(cli, "_confirm", lambda _: "yes")
    provider = FakeProvider([call("write_file", path="a", content="1"), Response("ok")])
    monkeypatch.setattr("agent.factory.runner.OllamaProvider", lambda: provider)
    args = ["--workspace", str(tmp_path), "write a", "--check-command", "exit 0"]
    assert factory_cli.main(args) == 0
    assert "Requested checks: exit_code: 0" in capsys.readouterr().out
    assert factory_cli.main([*args, "--stub"]) == 2
    assert factory_cli.main([*args, "--index"]) == 2


def test_check_scrubs_failure_output_and_reports_exit_status(tmp_path, monkeypatch):
    from agent.tools import ToolResult

    monkeypatch.setenv("DEMO_TOKEN", "example-private-value")
    events = []

    def wrap(tools, *_):
        tools["run_shell"].run = lambda *_: ToolResult(True, "exit_code: 2\nexample-private-value")
        return tools

    runner, result = run(tmp_path, [
        call("write_file", path="x", content="1"), Response("done"), Response("blocked")
    ], check_command="check", tool_wrapper=wrap, emit=lambda k, t: events.append((k, t)))
    assert result.outcome == "unresolved" and ("result", "exit_code: 2") in events
    assert "example-private-value" not in str(runner.provider.calls)
    assert "***" in runner.provider.calls[-1][-1]["content"]


@pytest.mark.parametrize("pattern", ["aaa", "abab", "fff"])
def test_autonomous_repetition_warns_then_stops(tmp_path, pattern):
    (tmp_path / "a").write_text("a")
    (tmp_path / "b").write_text("b")
    script = [call("run_shell", command="exit 1") if name == "f" else call("read_file", path=name)
              for name in pattern]
    runner, result = run(tmp_path, script)
    assert result.outcome == "unresolved" and runner.calls == len(pattern)
    assert "repeated earlier results" in runner.provider.calls[-1][-1]["content"]
    assert "no new evidence" in runner.summary["answer"]


def test_progress_resets_repeat_detection(tmp_path):
    (tmp_path / "a").write_text("a")
    read = call("read_file", path="a")
    runner, result = run(tmp_path, [read, read, call("write_file", path="a", content="b"),
                                    read, call("run_shell", command="exit 0"), Response("fixed")])
    assert result.outcome == "changed" and runner.calls == 6
    assert runner.provider.calls[4][-1]["role"] == "tool"


def test_interactive_repetition_stays_under_user_control(tmp_path):
    runner, result = run(tmp_path, [call("list_dir", path=".")] * 3 + [Response("listed")], mode="interactive")
    assert result.outcome == "answered" and runner.calls == 4
    assert runner.provider.calls[-1][-1]["role"] == "tool"


def test_read_only_schema_keeps_permission_gate_and_isolates_roles(tmp_path):
    from dataclasses import replace

    ws = Workspace.validate(str(tmp_path))
    settings = replace(config.load_settings(ws.root).settings,
                       permissions={k: "allow" if k == "read" else "deny" for k in config.CATEGORIES})
    provider = FakeProvider([call("write_file", path="blocked.py", content="x"), Response("blocked")])
    runner = FactoryRunner(ws, settings, provider, confirm=lambda _: pytest.fail("unexpected prompt"),
                           session_allow=set())
    assert runner.run("Inspect").outcome == "unresolved"
    functions = {t["function"]["name"]: t["function"] for t in provider.tools_seen[0]}
    assert set(functions) == {"delegate", "read_file", "list_dir", "search"}
    assert functions["delegate"]["parameters"]["properties"]["role"]["enum"] == ["explorer", "reviewer"]
    assert "write_file" not in provider.calls[0][0]["content"]
    assert "denied by permission settings" in provider.calls[1][-1]["content"]
    assert not (tmp_path / "blocked.py").exists()
    normal, _ = run(tmp_path, [Response("ok")])
    assert "coder" in str(normal.provider.tools_seen[0])
    assert "write_file" in str(normal.provider.tools_seen[0])


def test_compaction_keeps_specialist_report_before_directory_noise(tmp_path):
    cm = ActionContext(FakeProvider([]), config.load_settings(tmp_path).settings, {}, [])
    messages = cm.start_task("system", "", "review")
    for i, (name, content) in enumerate([("delegate", "reviewer (done): x.py:4 lacks validation"),
                                         ("list_dir", "noise " * 65), ("search", "x.py:4 match")]):
        messages.extend([{"role": "assistant", "tool_calls": [
            {"id": str(i), "function": {"name": name, "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": str(i), "content": content}])
    # Either older exchange fits alongside the latest one, but both cannot fit.
    cm.limit = sum(_cost(messages[i:i+2]) for i in (0, 4, 6))
    result = cm.prepare(messages)
    assert [m["tool_call_id"] for m in result if m["role"] == "tool"] == ["0", "2"]
    assert _cost(result) <= cm.limit


def test_same_missing_anchor_is_not_progress(tmp_path):
    (tmp_path / "a").write_text("old")
    runner, result = run(tmp_path, [call("edit_file", path="a", old_text="missing", new_text=str(i))
                                    for i in range(3)])
    assert result.outcome == "unresolved" and runner.calls == 3
    assert "no new evidence" in result.final_text


def test_overwrite_only_repeats_for_identical_content(tmp_path):
    runner, result = run(tmp_path, [call("write_file", path="a", content=c) for c in "abbb"])
    assert result.outcome == "unresolved" and runner.calls == 4
    assert (tmp_path / "a").read_text() == "b"
