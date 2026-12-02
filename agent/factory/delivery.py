"""Delivery checks and fallbacks for the factory's late stages.

Real, deterministic checkers (code quality, security scan, traceability) plus scaffolds that fill in the
documentation, packaging, CI and release files an agent did not write. Nothing here calls a model, and
scaffolds never overwrite an existing file.
"""
from __future__ import annotations
import ast
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Sequence
from agent.factory.formats import Document, Entry
from agent.factory.scopes import AUDIT_IGNORE_DIRS

SKIP_DIRS = AUDIT_IGNORE_DIRS | {".factory", "dist", "build", ".github"}
MAX_FILE_BYTES = 1_000_000
SEVERITIES = ("high", "medium", "low")
CODE_SUFFIXES = {".py": "python", ".js": "js", ".mjs": "js", ".cjs": "js", ".ts": "js"}


def iter_files(root: Path) -> list[Path]:
    """Text-sized project files, skipping VCS, virtualenv, cache and factory directories. Sorted."""
    out: list[Path] = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).parts
        if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in rel[:-1]):
            continue
        if any(".tmp." in part or part.endswith(".tmp") for part in rel):
            continue  # transient atomic-save file from a concurrent writer
        try:
            if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_FILE_BYTES:
                continue
        except OSError:
            continue  # vanished between listing and stat (parallel rename)
        out.append(p)
    return out


