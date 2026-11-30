"""Scripted providers for the offline demo and the tests. The scripts write a real small project."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Callable, Mapping

from agent.providers import Provider, Response, ToolCall
from agent.providers.fake import FakeProvider

IDEA = "a small text statistics command line tool"


def _fm(id_: str, stage: str, author: str) -> str:
    return f"---\nid: {id_}\nstage: {stage}\nauthor: {author}\nstatus: final\n---\n"


SPEC = _fm("spec", "requirements", "Analyst") + """## Summary
A command line tool that counts words in a text file and prints a table.
## Requirements
### REQ-1: Count words
priority: must
acceptance: count_words returns a dict of lower-cased words to counts
### REQ-2: Render a report
priority: must
acceptance: render_report returns a table with one line per word, most frequent first
### REQ-3: Command line
priority: should
acceptance: python -m textstats FILE prints the report and returns exit code 0
## Assumptions
Words are separated by whitespace and punctuation is ignored.
## Out of scope
Languages other than English.
"""

_COUNT_SIG = """```python
def count_words(text: str) -> dict[str, int]: ...
```"""
_REPORT_SIG = """```python
def render_report(counts: dict[str, int]) -> str: ...
```"""
_CLI_SIG = """```python
def main(argv: list[str] | None = None) -> int: ...
```"""


def design_md(bad: bool) -> str:
    cites = "[REQ-1, REQ-9]" if bad else "[REQ-1]"
    return _fm("design", "design", "Architect") + f"""## Overview
