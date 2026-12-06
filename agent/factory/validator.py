"""Mechanical validation of stage outputs against the ground-truth rules. Pure."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Mapping

from agent.factory.formats import (ID_RE, REQUIRED_FRONT, STATUSES, Document, Entry,
                                   fenced_blocks)
from agent.factory.stacks import parse_commands, validate_commands

FILE_TYPE = {"spec.md": "REQ", "design.md": "DES", "tasks.md": "TASK", "tests.md": "TEST",
             "docs.md": "DOC", "questions.md": "UNKNOWN", "code-review.md": "CR",
             "security.md": "SEC", "release.md": "REV"}
REQUIRED_SECTIONS = {
    "spec.md": ("Summary", "Requirements", "Assumptions", "Out of scope"),
    "design.md": ("Overview", "Decisions", "Run commands"),
    "tasks.md": ("Tasks",),
    "tests.md": ("Strategy", "Tests"),
    "docs.md": ("Documents",),
    "code-review.md": ("Summary", "Findings"),
    "security.md": ("Scan", "Findings"),
    "release.md": ("Release",),
    "acceptance.md": ("Verdict", "Gaps"),
}
REQUIRED_FIELDS = {
    "REQ": ("priority", "acceptance"),
    "DES": ("covers", "interfaces"),
    "TASK": ("implements", "reqs", "owns", "depends", "role"),
    "TEST": ("verifies", "file"),
    "DOC": ("describes", "file"),
    "UNKNOWN": ("default", "asked_by"),
    "CR": ("severity", "file", "status"),
    "SEC": ("severity", "category", "file", "status", "rationale"),
    "REV": ("version", "tag"),
}
# allowed values of enumerated fields, per entry type
ENUM_FIELDS = {
    "CR": {"severity": ("high", "medium", "low"), "status": ("open", "fixed", "accepted")},
    "SEC": {"severity": ("high", "medium", "low"), "status": ("open", "fixed", "accepted", "false_positive"),
            "category": ("secret", "dependency", "permission", "shell-injection", "other")},
}
VERDICTS = ("accepted", "accepted_with_gaps", "rejected")
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
REF_FIELDS = {"covers": "REQ", "implements": "DES", "reqs": "REQ", "depends": "TASK",
              "verifies": "REQ", "task": "TEST_TASK", "describes": "DES"}
STAGE_FILES = {"requirements": ("spec.md",), "design": ("design.md", "tasks.md"),
               "coding": ("tasks.md",), "testing": ("tests.md",), "documentation": ("docs.md",),
               "quality": ("code-review.md",), "security": ("security.md",), "release": ("release.md",),
               "acceptance": ("acceptance.md",)}
MAX_TASK_NUMBER = 899
_GLOB = re.compile(r"[*?\[\]{}]")


@dataclass(frozen=True)
class Problem:
    """One validation problem. `id` names the offending entry when there is one."""
    code: str
    file: str
    id: str | None
    line: int | None
    message: str


@dataclass
class ValidationContext:
    """Facts gathered by the caller so the validator stays pure."""
    owned_sizes: Mapping[str, int | None] = field(default_factory=dict)
    change_counts: Mapping[str, int] = field(default_factory=dict)
    skipped: frozenset = frozenset()
    done_tasks: frozenset = frozenset()
    max_tasks: int = 30
    file_exists: Callable[[str], bool] | None = None  # workspace path check for findings (None = skip)
    gaps: tuple = ()  # must-requirement gaps found by the acceptance matrix
    stack: str | None = None  # stack the user chose; the design must use it


STAGE_ROLES = ("testing", "documentation", "quality", "security", "release", "acceptance")


def _num(id_: str) -> int:
    m = re.search(r"(\d+)$", id_)
    return int(m.group(1)) if m else 0


def find_cycle(edges: Mapping[str, list[str]]) -> list[str] | None:
    """Return one cycle `[a, b, ..., a]` in a directed graph, or None."""
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(n: str) -> list[str] | None:
        state[n] = 1
        stack.append(n)
        for m in sorted(edges.get(n, [])):
            if state.get(m, 0) == 1:
                return stack[stack.index(m):] + [m]
            if state.get(m, 0) == 0:
                found = visit(m)
                if found:
                    return found
        stack.pop()
        state[n] = 2
        return None

    for node in sorted(edges):
        if state.get(node, 0) == 0:
            found = visit(node)
            if found:
                return found
    return None


def owns_intersect(a: str, b: str) -> bool:
    """True if two ownership entries are equal or one is a directory prefix of the other."""
    if a == b:
        return True
    return (a.endswith("/") and b.startswith(a)) or (b.endswith("/") and a.startswith(b))


def _all_ids(docs: Mapping[str, Document]) -> set[str]:
    return {e.id for d in docs.values() for e in d.entries}


def _check_doc(name: str, doc: Document, out: list[Problem]) -> None:
    for key in REQUIRED_FRONT:
        if key not in doc.front or not doc.front.get(key):
            out.append(Problem("bad_front_matter", name, None, 1, f"missing front matter key '{key}'"))
    if doc.front.get("status") and doc.front["status"] not in STATUSES:
        out.append(Problem("bad_front_matter", name, None, 1,
                           f"status must be one of {', '.join(STATUSES)}"))
    for line, msg in doc.errors:
        out.append(Problem("bad_front_matter", name, None, line, msg))
    present = set(doc.section_names())
    for sec in REQUIRED_SECTIONS.get(name, ()):
        if sec not in present:
            out.append(Problem("missing_section", name, None, None, f"missing section '## {sec}'"))


def _check_entries(name: str, doc: Document, out: list[Problem]) -> None:
    expected = FILE_TYPE.get(name)
    seen: dict[str, int] = {}
    for e in doc.entries:
        if not ID_RE.match(e.id) or (expected and e.type != expected and not (
                name == "tasks.md" and e.type == "TASK")):
            out.append(Problem("bad_id", name, e.id, e.line,
                               f"{e.id} is not a valid {expected or 'ID'} in {name}"))
            continue
        if e.id in seen:
            out.append(Problem("duplicate_id", name, e.id, e.line,
                               f"{e.id} already defined at line {seen[e.id]}"))
        seen.setdefault(e.id, e.line)
        if e.type == "TASK" and e.number > MAX_TASK_NUMBER:
            out.append(Problem("bad_id", name, e.id, e.line, f"{e.id}: TASK numbers must be 1..{MAX_TASK_NUMBER}"))
        for req in REQUIRED_FIELDS.get(e.type, ()):
            if req not in e.fields or (e.fields[req] in ("", None)):
                if req in ("depends",) and e.fields.get(req) == []:
                    continue
                if isinstance(e.fields.get(req), list) and e.fields[req] == [] and req == "depends":
                    continue
                out.append(Problem("missing_field", name, e.id, e.line, f"{e.id} is missing field '{req}'"))
        if e.type == "REQ" and e.fields.get("priority") not in (None, "must", "should", "could"):
            out.append(Problem("missing_field", name, e.id, e.line, f"{e.id}: priority must be must/should/could"))


def _check_interfaces(name: str, doc: Document, out: list[Problem]) -> None:
    for e in doc.entries:
        if e.type != "DES":
            continue
        value = e.fields.get("interfaces")
        blocks = [b for b in fenced_blocks(e.body)]
        usable = [b for b in blocks if b[0] in ("text", "python") and b[1].strip()]
        ok = (value == "none" and not blocks) or (value == "see below" and len(blocks) == 1 and len(usable) == 1)
        if not ok:
            out.append(Problem("missing_interfaces", name, e.id, e.line,
                               f"{e.id}: interfaces must be 'none', or 'see below' with exactly one "
                               "non-empty ```text or ```python block"))


def _check_refs(name: str, doc: Document, ids: set[str], out: list[Problem]) -> None:
    for e in doc.entries:
        for key in REF_FIELDS:
            if key not in e.fields:
                continue
            for ref in e.list_field(key):
                if ref not in ids:
                    out.append(Problem("unknown_ref", name, e.id, e.field_lines.get(key, e.line),
                                       f"{e.id} cites {ref} in '{key}' but {ref} does not exist"))


def _check_tasks(name: str, doc: Document, ctx: ValidationContext, out: list[Problem]) -> None:
    tasks = [e for e in doc.entries if e.type == "TASK"]
    if len(tasks) > ctx.max_tasks:
        out.append(Problem("too_many_tasks", name, None, None, f"{len(tasks)} tasks, limit is {ctx.max_tasks}"))
    ids = {t.id for t in tasks}
    for t in tasks:
        owns = t.list_field("owns")
        if not owns:
            out.append(Problem("task_no_owns", name, t.id, t.line,
                                f"{t.id} owns no files (tasks must create source files; tests/, docs/, "
                                "scripts/, CI and release files are written by other roles — delete this "
                                "task and cover its REQs from a code task instead of inventing files)"))
        for p in owns:
            bad = (p.startswith("/") or ".." in p.split("/") or "\0" in p
                   or p.startswith((".factory", ".agent", "tests/", "docs/", ".github/", "scripts/"))
                   or p in ("CHANGELOG.md", "RELEASE_NOTES.md", "VERSION")
                   or p in ("tests", "docs") or _GLOB.search(p) or "\\" in p)
            if bad:
                hint = (" (tests/, docs/, scripts/, CI and release files are written by other roles; "
                        "delete this task instead of changing its owns)"
                        if p.startswith(("tests", "docs", "scripts", ".github")) else "")
                out.append(Problem("bad_owns", name, t.id, t.line, f"{t.id}: invalid owns path '{p}'{hint}"))
        for d in t.list_field("depends"):
            if d == t.id:
                out.append(Problem("bad_depends", name, t.id, t.line, f"{t.id} depends on itself"))
            elif d not in ids:
                out.append(Problem("bad_depends", name, t.id, t.line, f"{t.id} depends on unknown {d}"))
    dep_edges = {t.id: [d for d in t.list_field("depends") if d in ids and d != t.id] for t in tasks}
    cycle = find_cycle(dep_edges)
    if cycle:
        out.append(Problem("bad_depends", name, cycle[0], None, "dependency cycle " + " -> ".join(cycle)))
        return
    wait: dict[str, list[str]] = {t.id: list(dep_edges[t.id]) for t in tasks}
    for a in tasks:
        for b in tasks:
            if a.id != b.id and _num(b.id) < _num(a.id) and any(
                    owns_intersect(x, y) for x in a.list_field("owns") for y in b.list_field("owns")):
                wait[a.id].append(b.id)
    cycle = find_cycle(wait)
    if cycle:
        out.append(Problem("owns_dep_inversion", name, cycle[0], None,
                           "ownership and dependencies deadlock: " + " -> ".join(cycle)))


def _check_files(name: str, doc: Document, out: list[Problem]) -> None:
    for e in doc.entries:
        f = e.fields.get("file")
        if e.type == "TEST" and isinstance(f, str) and not (f.startswith("tests/") and ".." not in f.split("/")):
            out.append(Problem("bad_test_file", name, e.id, e.line, f"{e.id}: file '{f}' must be under tests/"))
        if e.type == "DOC" and isinstance(f, str) and not (
                (f.startswith("docs/") and ".." not in f.split("/")) or f == "README.md"):
            out.append(Problem("bad_doc_file", name, e.id, e.line, f"{e.id}: file '{f}' must be under docs/ or README.md"))


def _safe_rel(path: str) -> bool:
    return bool(path) and not (path.startswith("/") or ".." in path.split("/") or "\0" in path or "\\" in path)
def _check_findings(name: str, doc: Document, ctx: ValidationContext, out: list[Problem]) -> None:
    """CR, SEC and REV entries: enumerated values, cited files that exist, release version format."""
    for e in doc.entries:
        for key, allowed in ENUM_FIELDS.get(e.type, {}).items():
            value = e.fields.get(key)
            if isinstance(value, str) and value and value not in allowed:
                out.append(Problem("bad_value", name, e.id, e.field_lines.get(key, e.line),
                                   f"{e.id}: {key} must be one of {', '.join(allowed)}"))
        f = e.fields.get("file")
        if e.type in ("CR", "SEC") and isinstance(f, str) and f:
            if not _safe_rel(f) or f.startswith((".factory", ".agent")):
                out.append(Problem("bad_file", name, e.id, e.line, f"{e.id}: file '{f}' is not a workspace path"))
            elif ctx.file_exists is not None and not ctx.file_exists(f):
                out.append(Problem("bad_file", name, e.id, e.line, f"{e.id}: file '{f}' does not exist"))
        if e.type == "SEC" and e.fields.get("status") == "false_positive" and not str(e.fields.get("rationale", "")).strip():
            out.append(Problem("missing_field", name, e.id, e.line, f"{e.id}: a false positive needs a rationale"))
        if e.type == "REV":
            version, tag = e.fields.get("version"), e.fields.get("tag")
            if isinstance(version, str) and not _VERSION.match(version):
                out.append(Problem("bad_version", name, e.id, e.field_lines.get("version", e.line),
                                   f"{e.id}: version must look like 1.2.3"))
            elif isinstance(version, str) and isinstance(tag, str) and tag != f"v{version}":
                out.append(Problem("bad_version", name, e.id, e.field_lines.get("tag", e.line),
                                   f"{e.id}: tag must be v{version}"))
def acceptance_verdict(doc: Document | None) -> str | None:
    """Return accepted, accepted_with_gaps or rejected from acceptance.md, else None."""
    m = re.search(r"(?m)^verdict:\s*(accepted_with_gaps|accepted|rejected)\s*$", doc.text) if doc else None
    return m.group(1) if m else None
def _check_acceptance(name: str, doc: Document, ctx: ValidationContext, out: list[Problem]) -> None:
    verdict = acceptance_verdict(doc)
    if verdict is None:
        out.append(Problem("bad_verdict", name, None, None,
                           "a line 'verdict: accepted', 'verdict: accepted_with_gaps' or 'verdict: rejected' is required"))
        return
    if verdict == "accepted" and ctx.gaps:
        out.append(Problem("acceptance_contradiction", name, None, None,
                           "verdict accepted contradicts the matrix gaps: " + "; ".join(ctx.gaps[:5])))
    gaps_text = doc.text.split("## Gaps", 1)[-1]
    for gap in ctx.gaps:
        gid = gap.split(":", 1)[0]
        if gid not in gaps_text:
            out.append(Problem("gap_not_reported", name, gid, None, f"the Gaps section must cite {gid} ({gap})"))
def blocking_findings(stage: str, docs: Mapping[str, Document]) -> list[str]:
    """Human readable reasons a quality, security or acceptance stage must fail even though it validates."""
    if stage == "acceptance":
        return ["acceptance verdict is rejected"] if acceptance_verdict(docs.get("acceptance.md")) == "rejected" else []
    name = {"quality": "code-review.md", "security": "security.md"}.get(stage)
    doc = docs.get(name) if name else None
    if doc is None:
        return []
    return [f"{e.id} is an open high-severity finding" for e in doc.entries
            if e.type in ("CR", "SEC") and e.fields.get("severity") == "high" and e.fields.get("status") == "open"]
def _check_coverage(stage: str, docs: Mapping[str, Document], out: list[Problem]) -> None:
    def entries(file: str, type_: str) -> list[Entry]:
        return [e for e in docs[file].entries if e.type == type_] if file in docs else []

    reqs = [r for r in entries("spec.md", "REQ") if r.fields.get("status") != "dropped"]
    if stage == "design":
        live_des = [d for d in entries("design.md", "DES") if d.fields.get("status") != "dropped"]
        covered = {c for d in live_des for c in d.list_field("covers")}
        for r in reqs:
            if r.id not in covered:
                out.append(Problem("dropped_req", "design.md", r.id, r.line, f"{r.id} is not covered by any DES"))
        implemented = {i for t in entries("tasks.md", "TASK") for i in t.list_field("implements")}
        for d in live_des:
            realized = d.fields.get("realized_by")
            if realized is not None and realized not in STAGE_ROLES:
                out.append(Problem("bad_realized_by", "design.md", d.id, d.line,
                                    f"{d.id}: realized_by must be one of {', '.join(STAGE_ROLES)}"))
            if d.id not in implemented and not realized:
                out.append(Problem("dropped_req", "tasks.md", d.id, d.line, f"{d.id} is not implemented by any TASK"))
    elif stage == "testing":
        verified = {v for t in entries("tests.md", "TEST") for v in t.list_field("verifies")}
        for r in reqs:
            if r.fields.get("priority") == "must" and r.id not in verified:
                out.append(Problem("dropped_req", "tests.md", r.id, r.line, f"must requirement {r.id} has no TEST"))
    elif stage == "documentation":
        described = {x for t in entries("docs.md", "DOC") for x in t.list_field("describes")}
        for d in entries("design.md", "DES"):
            if d.id not in described:
                out.append(Problem("dropped_req", "docs.md", d.id, d.line, f"{d.id} is not described by any DOC"))


def _check_coding(docs: Mapping[str, Document], ctx: ValidationContext, out: list[Problem]) -> None:
    if "tasks.md" not in docs:
        return
    for t in docs["tasks.md"].entries:
        if t.type != "TASK" or t.id in ctx.skipped or t.fields.get("status") == "dropped":
            continue
        for p in t.list_field("owns"):
            if not p.endswith("/") and not ctx.owned_sizes.get(p):
                out.append(Problem("missing_owned_file", "tasks.md", t.id, t.line,
                                   f"{t.id} must create {p} but it is missing or empty"))
        if t.id in ctx.done_tasks and ctx.change_counts.get(t.id, 0) == 0:
            out.append(Problem("no_changes", "tasks.md", t.id, t.line, f"{t.id} wrote no files"))


def validate_stage(stage: str, docs: Mapping[str, Document], prev: Mapping[str, Document] | None = None,
                   ctx: ValidationContext | None = None) -> list[Problem]:
    """Return every problem found in the artifacts of a stage (empty list means valid)."""
    ctx = ctx or ValidationContext()
    out: list[Problem] = []
    if stage == "coding":
        _check_coding(docs, ctx, out)
        return out
    ids = _all_ids(docs)
    for name in STAGE_FILES.get(stage, ()):
        doc = docs.get(name)
        if doc is None:
            out.append(Problem("missing_section", name, None, None, f"{name} was not written"))
            continue
        _check_doc(name, doc, out)
        _check_entries(name, doc, out)
        _check_refs(name, doc, ids, out)
        _check_files(name, doc, out)
        _check_interfaces(name, doc, out)
        _check_findings(name, doc, ctx, out)
        if name == "acceptance.md":
            _check_acceptance(name, doc, ctx, out)
        if name == "tasks.md":
            _check_tasks(name, doc, ctx, out)
        if name == "design.md" and "Run commands" in doc.section_names():
            cmds, problems = parse_commands(doc)
            line = next(s.line for s in doc.sections if s.name == "Run commands")
            for msg in problems + validate_commands(cmds, ctx.stack):
                out.append(Problem("bad_run_commands", name, None, line, msg))
        if name in ("spec.md", "design.md"):
            for e in doc.entries:
                if re.search(r"(?m)^\s*UNKNOWN:", e.body):
                    out.append(Problem("unknown_misuse", name, e.id, e.line,
                                       f"{e.id}: use the unknown tool instead of writing 'UNKNOWN:' in {name}"))
        if prev and name in prev:
            now = {e.id for e in doc.entries}
            for e in prev[name].entries:
                if e.id not in now:
                    out.append(Problem("renumbered", name, e.id, None,
                                       f"{e.id} existed before and is missing now; mark it status: dropped instead"))
    _check_coverage(stage, docs, out)
    return out


def validate_review(doc: Document | None, name: str = "review") -> list[Problem]:
    """A review needs a Verdict section whose `verdict:` line is approve or revise."""
    if doc is None:
        return [Problem("bad_verdict", name, None, None, "review file was not written")]
    out: list[Problem] = []
    for sec in ("Verdict", "Notes"):
        if sec not in doc.section_names():
            out.append(Problem("missing_section", name, None, None, f"missing section '## {sec}'"))
    if verdict_of(doc) is None:
        out.append(Problem("bad_verdict", name, None, None, "a line 'verdict: approve' or 'verdict: revise' is required"))
    return out


def verdict_of(doc: Document) -> str | None:
    """Return approve or revise from a review document, else None."""
    m = re.search(r"(?m)^verdict:\s*(approve|revise)\s*$", doc.text)
    return m.group(1) if m else None


def format_correction(problems: list[Problem], artifact: str = "the artifact") -> str:
    """Render at most 20 problems as correction text for the author."""
    head = f"Your previous output was rejected. Fix only these problems and rewrite {artifact}:"
    lines = [head]
    for p in problems[:20]:
        where = f"{p.file}:{p.line}" if p.line else p.file
        lines.append(f"{p.code} {where} {p.id or '-'}: {p.message}")
    if len(problems) > 20:
        lines.append(f"... and {len(problems) - 20} more")
    return "\n".join(lines)