def read_text(path: Path) -> str | None:
    """File text, or None for binary or unreadable files."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


# ---------------------------------------------------------------- security
@dataclass(frozen=True)
class Finding:
    """One security finding. `snippet` never contains the matched secret."""
    severity: str
    category: str  # secret | dependency | permission | shell-injection
    rule: str
    file: str
    line: int
    detail: str


SECRET_RULES = (
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
)
_ASSIGN = re.compile(r"""(?i)\b[\w.-]*(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)\b"""
                     r"""\s*[:=]\s*(['"])([^'"\s]{8,})\1""")
_PLACEHOLDER = re.compile(r"(?i)example|changeme|change-me|placeholder|your[_-]|<.*>|xxx|\*\*\*|dummy|test|sample|\$\{|%\(|\{\{")
_INTERP = re.compile(r"""f["']|\.format\(|%\s*[\w(]|\+\s*\w|\$\{|`[^`]*\$\{""")
_PY_SHELL = (
    ("shell-true", re.compile(r"\bshell\s*=\s*True\b")),
    ("os-system", re.compile(r"\bos\.(?:system|popen)\s*\(")),
    ("eval", re.compile(r"(?<![\w.])eval\s*\(")),
    ("exec", re.compile(r"(?<![\w.])exec\s*\(")),
)
_JS_SHELL = (
    ("child-process-exec", re.compile(r"(?<![\w$])(?:child_process\.|cp\.)?exec(?:Sync)?\s*\(")),
    ("eval", re.compile(r"(?<![\w.$])eval\s*\(")),
    ("new-function", re.compile(r"\bnew\s+Function\s*\(")),
)
_PERMISSION = (
    ("chmod-777", re.compile(r"chmod\s+(?:-R\s+)?0?777\b|\bchmod\([^)]*0o?777")),
    ("tls-verify-off", re.compile(r"\bverify\s*=\s*False\b|rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0")),
    ("sudo", re.compile(r"(?m)^\s*(?:RUN\s+)?sudo\s")),
)
_PIN_OK = re.compile(r"^[A-Za-z0-9_.\-\[\]]+\s*(?:==|~=|>=|<=|<|>|!=)")
_COMMENT = re.compile(r"^\s*(?:#|//|\*|/\*)")


def _suppressed(line: str) -> bool:
    return "nosec" in line or "factory-ignore" in line


def scan_text(rel: str, text: str) -> list[Finding]:
    """Scan one file's text. Pure; `rel` is the POSIX path used in findings and to pick the language."""
    out: list[Finding] = []
    suffix = Path(rel).suffix
    lang = CODE_SUFFIXES.get(suffix)
    in_tests = rel.startswith(("tests/", "test/")) or "/tests/" in rel or Path(rel).name.startswith("test_")
    uses_cp = "child_process" in text
    for n, line in enumerate(text.splitlines(), 1):
        if _suppressed(line):
            continue
        for rule, rx in SECRET_RULES:
            if rx.search(line):
                out.append(Finding("high", "secret", rule, rel, n, f"looks like a {rule}"))
        m = _ASSIGN.search(line)
        if m and not _PLACEHOLDER.search(m.group(2)) and "environ" not in line and "getenv" not in line \
                and "process.env" not in line:
            out.append(Finding("high", "secret", "hardcoded-credential", rel, n, "credential assigned a literal value"))
        if _COMMENT.match(line):
            continue
        if lang and not in_tests:
            rules = _PY_SHELL if lang == "python" else _JS_SHELL
            for rule, rx in rules:
                if not rx.search(line):
                    continue
                if rule == "child-process-exec" and not uses_cp:
                    continue
                interp = bool(_INTERP.search(line))
                out.append(Finding("high" if interp else "medium", "shell-injection", rule, rel, n,
                                   "dynamic command or code built from data" if interp else
                                   "dangerous call; confirm the input is never user controlled"))
        for rule, rx in _PERMISSION:
            if rx.search(line):
                out.append(Finding("medium", "permission", rule, rel, n, "weak permission or transport setting"))
    return out


def scan_dependencies(rel: str, text: str) -> list[Finding]:
    """Dependency smells in requirements*.txt and package.json."""
    out: list[Finding] = []
    name = Path(rel).name
    if name.startswith("requirements") and name.endswith(".txt"):
        for n, raw in enumerate(text.splitlines(), 1):
            line = raw.split("#", 1)[0].strip()
            if not line or line.startswith("-"):
                continue
            if re.search(r"(?:git\+|https?://)", line):
                sev = "medium" if "http://" in line or "git+http://" in line else "low"
                out.append(Finding(sev, "dependency", "url-dependency", rel, n, "dependency installed from a URL"))
            elif not _PIN_OK.match(line):
                out.append(Finding("low", "dependency", "unpinned", rel, n, f"{line.split('[')[0]} has no version constraint"))
    elif name == "package.json":
        import json
        try:
            data = json.loads(text)
        except ValueError:
            return out
        for section in ("dependencies", "devDependencies"):
            for pkg, ver in (data.get(section) or {}).items():
                if isinstance(ver, str) and (ver.strip() in ("*", "latest", "") or ver.startswith(("git", "http"))):
                    line = next((i for i, ln in enumerate(text.splitlines(), 1) if f'"{pkg}"' in ln), 1)
                    out.append(Finding("medium", "dependency", "loose-dependency", rel, line,
                                       f"{pkg} uses '{ver or 'empty'}'"))
    return out


def scan_project(root: Path) -> list[Finding]:
    """Scan every project file. Findings are sorted by severity, file and line."""
    out: list[Finding] = []
    for p in iter_files(root):
        rel = p.relative_to(root).as_posix()
        if p.name == ".env" or (p.name.startswith(".env.") and not p.name.endswith((".example", ".sample"))):
            out.append(Finding("medium", "secret", "env-file", rel, 1, "environment file in the project tree"))
            continue
        if p.stat().st_mode & 0o002:
            out.append(Finding("medium", "permission", "world-writable", rel, 1, "file is world writable"))
        text = read_text(p)
        if text is None:
            continue
        out += scan_text(rel, text) + scan_dependencies(rel, text)
    return sorted(out, key=lambda f: (SEVERITIES.index(f.severity), f.file, f.line, f.rule))


def blocking(findings: Sequence[Finding]) -> list[Finding]:
    """Findings that fail the security stage: every high severity one."""
    return [f for f in findings if f.severity == "high"]


def render_security(findings: Sequence[Finding], files_scanned: int) -> str:
    """security.md for .factory/reports."""
    lines = ["# Security report", "", "## Scan", "",
             f"Scanned {files_scanned} files for hard-coded secrets, shell and code injection patterns "
             "(shell=True, os.system, eval, exec, child_process.exec), dependency smells and permission smells.",
             "Add `nosec` or `factory-ignore` to a line to suppress a reviewed finding.", "", "## Findings", ""]
    if not findings:
        lines.append("No findings.")
    else:
        lines += ["| Severity | Category | Rule | Location | Detail |", "|---|---|---|---|---|"]
        lines += [f"| {f.severity} | {f.category} | {f.rule} | {f.file}:{f.line} | {f.detail} |" for f in findings]
    high = len(blocking(findings))
    lines += ["", "## Verdict", "", f"{'FAIL' if high else 'PASS'}: {high} high severity finding(s), "
              f"{len(findings) - high} other."]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- quality
@dataclass
class ToolResult:
    """One quality tool outcome. status is PASS, FAIL or SKIPPED (with the reason in `detail`)."""
    name: str
    status: str
    detail: str = ""
    output: str = ""


Runner = Callable[[list, Path, int], "tuple[int, str]"]


def default_runner(argv: list, cwd: Path, timeout: int) -> tuple[int, str]:
    """Run an argument list without a shell. Raises OSError or TimeoutExpired to the caller."""
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, shell=False)
    return p.returncode, (p.stdout + p.stderr)