Three small modules in the textstats package.
## Decisions
### DES-1: Word counter
covers: {cites}
interfaces: see below
Counts words case-insensitively.
{_COUNT_SIG}
### DES-2: Report renderer
covers: [REQ-2]
interfaces: see below
Formats counts as a table.
{_REPORT_SIG}
### DES-3: Command line entry
covers: [REQ-3]
interfaces: see below
Reads a file, counts, renders and prints.
{_CLI_SIG}
## Run commands
```
stack: python-cli
test_command: python -m pytest -q
run_command: python -m textstats --help
lint_command: ruff check .
```
"""


TASKS = _fm("tasks", "design", "Architect") + """## Tasks
### TASK-1: Counter module
implements: [DES-1]
reqs: [REQ-1]
owns: [textstats/counter.py, textstats/__init__.py]
depends: []
role: Developer
### TASK-2: Report module
implements: [DES-2]
reqs: [REQ-2]
owns: [textstats/report.py]
depends: []
role: Developer
### TASK-3: Command line module
implements: [DES-3]
reqs: [REQ-3]
owns: [textstats/cli.py, textstats/__main__.py]
depends: [TASK-1, TASK-2]
role: Developer
"""

COUNTER_PY = '''"""Count words in a text."""
import re


def count_words(text: str) -> dict[str, int]:
    """Return lower-cased word counts."""
    counts: dict[str, int] = {}
    for word in re.findall(r"[A-Za-z0-9']+", text.lower()):
        counts[word] = counts.get(word, 0) + 1
    return counts
'''
REPORT_PY = '''"""Render a word count table."""


def render_report(counts: dict[str, int]) -> str:
    """Return one `word count` line per word, most frequent first."""
    rows = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return "\\n".join(f"{word:<15}{n}" for word, n in rows)
'''
CLI_PY = '''"""Command line entry point."""
import sys

from textstats.counter import count_words
from textstats.report import render_report


def main(argv: list[str] | None = None) -> int:
    """Print the word report for the file named in argv."""
    args = sys.argv[1:] if argv is None else argv
    if args in (["--help"], ["-h"]):
        print("usage: python -m textstats FILE")
        return 0
    if len(args) != 1:
        print("usage: python -m textstats FILE")
        return 2
    with open(args[0], encoding="utf-8") as f:
        print(render_report(count_words(f.read())))
    return 0
'''
MAIN_PY = '''import sys

from textstats.cli import main

sys.exit(main())
'''
TEST_COUNTER = '''from textstats.counter import count_words


def test_counts_case_insensitively():
    assert count_words("The the THE cat") == {"the": 3, "cat": 1}


def test_empty_text():
    assert count_words("") == {}
'''
TEST_REPORT = '''from textstats.report import render_report


def test_most_frequent_first():
    lines = render_report({"a": 1, "b": 3}).splitlines()
    assert lines[0].startswith("b") and lines[1].startswith("a")
'''
TEST_CLI = '''from textstats.cli import main


def test_cli_prints_report(tmp_path, capsys):
    f = tmp_path / "in.txt"
    f.write_text("go go stop")
    assert main([str(f)]) == 0
    assert "go" in capsys.readouterr().out
'''
TESTS_MD = _fm("tests", "testing", "Tester").rstrip("\n---\n") + """
test_command: python -m pytest -q
---
## Strategy
Unit tests per module, written from the interface signatures.
## Tests
### TEST-1: Word counting
verifies: [REQ-1]
file: tests/test_counter.py
### TEST-2: Report ordering
verifies: [REQ-2]
file: tests/test_report.py
### TEST-3: Command line
verifies: [REQ-3]
file: tests/test_cli.py
"""
DOCS_MD = _fm("docs", "documentation", "Writer") + """## Documents
### DOC-1: Usage guide
describes: [DES-1, DES-2, DES-3]
file: docs/usage.md
"""
USAGE_MD = "# textstats usage\n\nRun `python -m textstats FILE` to print word counts, most frequent first.\n"
README_MD = "# textstats\n\nCounts words in a text file. See docs/usage.md.\n"
REVIEW_TMPL = _fm("review-{stage}", "{stage}", "Reviewer") + "## Verdict\nverdict: {verdict}\n## Notes\n{notes}\n"


CODE_REVIEW_MD = _fm("code-review", "quality", "Reviewer") + """## Summary
Three small modules with clear names and no duplication.
## Findings
### CR-1: No error message for a missing input file
severity: medium
file: textstats/cli.py
status: accepted
main opens the file without handling OSError. Acceptable for this small tool, noted for a later change.
"""
SECURITY_MD = _fm("security", "security", "SecurityAuditor") + """## Scan
Read every module under textstats/, searched for secrets, shell calls, eval and unsafe deserialization.
## Findings
### SEC-1: User supplied path is opened
severity: low
category: other
file: textstats/cli.py
status: false_positive
rationale: The tool is a local command line program that reads the file the user names; no privilege boundary is crossed.
"""
CHANGELOG_MD = ("# Changelog\n\n## [0.1.0]\n\n### Added\n- Count words in a text file (REQ-1)\n"
                "- Render a frequency report (REQ-2)\n- Command line entry point (REQ-3)\n")
RELEASE_NOTES_MD = ("# Release 0.1.0\n\nTag: `v0.1.0` (create it yourself after review).\n\n"
                    "- Count words, render a report, command line entry (REQ-1, REQ-2, REQ-3)\n")
RELEASE_MD = _fm("release", "release", "DevOps") + """## Release
### REV-1: Release 0.1.0
version: 0.1.0
tag: v0.1.0
files: [CHANGELOG.md, VERSION]
Tag note: run `git tag -a v0.1.0` after review; the factory never creates tags.
"""
ACCEPTANCE_MD = _fm("acceptance", "acceptance", "Integrator") + """## Verdict
verdict: accepted
## Gaps
none
"""
# ---- iterate mode: the change request "add a --top N option" on top of the base project ----
ITERATE_CR_TEXT = "Add a --top N option so the report shows only the N most frequent words"
def _cr_n(cr: str) -> int:
    return int(cr.split("-")[1])
def _rev(cr: str) -> str:
    """Text that differs for every change request after the first, so each one really changes REQ-3."""
    return "" if cr == "CR-1" else f" (revised by {cr})"
def iterate_spec(cr: str) -> str:
    """spec.md after the change request: REQ-3 changed, REQ-4 new, REQ-1 and REQ-2 untouched."""
    old = ("### REQ-3: Command line\npriority: should\n"
           "acceptance: python -m textstats FILE prints the report and returns exit code 0\n")
    assert old in SPEC
    new = ("### REQ-3: Command line\npriority: should\n"
           f"acceptance: python -m textstats FILE [--top N] prints the report and returns exit code 0{_rev(cr)}\ncr: [{cr}]\n"
           "### REQ-4: Limit the report\npriority: should\n"
           "acceptance: with --top N only the N most frequent words are printed\ncr: [CR-1]\n")
    return SPEC.replace(old, new)
def iterate_design(cr: str) -> str:
    """design.md after the change request: only DES-3 changes."""
    base = design_md(False)
    old = "### DES-3: Command line entry\ncovers: [REQ-3]\ninterfaces: see below\nReads a file, counts, renders and prints.\n"
    assert old in base
    new = ("### DES-3: Command line entry\ncovers: [REQ-3, REQ-4]\ninterfaces: see below\n"
           f"cr: [{cr}]\nReads a file, counts, renders and prints; --top N limits the rows.\n")
    return base.replace(old, new)
def iterate_tasks(cr: str) -> str:
    """tasks.md after the change request: only TASK-3 changes."""
    old = ("### TASK-3: Command line module\nimplements: [DES-3]\nreqs: [REQ-3]\n")
    assert old in TASKS
    return TASKS.replace(old, f"### TASK-3: Command line module with --top\nimplements: [DES-3]\nreqs: [REQ-3, REQ-4]\ncr: [{cr}]\n")
CLI_TOP_PY = '''"""Command line entry point."""
import sys
from textstats.counter import count_words
from textstats.report import render_report
def main(argv: list[str] | None = None) -> int:
    """Print the word report for the file named in argv, limited by --top N."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print("usage: python -m textstats FILE [--top N]")
        return 0
    top = None
    if "--top" in args:
        i = args.index("--top")
        try:
            top = int(args[i + 1])
        except (IndexError, ValueError):
            print("--top needs a number")
            return 2
        del args[i:i + 2]
    if len(args) != 1:
        print("usage: python -m textstats FILE [--top N]")
        return 2
    with open(args[0], encoding="utf-8") as f:
        lines = render_report(count_words(f.read())).splitlines()
    print("\\n".join(lines[:top] if top else lines))
    return 0
