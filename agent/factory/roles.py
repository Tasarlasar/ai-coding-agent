"""Role definitions: prompt, tools, path scopes and step limits."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

READ_TOOLS = ("read_file", "list_dir", "search")
ALL_TOOLS = ("read_file", "write_file", "edit_file", "list_dir", "search", "run_shell")
FORBIDDEN_DEV = ("tests/", "docs/", ".factory/", ".agent/")


@dataclass(frozen=True)
class ScopeContext:
    """Facts a scope function needs: the run id, the files a task owns and the stage."""
    run_id: str
    owns: tuple = ()
    stage: str = ""


@dataclass(frozen=True)
class RoleSpec:
    """One role: its prompt, allowed tools, write scope and default step limit."""
    name: str
    prompt: str
    tools: tuple
    scopes: Callable[[ScopeContext], tuple]
    default_max_steps: int


_COMMON = """You are one role in an automated software factory. You communicate only through the Markdown
files named in your task. The ground truth you are given is binding: cite IDs (REQ-n, DES-n, TASK-n, TEST-n)
and never invent facts. If something is unclear, call the unknown tool with a question and your default
assumption instead of guessing. Do not write UNKNOWN: inside the artifacts. Use relative paths.
File format: a front matter block (--- id, stage, author, status: draft|final --- ) then level-2 sections,
then entries written as '### ID: title' followed by 'key: value' field lines and free text.
Always give a short `reason` on every write_file or edit_file call. Finish with a one-sentence report."""

_RUN = ".factory/runs/{id}/"


def _run(ctx: ScopeContext, *names: str) -> tuple:
    return tuple(_RUN.format(id=ctx.run_id) + n for n in names)


def _developer(ctx: ScopeContext) -> tuple:
    return tuple(p for p in ctx.owns if not p.startswith(FORBIDDEN_DEV) and p.split("/")[0] not in ("tests", "docs"))


ROLES: dict[str, RoleSpec] = {}


def _add(role: RoleSpec) -> None:
    ROLES[role.name] = role


_add(RoleSpec("Analyst", _COMMON + """
Task: turn the idea into spec.md in the run directory. Sections: Summary, Requirements, Assumptions, Out of scope.
Each requirement is '### REQ-n: title' with fields priority (must|should|could) and acceptance (one testable sentence).
Also write handoffs/requirements.md with a '## Summary' section (max 1500 chars).""",
              READ_TOOLS + ("write_file", "unknown"),
              lambda c: _run(c, "spec.md", "handoffs/requirements.md"), 12))
_add(RoleSpec("Architect", _COMMON + """
Task: write design.md (sections Overview, Decisions) and tasks.md (section Tasks) from the requirements.
Every REQ must be covered by a DES entry: '### DES-n: title', fields covers: [REQ-n], interfaces: none, or
interfaces: see below with exactly one fenced python or text block holding the signatures.
Every DES must be implemented by a TASK: '### TASK-n: title', fields implements: [DES-n], reqs: [REQ-n],
owns: [relative file paths, never tests/ or docs/], depends: [TASK-n] or [], role: Developer.
Tasks that can run in parallel must own different files. Also write handoffs/design.md ('## Summary').""",
              READ_TOOLS + ("write_file", "unknown"),
              lambda c: _run(c, "design.md", "tasks.md", "handoffs/design.md"), 15))
_add(RoleSpec("Developer", _COMMON + """
Task: implement the TASK you are given. Write only the files you own. Follow the interfaces in the design
exactly. Do not write tests or docs. Check your work by reading the files you wrote.""",
              ALL_TOOLS + ("unknown",), _developer, 25))
_add(RoleSpec("Tester", _COMMON + """
Task: write pytest tests under tests/ from the requirements and the interface signatures only (you may not
have code yet). Then write tests.md (sections Strategy, Tests) with 'test_command: pytest -q' in the front
matter and entries '### TEST-n: title' with fields verifies: [REQ-n], file: tests/<file>.py.
Every must requirement needs a TEST. Also write handoffs/testing.md ('## Summary').""",
              READ_TOOLS + ("write_file", "edit_file", "run_shell", "unknown"),
              lambda c: ("tests/**",) + _run(c, "tests.md", "handoffs/testing.md"), 25))
_add(RoleSpec("Debugger", _COMMON + """
Task: make the failing tests pass by fixing the source files you are allowed to change. Do not change
tests. Read the failing output you are given, find the cause, fix it, and explain the fix in one sentence.""",
              ALL_TOOLS + ("unknown",), _developer, 25))
_add(RoleSpec("Writer", _COMMON + """
Task: write user documentation under docs/ and README.md from the design, then docs.md (section Documents)
with entries '### DOC-n: title', fields describes: [DES-n], file: docs/<file>.md (or README.md).
Every DES must be described by a DOC. Also write handoffs/documentation.md ('## Summary').""",
              READ_TOOLS + ("write_file", "edit_file", "unknown"),
              lambda c: ("docs/**", "README.md") + _run(c, "docs.md", "handoffs/documentation.md"), 15))
_add(RoleSpec("Reviewer", _COMMON + """
Task: review the stage artifact against the requirements. Write reviews/<stage>.md with sections Verdict and
Notes. The Verdict section contains one line 'verdict: approve' or 'verdict: revise'. For the coding stage
list each task to redo on its own line in Notes as 'TASK-n: what to fix'. Approve unless something is
wrong, missing or contradicts the requirements.""",
              READ_TOOLS + ("write_file",),
              lambda c: _run(c, f"reviews/{c.stage}.md"), 12))

ROLE_NAMES = tuple(ROLES)