def _python_syntax(root: Path, files: Sequence[Path]) -> ToolResult:
    bad = []
    for p in files:
        text = read_text(p)
        try:
            ast.parse(text or "", filename=str(p))
        except SyntaxError as exc:
            bad.append(f"{p.relative_to(root).as_posix()}:{exc.lineno}: {exc.msg}")
    if bad:
        return ToolResult("python-syntax", "FAIL", f"{len(bad)} file(s) do not parse", "\n".join(bad))
    return ToolResult("python-syntax", "PASS", f"{len(files)} file(s) parse")


def run_quality(root: Path, last_test=None, runner: Runner = default_runner,
                which: Callable[[str], str | None] = shutil.which, timeout: int = 120) -> list[ToolResult]:
    """Run the code quality tools that are installed; the rest are recorded as SKIPPED with a reason."""
    files = [p for p in iter_files(root)]
    py = [p for p in files if p.suffix == ".py"]
    js = [p for p in files if p.suffix in (".js", ".mjs", ".cjs")]
    results: list[ToolResult] = []

    def tool(name: str, argv: list, has_files: bool, need: str, why_none: str) -> None:
        if not has_files:
            results.append(ToolResult(name, "SKIPPED", why_none))
        elif need and which(need) is None:
            results.append(ToolResult(name, "SKIPPED", f"{need} is not installed"))
        else:
            try:
                code, out = runner(argv, root, timeout)
            except subprocess.TimeoutExpired:
                results.append(ToolResult(name, "FAIL", f"timed out after {timeout}s"))
            except OSError as exc:
                results.append(ToolResult(name, "SKIPPED", f"could not start: {exc.__class__.__name__}"))
            else:
                results.append(ToolResult(name, "PASS" if code == 0 else "FAIL", f"exit {code}", out[-2000:]))

    results.append(_python_syntax(root, py) if py else ToolResult("python-syntax", "SKIPPED", "no Python files"))
    tool("ruff", ["ruff", "check", "."], bool(py), "ruff", "no Python files")
    tool("mypy", ["mypy", "."], bool(py), "mypy", "no Python files")
    if js and which("node"):
        bad = []
        for p in js:
            try:
                code, out = runner(["node", "--check", str(p)], root, timeout)
            except (OSError, subprocess.SubprocessError):
                bad.append(f"{p.relative_to(root).as_posix()}: could not run node")
                continue
            if code != 0:
                bad.append(f"{p.relative_to(root).as_posix()}: {out.strip().splitlines()[0] if out.strip() else 'syntax error'}")
        results.append(ToolResult("node-check", "FAIL" if bad else "PASS",
                                  f"{len(bad)} of {len(js)} file(s) failed" if bad else f"{len(js)} file(s) pass",
                                  "\n".join(bad)))
    else:
        results.append(ToolResult("node-check", "SKIPPED", "no JavaScript files" if not js else "node is not installed"))
    if last_test is None:
        results.append(ToolResult("pytest", "SKIPPED", "no test run recorded"))
    elif getattr(last_test, "skipped", False):
        results.append(ToolResult("pytest", "SKIPPED", "test runner was not available"))
    else:
        cmd = getattr(last_test, "command", "") or "tests"
        results.append(ToolResult("pytest", "PASS" if last_test.passed else "FAIL", f"last run of `{cmd}`"))
    return results