'''
TEST_CLI_TOP = '''from textstats.cli import main
def test_top_limits_rows(tmp_path, capsys):
    f = tmp_path / "in.txt"
    f.write_text("go go stop wait")
    assert main([str(f), "--top", "1"]) == 0
    assert capsys.readouterr().out.strip().splitlines() == ["go             2"]
'''
def iterate_tests(cr: str) -> str:
    """tests.md after the change request: TEST-1 and TEST-2 untouched, TEST-3 changed, TEST-4 new."""
    base = TESTS_MD
    old = "### TEST-3: Command line\nverifies: [REQ-3]\nfile: tests/test_cli.py\n"
    assert old in base
    return base.replace(old, f"### TEST-3: Command line\nverifies: [REQ-3]\nfile: tests/test_cli.py\ncr: [{cr}]\n"
                        "### TEST-4: Top option\nverifies: [REQ-4]\nfile: tests/test_cli_top.py\ncr: [CR-1]\n")
def iterate_docs(cr: str) -> str:
    """docs.md after the change request: DOC-1 describes DES-3 and is regenerated."""
    return DOCS_MD.replace("file: docs/usage.md\n", f"file: docs/usage.md\ncr: [{cr}]\n")
USAGE_TOP_MD = ("# textstats usage\n\nRun `python -m textstats FILE [--top N]` to print word counts, most frequent first. "
                "`--top N` keeps only the N most frequent words.\n")
def release_keep_md(cr: str) -> str:
    """release.md of the earlier iterations (the runtime adds the entry of the current one)."""
    out = RELEASE_MD
    for k in range(2, _cr_n(cr) + 1):
        out += (f"### REV-{k}: Release 0.{k}.0\nversion: 0.{k}.0\ntag: v0.{k}.0\n"
                "files: [CHANGELOG.md, VERSION]\n")
    return out
def handoff(stage: str, author: str, text: str) -> str:
    """Handoff artifact text written by a stage author."""
    return _fm(f"handoff-{stage}", stage, author) + f"## Summary\n{text}\n"


def tc(i: int, name: str, **args) -> ToolCall:
    """Build a tool call."""
    return ToolCall(f"call{i}", name, args, json.dumps(args))


def script(*writes: tuple[str, str, str], final: str = "done") -> list[Response]:
    """One step with all writes as tool calls (path, content, reason), then a closing text."""
    calls = [tc(i, "write_file", path=p, content=c, reason=r) for i, (p, c, r) in enumerate(writes, 1)]
    out = [Response(tool_calls=[c], usage_total_tokens=60) for c in calls]
    return out + [Response(text=final, usage_total_tokens=30)]


@dataclass(frozen=True)
class AgentCall:
    """Everything a provider factory may need to build a provider for one agent run."""
    role: str
    node_id: str
    author_run: int
    run_id: str
    spec: object = None
    api_key: str | None = None


class _Hooked:
    """Wraps a provider: optional latency and a before_call hook (barriers in tests)."""

    def __init__(self, inner: Provider, call: AgentCall, before_call, latency_s: float) -> None:
        self.inner, self.call, self.before_call, self.latency_s = inner, call, before_call, latency_s

    def complete(self, messages: list[dict], tools: list[dict]) -> Response:
        if self.before_call is not None:
            self.before_call(self.call.role, self.call.node_id)
        if self.latency_s:
            time.sleep(self.latency_s)
        return self.inner.complete(messages, tools)


class StubProviderFactory:
    """Creates a FakeProvider per agent run. `overrides[(role, node_id, author_run)]` replaces a script."""

    def __init__(self, overrides: Mapping[tuple, list[Response]] | None = None,
                 before_call: Callable[[str, str], None] | None = None, latency_s: float = 0.0,
                 bad_design_first: bool = True, iterate_cr: str | None = None) -> None:
        self.overrides = dict(overrides or {})
        self.before_call = before_call
        self.latency_s = latency_s
        self.bad_design_first = bad_design_first
        self.iterate_cr = iterate_cr  # "CR-n": scripts of a change request run instead of the first build
        self.created: list[AgentCall] = []
        self.providers: list[FakeProvider] = []

    def __call__(self, call: AgentCall) -> Provider:
        return self.create(call)

    def create(self, call: AgentCall) -> Provider:
        """Return the provider for this agent run."""
        key = (call.role, call.node_id, call.author_run)
        responses = self.overrides.get(key)
        if responses is None:
            responses = self.default_script(call)
        fake = FakeProvider(list(responses))
        self.created.append(call)
        self.providers.append(fake)
        return _Hooked(fake, call, self.before_call, self.latency_s) if (
            self.before_call or self.latency_s) else fake

    def _iterate_script(self, call: AgentCall, run: str, cr: str) -> list[Response] | None:
        """Scripts of the change request; None means the role behaves as in the first build."""
        role, node = call.role, call.node_id
        if role == "Analyst":
            return script((run + "spec.md", iterate_spec(cr), f"update the specification for {cr}"),
                          (run + "handoffs/requirements.md", handoff("requirements", "Analyst", f"{cr}: REQ-3 changed, REQ-4 added."), "handoff"))
        if role == "Architect":
            return script((run + "design.md", iterate_design(cr), f"update the design for {cr}"),
                          (run + "tasks.md", iterate_tasks(cr), f"update TASK-3 for {cr}"),
                          (run + "handoffs/design.md", handoff("design", "Architect", f"{cr}: DES-3 and TASK-3 changed."), "handoff"))
        if role == "Developer":
            if node == "TASK-3":
                return script(("textstats/cli.py", CLI_TOP_PY, f"add --top for {cr}"))
            return script((f"textstats/never_{node}.py", "x = 1\n", "unaffected task ran"))
        if role == "Tester":
            return script(("tests/test_cli_top.py", TEST_CLI_TOP, "tests for REQ-4"),
                          (run + "tests.md", iterate_tests(cr), "update the test index"),
                          (run + "handoffs/testing.md", handoff("testing", "Tester", "TEST-3 changed, TEST-4 added."), "handoff"))
        if role == "Writer":
            if node == "documentation:draft":
                return script(("docs/usage.md", USAGE_TOP_MD, "draft usage"))
            return script(("docs/usage.md", USAGE_TOP_MD, "final usage"), (run + "docs.md", iterate_docs(cr), "doc index"),
                          (run + "handoffs/documentation.md", handoff("documentation", "Writer", "usage guide covers --top."), "handoff"))
        if role == "DevOps":
            return script(("RELEASE_NOTES.md", f"# Release notes\n\n{cr}: --top option (REQ-3, REQ-4)\n", "release notes"),
                          (run + "release.md", release_keep_md(cr), "release record"))
        return None
    def default_script(self, call: AgentCall) -> list[Response]:
        """The scripted behaviour of each role for the text statistics project."""
        run = f".factory/runs/{call.run_id}/"
        role, node = call.role, call.node_id
        cr = self.iterate_cr
        if cr:
            scripted = self._iterate_script(call, run, cr)
            if scripted is not None:
                return scripted
        if role == "Analyst":
            return script((run + "spec.md", SPEC, "write the specification"),
                          (run + "handoffs/requirements.md", handoff("requirements", "Analyst", "3 requirements: count, report, CLI."), "handoff"))
        if role == "Architect":
            bad = self.bad_design_first and call.author_run == 1 and not self.iterate_cr
            return script((run + "design.md", design_md(bad), "write the design"),
                          (run + "tasks.md", TASKS, "split into tasks"),
                          (run + "handoffs/design.md", handoff("design", "Architect", "3 modules, 3 tasks."), "handoff"))
        if role == "Developer":
            files = {"TASK-1": [("textstats/counter.py", COUNTER_PY), ("textstats/__init__.py", '"""textstats."""\n')],
                     "TASK-2": [("textstats/report.py", REPORT_PY)],
                     "TASK-3": [("textstats/cli.py", CLI_PY), ("textstats/__main__.py", MAIN_PY)]}.get(node, [])
            return script(*[(p, c, f"implement {node}") for p, c in files])
        if role == "Tester":
            return script(("tests/test_counter.py", TEST_COUNTER, "tests for REQ-1"),
                          ("tests/test_report.py", TEST_REPORT, "tests for REQ-2"),
                          ("tests/test_cli.py", TEST_CLI, "tests for REQ-3"),
                          (run + "tests.md", TESTS_MD, "test index"),
                          (run + "handoffs/testing.md", handoff("testing", "Tester", "3 test files."), "handoff"))
        if role == "Debugger":
            return [Response(text="no fix applied", usage_total_tokens=20)]
        if role == "Writer":
            if node == "documentation:draft":
                return script(("docs/usage.md", USAGE_MD, "draft usage"))
            return script(("docs/usage.md", USAGE_MD, "final usage"), ("README.md", README_MD, "readme"),
                          (run + "docs.md", DOCS_MD, "doc index"),
                          (run + "handoffs/documentation.md", handoff("documentation", "Writer", "usage guide and README."), "handoff"))
        if role == "SecurityAuditor":
            return script((run + "security.md", SECURITY_MD, "security audit"))
        if role == "DevOps":
            return script(("CHANGELOG.md", CHANGELOG_MD, "changelog from the requirements"),
                          ("RELEASE_NOTES.md", RELEASE_NOTES_MD, "release notes"),
                          ("VERSION", "0.1.0\n", "release version"),
                          (run + "release.md", RELEASE_MD, "release record"))
        if role == "Integrator":
            return script((run + "acceptance.md", ACCEPTANCE_MD, "acceptance verdict"))
        if role == "Reviewer" and node == "quality:review":
            return script((run + "code-review.md", CODE_REVIEW_MD, "code quality review"))
        if role == "Reviewer":
            stage = node.split(":")[0]
            text = REVIEW_TMPL.format(stage=stage, verdict="approve", notes="Looks consistent with the requirements.")
            return script((run + f"reviews/{stage}.md", text, "review"))
        return [Response(text="nothing to do")]


def tasks_md_inversion() -> str:
    """tasks.md whose ownership and dependency edges deadlock (validator rule 12)."""
    return _fm("tasks", "design", "Architect") + """## Tasks
### TASK-1: First
implements: [DES-1]
reqs: [REQ-1]
owns: [a.py]
depends: [TASK-2]
role: Developer
### TASK-2: Second
implements: [DES-1]
reqs: [REQ-1]
owns: [a.py]
depends: []
role: Developer
"""


def chat_script(workspace_name: str) -> list[Response]:
    """Scripted single-agent chat: list, write (permission prompt), edit (a diff hunk), report."""
    return [
        Response(tool_calls=[tc(1, "list_dir", path=".")], usage_total_tokens=40),
        Response(tool_calls=[tc(2, "write_file", path="notes.txt", content="line one\nline two\n",
                                reason="create a notes file")], usage_total_tokens=40),
        Response(tool_calls=[tc(3, "edit_file", path="notes.txt", old_text="line two", new_text="line 2",
                                reason="shorten the second line")], usage_total_tokens=40),
        Response(text=f"Created and edited notes.txt in {workspace_name}.", usage_total_tokens=20),
    ]