def quality_failures(results: Sequence[ToolResult]) -> list[ToolResult]:
    """Tools that ran and failed."""
    return [r for r in results if r.status == "FAIL"]


def render_quality(results: Sequence[ToolResult]) -> str:
    """quality.md for .factory/reports."""
    lines = ["# Quality report", "", "## Tools", "", "| Tool | Status | Detail |", "|---|---|---|"]
    lines += [f"| {r.name} | {r.status} | {r.detail} |" for r in results]
    lines += ["", "## Findings", ""]
    shown = [r for r in results if r.status == "FAIL"]
    if not shown:
        lines.append("No tool reported a failure.")
    for r in shown:
        lines += [f"### {r.name}", "", "```", r.output.strip() or r.detail, "```", ""]
    bad = len(shown)
    skipped = sum(r.status == "SKIPPED" for r in results)
    lines += ["## Verdict", "", f"{'FAIL' if bad else 'PASS'}: {bad} failing, {skipped} skipped, "
              f"{sum(r.status == 'PASS' for r in results)} passing."]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- traceability and acceptance
def _entries(docs: Mapping[str, Document], type_: str) -> list[Entry]:
    return sorted((e for d in docs.values() for e in d.entries if e.type == type_), key=lambda e: e.number)


@dataclass
class MatrixRow:
    """Links of one requirement."""
    req: str
    title: str
    des: list
    tasks: list
    tests: list
    docs: list
    missing: list = field(default_factory=list)


def build_matrix(docs: Mapping[str, Document], expected: tuple = ("TASK", "TEST", "DOC")) -> list[MatrixRow]:
    """One row per REQ that is not dropped. `missing` names the link kinds that are absent
    (DES always; TASK, TEST and DOC only when their stages are configured, via `expected`)."""
    dess, tasks = _entries(docs, "DES"), _entries(docs, "TASK")
    tests, dentries = _entries(docs, "TEST"), _entries(docs, "DOC")
    rows: list[MatrixRow] = []
    for r in _entries(docs, "REQ"):
        if r.fields.get("status") == "dropped":
            continue
        ds = [d.id for d in dess if r.id in d.list_field("covers")]
        ts = [t.id for t in tasks if r.id in t.list_field("reqs") or set(ds) & set(t.list_field("implements"))]
        te = [t.id for t in tests if r.id in t.list_field("verifies")]
        do = [x.id for x in dentries if set(ds) & set(x.list_field("describes"))]
        row = MatrixRow(r.id, r.title, ds, ts, te, do)
        for kind, got in (("DES", ds), ("TASK", ts), ("TEST", te), ("DOC", do)):
            if not got and (kind == "DES" or kind in expected):
                row.missing.append(kind)
        rows.append(row)
    return rows


def unmapped(rows: Sequence[MatrixRow]) -> list[str]:
    """Messages for every REQ that lacks a DES, TASK, TEST or DOC link."""
    return [f"{r.req}: no {', '.join(r.missing)}" for r in rows if r.missing]


def render_matrix(rows: Sequence[MatrixRow], tests_passed: bool | None) -> str:
    """trace-matrix.md: each REQ with its links and whether its tests passed."""
    verdict = {True: "PASS", False: "FAIL", None: "NOT RUN"}[tests_passed]
    lines = ["# Trace matrix", "", f"Last test run: **{verdict}**", "",
             "| REQ | Title | DES | TASK | TEST | DOC | Result |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        if r.missing:
            result = "UNMAPPED (" + ", ".join(r.missing) + ")"
        elif tests_passed is True:
            result = "PASS"
        else:
            result = verdict if r.tests else "UNMAPPED (TEST)"
        lines.append(f"| {r.req} | {r.title} | {', '.join(r.des)} | {', '.join(r.tasks)} | "
                     f"{', '.join(r.tests)} | {', '.join(r.docs)} | {result} |")
    gaps = unmapped(rows)
    lines += ["", "## Gaps", ""] + ([f"- {g}" for g in gaps] or ["- none"])
    return "\n".join(lines) + "\n"


def acceptance_problems(rows: Sequence[MatrixRow], tests_passed: bool | None, expect_tests: bool = True) -> list[str]:
    """Reasons acceptance fails: no requirements, an unmapped REQ, or a failing test run."""
    out = [] if rows else ["no requirements were recorded"]
    out += unmapped(rows)
    if expect_tests and tests_passed is False:
        out.append("the last test run failed")
    return out


def render_delivery(idea: str, run_id: str, rows: Sequence[MatrixRow], tests: str, how_to_run: Sequence[str],
                    built: Sequence[str], limitations: Sequence[str], quality: str, security: str,
                    problems: Sequence[str]) -> str:
    """DELIVERY_REPORT.md: what was built, how to run it, test results and known limitations."""
    status = "ACCEPTED" if not problems else "NOT ACCEPTED"
    lines = ["# Delivery report", "", f"Run: `{run_id}`", f"Status: **{status}**", "",
             "## What was built", "", idea.strip()[:600], ""]
    lines += [f"- {r.req}: {r.title} (design {', '.join(r.des) or '-'}, tests {', '.join(r.tests) or '-'})" for r in rows]
    lines += ["", "## Files", ""] + [f"- `{b}`" for b in built[:60]]
    lines += ["", "## How to run", ""] + [f"    {c}" for c in how_to_run]
    lines += ["", "## Test results", "", tests, "", "## Quality and security", "", f"- Quality: {quality}",
              f"- Security: {security}", "", "## Known limitations", ""]
    lines += [f"- {x}" for x in limitations] or ["- none recorded"]
    if problems:
        lines += ["", "## Acceptance problems", ""] + [f"- {p}" for p in problems]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- scaffolds (never overwrite)
def detect_stack(root: Path, commands: Mapping[str, str]) -> str:
    """The stack from the design commands, else from the files present."""
    if commands.get("stack"):
        return commands["stack"]
    if (root / "package.json").exists():
        return "static-web" if (root / "index.html").exists() else "node"
    return "python-cli"


def project_name(root: Path) -> str:
    """A package-safe project name: the first top-level Python package, else the folder name."""
    for p in sorted(root.iterdir()):
        if p.is_dir() and (p / "__init__.py").exists() and p.name not in ("tests", "docs", "scripts"):
            return p.name
    return re.sub(r"[^a-z0-9_]+", "_", root.name.lower()).strip("_") or "app"


def read_version(root: Path) -> str:
    """Version from VERSION, else 0.1.0."""
    try:
        v = (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.1.0"
    return v if re.match(r"^\d+\.\d+\.\d+$", v) else "0.1.0"


def run_steps(stack: str, name: str, commands: Mapping[str, str]) -> list[str]:
    """The install, test and run commands to show a user."""
    steps = []
    install = commands.get("install_command") or {"python-cli": "python -m pip install -e .",
                                                  "python-api": "python -m pip install -e .",
                                                  "node": "npm install"}.get(stack)
    if install:
        steps.append(install)
    steps.append(commands.get("test_command") or ("node --test" if stack in ("node", "static-web") else "python -m pytest -q"))
    default_run = {"python-cli": f"python -m {name} --help", "python-api": f"python -m {name}",
                   "node": "node src/index.js", "static-web": "python -m http.server 8000"}.get(stack, "")
    run = commands.get("run_command") or default_run
    if run:
        steps.append(run)
    return steps


def _requirement_lines(docs: Mapping[str, Document]) -> list[str]:
    return [f"- {r.id}: {r.title}" for r in _entries(docs, "REQ") if r.fields.get("status") != "dropped"]


def scaffold(root: Path, docs: Mapping[str, Document], idea: str, commands: Mapping[str, str]) -> list[str]:
    """Create the documentation, packaging, CI and release files that are missing. Returns the paths written."""
    stack = detect_stack(root, commands)
    name = project_name(root)
    version = read_version(root)
    steps = run_steps(stack, name, commands)
    reqs = _requirement_lines(docs)
    des = [f"- {d.id}: {d.title}" for d in _entries(docs, "DES")]
    title = name.replace("_", " ")
    run_block = "\n".join(steps)
    is_py = stack.startswith("python")
    test_cmd = commands.get("test_command") or ("python -m pytest -q" if is_py else "node --test")
    files: dict[str, str] = {
        "README.md": f"# {title}\n\n{idea.strip()[:400]}\n\n## Quick start\n\n```\n{run_block}\n```\n\n"
                     f"## Requirements\n\n{chr(10).join(reqs)}\n\nSee docs/usage.md, docs/api.md and docs/architecture.md.\n",
        "docs/usage.md": f"# Usage\n\n## Install and run\n\n```\n{run_block}\n```\n\n## Tests\n\n```\n{test_cmd}\n```\n",
        "docs/api.md": "# API\n\n" + ("\n".join(_api_lines(root, name)) or "No public interface was found.") + "\n",
        "docs/architecture.md": f"# Architecture\n\nStack: {stack}\n\n## Design decisions\n\n{chr(10).join(des) or 'none recorded'}\n",
        "Makefile": f".PHONY: test run\n\ntest:\n\t{test_cmd}\n\nrun:\n\t{steps[-1]}\n",
        "scripts/run.sh": f"#!/usr/bin/env sh\nset -eu\ncd \"$(dirname \"$0\")/..\"\n{steps[-1]}\n",
        ".github/workflows/ci.yml": _ci(stack, steps, test_cmd, commands),
        "CHANGELOG.md": f"# Changelog\n\n## [{version}]\n\n### Added\n{chr(10).join(reqs) or '- initial release'}\n",
        "RELEASE_NOTES.md": f"# Release {version}\n\nTag: `v{version}` (create it yourself after review: `git tag -a v{version}`).\n\n"
                            f"## What is in this release\n\n{chr(10).join(reqs) or '- initial release'}\n",
    }
    if is_py and not (root / "pyproject.toml").exists() and not (root / "setup.py").exists():
        files["pyproject.toml"] = (f"[build-system]\nrequires = [\"setuptools>=61\"]\nbuild-backend = \"setuptools.build_meta\"\n\n"
                                   f"[project]\nname = \"{name.replace('_', '-')}\"\nversion = \"{version}\"\n"
                                   f"requires-python = \">=3.10\"\n\n[tool.setuptools]\npackages = [\"{name}\"]\n")
    if stack in ("node", "static-web") and not (root / "package.json").exists():
        import json
        files["package.json"] = json.dumps({"name": name.replace("_", "-"), "version": version, "private": True,
                                            "scripts": {"test": "node --test", "start": steps[-1]}}, indent=2) + "\n"
    if not (root / "VERSION").exists():
        files["VERSION"] = version + "\n"
    written = []
    for rel, text in files.items():
        path = root / rel
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if rel == "scripts/run.sh":
            path.chmod(0o755)
        written.append(rel)
    return written


def _api_lines(root: Path, name: str) -> list[str]:
    out: list[str] = []
    for p in iter_files(root):
        if p.suffix != ".py" or "tests" in p.relative_to(root).parts or p.name.startswith("_"):
            continue
        try:
            tree = ast.parse(read_text(p) or "")
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
                kind = "class" if isinstance(node, ast.ClassDef) else "def"
                doc = (ast.get_docstring(node) or "").splitlines()
                out.append(f"- `{kind} {node.name}` in `{p.relative_to(root).as_posix()}`" + (f": {doc[0]}" if doc else ""))
    return out


def _ci(stack: str, steps: Sequence[str], test_cmd: str, commands: Mapping[str, str]) -> str:
    head = "name: CI\n\non:\n  push:\n  pull_request:\n\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n"
    if stack.startswith("python"):
        setup = "      - uses: actions/setup-python@v5\n        with:\n          python-version: \"3.11\"\n"
        install = "      - run: python -m pip install -e . pytest\n"
    else:
        setup = "      - uses: actions/setup-node@v4\n        with:\n          node-version: 20\n"
        install = "      - run: npm install\n" if (commands.get("install_command") or stack == "node") else ""
    return head + setup + install + f"      - run: {test_cmd}\n"
