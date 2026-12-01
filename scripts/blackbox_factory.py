"""Black-box factory runs with scripted stub agents, one per stack. No network, no API key.

For each stack (python-cli, python-api, static-web, node) the factory builds a real small project in a temp
directory. The script then checks the project from the outside: its own tests, lint and run script, the delivery
artifacts, iterate mode, the 5-round debug cap, parallel overlap and role scopes.

Run: .venv/bin/python scripts/blackbox_factory.py [--stack NAME ...]   (exit code 1 when a check fails)
"""
from __future__ import annotations
import argparse
import json
import os
import re
import ast
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import config  # noqa: E402
from agent.factory import stub_scripts as ss  # noqa: E402
from agent.factory.config import FactorySettings  # noqa: E402
from agent.factory.formats import parse_document  # noqa: E402
from agent.factory.runner import FactoryRunner  # noqa: E402
from agent.factory.stub_scripts import StubProviderFactory, tc  # noqa: E402
from agent.providers import Response  # noqa: E402
from agent.workspace import Workspace  # noqa: E402

STACKS = ("python-cli", "python-api", "static-web", "node")
IDEA_WORDS = "a small text statistics tool"

# ---------------------------------------------------------------- stack code
COUNTER_JS = r"""'use strict';
function countWords(text) {
  const counts = {};
  for (const word of text.toLowerCase().match(/[a-z0-9']+/g) || []) {
    counts[word] = (counts[word] || 0) + 1;
  }
  return counts;
}
if (typeof module !== 'undefined') module.exports = { countWords };
"""
REPORT_JS = r"""'use strict';
function renderReport(counts) {
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  return rows.map(([word, n]) => word.padEnd(15) + n).join('\n');
}
if (typeof module !== 'undefined') module.exports = { renderReport };
"""
NODE_CLI_JS = r"""'use strict';
const fs = require('fs');
const { countWords } = require('./counter');
const { renderReport } = require('./report');
const USAGE = 'usage: node src/index.js FILE';
function main(argv, out = console.log) {
  if (argv.length === 1 && (argv[0] === '--help' || argv[0] === '-h')) {
    out(USAGE);
    return 0;
  }
  if (argv.length !== 1) {
    out(USAGE);
    return 2;
  }
  out(renderReport(countWords(fs.readFileSync(argv[0], 'utf8'))));
  return 0;
}
module.exports = { main };
"""
NODE_CLI_TOP_JS = r"""'use strict';
const fs = require('fs');
const { countWords } = require('./counter');
const { renderReport } = require('./report');
const USAGE = 'usage: node src/index.js FILE [--top N]';
function main(argv, out = console.log) {
  const args = argv.slice();
  if (args.length === 1 && (args[0] === '--help' || args[0] === '-h')) {
    out(USAGE);
    return 0;
  }
  let top = 0;
  const i = args.indexOf('--top');
  if (i >= 0) {
    top = Number(args[i + 1]);
    if (!Number.isInteger(top) || top < 1) {
      out('--top needs a number');
      return 2;
    }
    args.splice(i, 2);
  }
  if (args.length !== 1) {
    out(USAGE);
    return 2;
  }
  const lines = renderReport(countWords(fs.readFileSync(args[0], 'utf8'))).split('\n');
  out((top ? lines.slice(0, top) : lines).join('\n'));
  return 0;
}
module.exports = { main };
"""
NODE_INDEX_JS = r"""'use strict';
const { main } = require('./cli');
process.exitCode = main(process.argv.slice(2));
"""
PACKAGE_JSON = json.dumps({"name": "textstats", "version": "0.1.0", "private": True,
                           "scripts": {"test": "node --test", "start": "node src/index.js"}}, indent=2) + "\n"
NODE_TEST_COUNTER = r"""const test = require('node:test');
const assert = require('node:assert');
const { countWords } = require('../src/counter');
test('counts case-insensitively', () => {
  assert.deepStrictEqual(countWords('The the THE cat'), { the: 3, cat: 1 });
});
test('empty text', () => {
  assert.deepStrictEqual(countWords(''), {});
});
"""
NODE_TEST_REPORT = r"""const test = require('node:test');
const assert = require('node:assert');
const { renderReport } = require('../src/report');
test('most frequent first', () => {
  const lines = renderReport({ a: 1, b: 3 }).split('\n');
  assert.ok(lines[0].startsWith('b') && lines[1].startsWith('a'));
});
"""
NODE_TEST_CLI = r"""const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { main } = require('../src/cli');
test('cli prints the report', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ts-'));
  const file = path.join(dir, 'in.txt');
  fs.writeFileSync(file, 'go go stop');
  const lines = [];
  assert.strictEqual(main([file], (s) => lines.push(s)), 0);
  assert.ok(lines.join('\n').includes('go'));
});
"""
NODE_TEST_CLI_TOP = r"""const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { main } = require('../src/cli');
test('top limits rows', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ts-'));
  const file = path.join(dir, 'in.txt');
  fs.writeFileSync(file, 'go go stop wait');
  const lines = [];
  assert.strictEqual(main([file, '--top', '1'], (s) => lines.push(s)), 0);
  assert.deepStrictEqual(lines.join('\n').split('\n'), ['go             2']);
});
"""
WEB_APP_JS = r"""'use strict';
const lib = typeof module !== 'undefined'
  ? { ...require('./counter'), ...require('./report') }
  : { countWords, renderReport };
function analyze(text) {
  return lib.renderReport(lib.countWords(text));
}
if (typeof module !== 'undefined') module.exports = { analyze };
if (typeof document !== 'undefined') {
  document.getElementById('run').addEventListener('click', () => {
    document.getElementById('out').textContent = analyze(document.getElementById('input').value);
  });
}
"""
WEB_APP_TOP_JS = r"""'use strict';
const lib = typeof module !== 'undefined'
  ? { ...require('./counter'), ...require('./report') }
  : { countWords, renderReport };
function analyze(text, top) {
  const lines = lib.renderReport(lib.countWords(text)).split('\n');
  return (top ? lines.slice(0, top) : lines).join('\n');
}
if (typeof module !== 'undefined') module.exports = { analyze };
if (typeof document !== 'undefined') {
  document.getElementById('run').addEventListener('click', () => {
    const top = document.getElementById('top');
    document.getElementById('out').textContent = analyze(
      document.getElementById('input').value, top ? Number(top.value) : 0);
  });
}
"""
WEB_INDEX_HTML = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>textstats</title><link rel="stylesheet" href="src/style.css"></head>
<body>
<h1>textstats</h1>
<textarea id="input" rows="8" cols="60"></textarea>
<p><label>Top <input id="top" type="number" min="0" value="0"></label> <button id="run">Count words</button></p>
<pre id="out"></pre>
<script src="src/counter.js"></script>
<script src="src/report.js"></script>
<script src="src/app.js"></script>
</body>
</html>
"""
WEB_STYLE_CSS = "body { font-family: sans-serif; margin: 2rem; }\npre { background: #f3f3f3; padding: 1rem; }\n"
WEB_TEST_APP = r"""const test = require('node:test');
const assert = require('node:assert');
const { analyze } = require('../src/app');
test('analyze prints the most frequent word first', () => {
  assert.ok(analyze('go go stop').startsWith('go'));
});
"""
WEB_TEST_APP_TOP = r"""const test = require('node:test');
const assert = require('node:assert');
const { analyze } = require('../src/app');
test('top limits rows', () => {
  assert.strictEqual(analyze('go go stop wait', 1), 'go             2');
});
"""
API_APP_PY = '''"""HTTP API: POST /count with a text body returns the word report."""
import sys
from wsgiref.simple_server import make_server
from textstats.counter import count_words
from textstats.report import render_report
USAGE = "usage: python -m textstats [--port N]"
def handle(method: str, path: str, body: bytes = b"") -> tuple[int, str]:
    """Return (status, text) for one request."""
    route = path.split("?", 1)[0]
    if method == "GET" and route == "/health":
        return 200, "ok"
    if method == "POST" and route == "/count":
        return 200, render_report(count_words(body.decode("utf-8", "replace")))
    return 404, "not found"
def application(environ, start_response):
    """WSGI entry point."""
    size = int(environ.get("CONTENT_LENGTH") or 0)
    query = environ.get("QUERY_STRING")
    target = environ["PATH_INFO"] + ("?" + query if query else "")
    status, text = handle(environ["REQUEST_METHOD"], target, environ["wsgi.input"].read(size))
    data = text.encode("utf-8")
    start_response(f"{status} {'OK' if status == 200 else 'Error'}",
                   [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(data)))])
    return [data]
def main(argv: list[str] | None = None) -> int:
    """Serve on 127.0.0.1 until interrupted."""
    args = sys.argv[1:] if argv is None else argv
    if args in (["--help"], ["-h"]):
        print(USAGE)
        return 0
    port = 8000
    if len(args) == 2 and args[0] == "--port" and args[1].isdigit():
        port = int(args[1])
    elif args:
        print(USAGE)
        return 2
    with make_server("127.0.0.1", port, application) as server:
        print(f"serving on http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
    return 0
'''
API_APP_TOP_PY = API_APP_PY.replace(
    "import sys\n", "import sys\nfrom urllib.parse import parse_qs\n").replace(
    '''        return 200, render_report(count_words(body.decode("utf-8", "replace")))''',
    '''        lines = render_report(count_words(body.decode("utf-8", "replace"))).splitlines()
        top = parse_qs(path.partition("?")[2]).get("top", [""])[0]
        return 200, "\\n".join(lines[:int(top)] if top.isdigit() and int(top) > 0 else lines)''')
API_MAIN_PY = "import sys\nfrom textstats.app import main\nsys.exit(main())\n"
API_TEST_APP = '''from textstats.app import handle
def test_count_returns_report():
    status, text = handle("POST", "/count", b"go go stop")
    assert status == 200 and text.startswith("go")
def test_unknown_route_is_404():
    assert handle("GET", "/nope")[0] == 404
'''
API_TEST_APP_TOP = '''from textstats.app import handle
def test_top_limits_rows():
    assert handle("POST", "/count?top=1", b"go go stop wait") == (200, "go             2")
'''

# python content in stub_scripts -> replacement content per stack
CODE = {
    "python-api": {ss.CLI_PY: API_APP_PY, ss.CLI_TOP_PY: API_APP_TOP_PY, ss.MAIN_PY: API_MAIN_PY,
                   ss.TEST_CLI: API_TEST_APP, ss.TEST_CLI_TOP: API_TEST_APP_TOP},
    "node": {ss.COUNTER_PY: COUNTER_JS, ss.REPORT_PY: REPORT_JS, ss.CLI_PY: NODE_CLI_JS, ss.CLI_TOP_PY: NODE_CLI_TOP_JS,
             ss.MAIN_PY: NODE_INDEX_JS, '"""textstats."""\n': PACKAGE_JSON, ss.TEST_COUNTER: NODE_TEST_COUNTER,
             ss.TEST_REPORT: NODE_TEST_REPORT, ss.TEST_CLI: NODE_TEST_CLI, ss.TEST_CLI_TOP: NODE_TEST_CLI_TOP},
    "static-web": {ss.COUNTER_PY: COUNTER_JS, ss.REPORT_PY: REPORT_JS, ss.CLI_PY: WEB_APP_JS, ss.CLI_TOP_PY: WEB_APP_TOP_JS,
                   ss.MAIN_PY: WEB_INDEX_HTML, '"""textstats."""\n': PACKAGE_JSON, ss.TEST_COUNTER: NODE_TEST_COUNTER,
                   ss.TEST_REPORT: NODE_TEST_REPORT, ss.TEST_CLI: WEB_TEST_APP, ss.TEST_CLI_TOP: WEB_TEST_APP_TOP},
}
# python path -> stack path; the longer name first so test_cli_top.py is not caught by test_cli.py
PATHS = {
    "python-api": [("textstats/cli.py", "textstats/app.py"), ("tests/test_cli_top.py", "tests/test_app_top.py"),
                   ("tests/test_cli.py", "tests/test_app.py")],
    "node": [("textstats/counter.py", "src/counter.js"), ("textstats/__init__.py", "package.json"),
             ("textstats/report.py", "src/report.js"), ("textstats/cli.py", "src/cli.js"),
             ("textstats/__main__.py", "src/index.js"), ("tests/test_counter.py", "tests/counter.test.js"),
             ("tests/test_report.py", "tests/report.test.js"), ("tests/test_cli_top.py", "tests/cli_top.test.js"),
             ("tests/test_cli.py", "tests/cli.test.js")],
    "static-web": [("textstats/counter.py", "src/counter.js"), ("textstats/__init__.py", "package.json"),
                   ("textstats/report.py", "src/report.js"), ("textstats/cli.py", "src/app.js"),
                   ("textstats/__main__.py", "index.html"), ("tests/test_counter.py", "tests/counter.test.js"),
                   ("tests/test_report.py", "tests/report.test.js"), ("tests/test_cli_top.py", "tests/app_top.test.js"),
                   ("tests/test_cli.py", "tests/app.test.js")],
}
OLD_BLOCK = ("stack: python-cli\ntest_command: python -m pytest -q\nrun_command: python -m textstats --help\n"
             "lint_command: ruff check .\n")


def run_block(stack: str, port: int) -> str:
    if stack == "python-api":
        return ("stack: python-api\ntest_command: python -m pytest -q\n"
                f"run_command: python -m textstats --port {port}\nlint_command: ruff check .\n")
    if stack == "static-web":
        return (f"stack: static-web\ntest_command: node --test\nrun_command: python -m http.server {port}\n"
                "lint_command: node --check src/app.js\n")
    return ("stack: node\ntest_command: node --test\nrun_command: node src/index.js --help\n"
            "lint_command: node --check src/index.js\n")


class StackStub(StubProviderFactory):
    """The stock stub agents with the python-cli project translated to another stack."""
    def __init__(self, stack: str, port: int = 0, **kw) -> None:
        super().__init__(**kw)
        self.stack, self.port = stack, port

    def _text(self, s: str) -> str:
        stack = self.stack
        s = s.replace(OLD_BLOCK, run_block(stack, self.port))
        s = s.replace("test_command: python -m pytest -q", "test_command: " + (
            "python -m pytest -q" if stack == "python-api" else "node --test"))
        run_text = {"python-api": "POST /count with a text body", "node": "node src/index.js FILE",
                    "static-web": "the page index.html with a text box"}[stack]
        for old in ("python -m textstats FILE [--top N]", "python -m textstats FILE"):
            s = s.replace(old, run_text)
        for old, new in PATHS[stack]:
            s = s.replace(old, new)
        if stack == "static-web":
            s = s.replace("owns: [src/report.js]", "owns: [src/report.js, src/style.css]")
        return s

    def _convert(self, responses: list[Response]) -> list[Response]:
        out = []
        for r in responses:
            calls = []
            for c in r.tool_calls:
                a = dict(c.arguments)
                if c.name == "write_file":
                    body = a["content"]
                    a["content"] = CODE.get(self.stack, {}).get(body) or self._text(body)
                    for old, new in PATHS[self.stack]:
                        if a["path"] == old:
                            a["path"] = new
                calls.append(tc(int(c.id.removeprefix("call") or 0), c.name, **a))
            out.append(Response(text=r.text, tool_calls=calls, usage_total_tokens=r.usage_total_tokens))
        return out

    def default_script(self, call) -> list[Response]:
        responses = self._convert(super().default_script(call))
        if self.stack == "static-web" and call.role == "Developer" and call.node_id == "TASK-2" and not self.iterate_cr:
            responses.insert(0, Response(tool_calls=[tc(9, "write_file", path="src/style.css", content=WEB_STYLE_CSS,
                                                        reason="styles")], usage_total_tokens=60))
        return responses


def make_factory(stack: str, port: int = 0, **kw) -> StubProviderFactory:
    return StubProviderFactory(**kw) if stack == "python-cli" else StackStub(stack, port, **kw)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------- running
def make_runner(ws_path: Path, factory, **kw) -> FactoryRunner:
    ws_path.mkdir(parents=True, exist_ok=True)
    ws = Workspace.validate(str(ws_path))
    allow = {"read": "allow", "write": "allow", "edit": "allow", "shell": "allow"}
    base = config.load_settings(ws_path, {"model": "stub-model", "permissions": allow}).settings
    fs = replace(FactorySettings(), **kw.pop("fs_over", {}))
    kw.setdefault("idea", ss.IDEA if not kw.get("iterate_of") else "")
    idea = kw.pop("idea")
    return FactoryRunner(ws, base, fs, factory, idea, stub=True, auto_checkpoints=True, **kw)


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


class Report:
    def __init__(self, stack: str) -> None:
        self.stack, self.checks = stack, []

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append(Check(f"{self.stack}: {name}", bool(ok), "" if ok else str(detail)[:400]))
        return bool(ok)

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if not c.ok]


def sh(argv: list, cwd: Path, timeout: int = 120, env: dict | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        return 99, str(e)
    return p.returncode, (p.stdout + p.stderr)[-600:]


def project_env() -> dict:
    env = dict(os.environ)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def intervals(runner: FactoryRunner) -> dict[str, tuple[str, str]]:
    start, end = {}, {}
    for e in runner.bus.since(0):
        if e.type == "node_status":
            if e.data["status"] == "running":
                start.setdefault(e.task_id, e.ts)
            elif e.data["status"] in ("done", "failed"):
                end[e.task_id] = e.ts
    return {k: (start[k], end[k]) for k in start if k in end}


def overlaps(a: tuple[str, str], b: tuple[str, str]) -> bool:
    return a[0] < b[1] and b[0] < a[1]  # ISO timestamps with milliseconds compare as text


def tests_seen(out: str) -> bool:
    """True when the runner output shows at least one passing test (an empty suite exits 0 too)."""
    m = re.search(r"(\d+) passed", out) or re.search(r"\bpass (\d+)", out)
    return bool(m) and int(m.group(1)) > 0


def lint_project(stack: str, ws: Path) -> tuple[bool, str]:
    if stack.startswith("python"):
        files = [p for p in ws.rglob("*.py") if ".factory" not in p.parts and ".venv" not in p.parts]
        try:
            for f in files:
                ast.parse(f.read_text(encoding="utf-8"), str(f))
        except SyntaxError as e:
            return False, str(e)
        if shutil.which("ruff"):
            code, out = sh(["ruff", "check", "."], ws)
            return code == 0, out
        return bool(files), f"{len(files)} files compiled"
    files = sorted((ws / "src").glob("*.js"))
    for f in files:
        code, out = sh(["node", "--check", str(f)], ws)
        if code:
            return False, out
    return bool(files), f"{len(files)} files checked"


def run_script_check(stack: str, ws: Path, port: int, timeout: int = 30) -> tuple[bool, str]:
    """Execute scripts/run.sh. Servers must stay up and answer; the others must exit 0."""
    script = ws / "scripts" / "run.sh"
    if not script.exists():
        return False, "scripts/run.sh is missing"
    if stack in ("python-cli", "node"):
        code, out = sh(["sh", str(script)], ws, 30, project_env())
        return code == 0, out
    proc = subprocess.Popen(["sh", str(script)], cwd=ws, env=project_env(), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        deadline, body = time.time() + timeout, None
        while time.time() < deadline and proc.poll() is None:
            try:
                if stack == "python-api":
                    req = urllib.request.Request(f"http://127.0.0.1:{port}/count", data=b"go go stop", method="POST")
                else:
                    req = urllib.request.Request(f"http://127.0.0.1:{port}/index.html")
                with urllib.request.urlopen(req, timeout=2) as r:
                    body = r.read().decode()
                break
            except OSError:
                time.sleep(0.2)
        if body is None:
            return False, f"server did not answer (exit {proc.poll()})"
        want = "go" if stack == "python-api" else "textstats"
        return want in body, body[:200]
    finally:
        try:
            os.killpg(proc.pid, 15)
        except OSError:
            pass
        proc.wait(timeout=10)


RUN_FILES = ("spec.md", "design.md", "tasks.md", "tests.md", "docs.md", "code-review.md", "security.md", "release.md",
             "acceptance.md", "trace.md", "summary.json")
DELIVERY = (".factory/reports/security.md", ".factory/reports/quality.md", ".factory/reports/trace-matrix.md",
            "DELIVERY_REPORT.md", ".github/workflows/ci.yml", "CHANGELOG.md", "RELEASE_NOTES.md", "VERSION",
            "README.md", "docs/usage.md", "Makefile", "scripts/run.sh")


def check_build(rep: Report, stack: str, ws: Path, port: int) -> FactoryRunner | None:
    barrier = threading.Barrier(2, timeout=20)
    seen: set = set()
    lock = threading.Lock()

    def hook(role: str, node: str) -> None:
        with lock:
            first = node in ("TASK-1", "TASK-2") and node not in seen
            seen.add(node)
        if first:
            barrier.wait()  # TASK-1 and TASK-2 must be in flight together or the run fails

    factory = make_factory(stack, port, before_call=hook, latency_s=0.02)
    evil = "tests/evil.js" if stack in ("node", "static-web") else "tests/evil.py"
    factory.overrides[("Developer", "TASK-2", 1)] = [
        Response(tool_calls=[tc(1, "write_file", path=evil, content="x", reason="out of scope")]),
        Response(text="done")]
    runner = make_runner(ws, factory)
    res = runner.run()
    rep.add("factory run passes (exit 0)", res.outcome == "passed" and res.exit_code == 0, f"{res.outcome} {res.report[-300:]}")
    if res.outcome != "passed":
        return None
    d = runner.store.dir
    # project verification, from the outside
    cmd = [sys.executable, "-m", "pytest", "-q"] if stack.startswith("python") else ["node", "--test"]
    code, out = sh(cmd, ws, 180, project_env())
    rep.add("generated project's own tests pass", code == 0 and tests_seen(out), out)
    ok, detail = lint_project(stack, ws)
    rep.add("generated project lints", ok, detail)
    ok, detail = run_script_check(stack, ws, port)
    rep.add("scripts/run.sh works", ok, detail)
    # artifacts
    missing = [f for f in DELIVERY if not (ws / f).is_file()]
    rep.add("delivery files exist", not missing, missing)
    packaging = "pyproject.toml" if stack.startswith("python") else "package.json"
    rep.add("packaging file exists", (ws / packaging).is_file(), packaging)
    missing = [f for f in RUN_FILES if not (d / f).is_file()]
    rep.add("run artifacts exist", not missing, missing)
    sec = (ws / ".factory/reports/security.md").read_text() if (ws / ".factory/reports/security.md").exists() else ""
    rep.add("security report has no high finding", sec and "severity: high" not in sec.lower() and "| high |" not in sec.lower(), sec[:200])
    quality = (ws / ".factory/reports/quality.md").read_text() if (ws / ".factory/reports/quality.md").exists() else ""
    rep.add("quality report lists the tools", "pytest" in quality.lower() or "node" in quality.lower() or "syntax" in quality.lower(), quality[:200])
    matrix = (ws / ".factory/reports/trace-matrix.md").read_text() if (ws / ".factory/reports/trace-matrix.md").exists() else ""
    rep.add("trace matrix covers REQ-1..3", all(f"REQ-{i}" in matrix for i in (1, 2, 3)) and "TEST-" in matrix, matrix[:200])
    rep.add("delivery report names the run", runner.store.run_id in (ws / "DELIVERY_REPORT.md").read_text(), "")
    rep.add("changelog has 0.1.0", "0.1.0" in (ws / "CHANGELOG.md").read_text(), "")
    # parallel overlap, proven by timestamps
    iv = intervals(runner)
    rep.add("TASK-1 and TASK-2 overlap in time", "TASK-1" in iv and "TASK-2" in iv and overlaps(iv["TASK-1"], iv["TASK-2"]), iv)
    rep.add("testing:author overlaps coding", "testing:author" in iv and any(
        overlaps(iv["testing:author"], v) for k, v in iv.items() if k.startswith("TASK-")), iv)
    par = res.summary.get("parallelism", {})
    rep.add("summary records parallelism", par.get("max_observed", 0) >= 2 and par.get("overlap_seconds", 0) > 0, par)
    # role scopes
    events = runner.bus.since(0)
    rep.add("out-of-scope write refused", any(e.type == "scope_violation" and e.data.get("path") == evil for e in events), "no scope_violation event")
    rep.add("out-of-scope file not on disk", not (ws / evil).exists(), evil)
    return runner


def check_iterate(rep: Report, stack: str, ws: Path, base: FactoryRunner, port: int) -> None:
    runner = make_runner(ws, make_factory(stack, port, iterate_cr="CR-1"), iterate_of=base.store.run_id,
                         change_request=ss.ITERATE_CR_TEXT)
    res = runner.run()
    rep.add("iterate run passes", res.outcome == "passed" and res.exit_code == 0, f"{res.outcome} {res.report[-300:]}")
    if res.outcome != "passed":
        return
    ran = [e.task_id for e in runner.bus.since(0) if e.type == "agent_started"]
    rep.add("iterate re-runs only TASK-3", "TASK-3" in ran and "TASK-1" not in ran and "TASK-2" not in ran, ran)
    cmd = [sys.executable, "-m", "pytest", "-q"] if stack.startswith("python") else ["node", "--test"]
    code, out = sh(cmd, ws, 180, project_env())
    rep.add("project tests pass after iterate", code == 0 and tests_seen(out), out)
    top_files = [p for p in ws.rglob("*top*") if p.is_file() and "tests" in p.parts and ".factory" not in p.parts]
    rep.add("iterate added the new test", bool(top_files), "")
    log = (ws / "CHANGELOG.md").read_text()
    rep.add("changelog has 0.2.0 above 0.1.0", "## [0.2.0]" in log and log.index("## [0.2.0]") < log.index("## [0.1.0]"), log[:300])
    rep.add("VERSION bumped", (ws / "VERSION").read_text().strip() == "0.2.0", (ws / "VERSION").read_text())
    rep.add("change request applied", "CR-1" in (ws / ".factory/changerequests.md").read_text()
            and "applied" in (ws / ".factory/changerequests.md").read_text(), "")
    rep.add("delivery report has the change request", "Change request CR-1" in (ws / "DELIVERY_REPORT.md").read_text(), "")
    spec = parse_document((runner.store.dir / "spec.md").read_text())
    rep.add("spec keeps old ids and adds REQ-4", [e.id for e in spec.entries] == ["REQ-1", "REQ-2", "REQ-3", "REQ-4"], "")


def check_debug_limit(rep: Report, stack: str, ws: Path, port: int) -> None:
    factory = make_factory(stack, port)
    counter = {"python-cli": ss.COUNTER_PY}.get(stack) or ss.COUNTER_PY
    if stack in ("node", "static-web"):
        broken = COUNTER_JS + "if (typeof module !== 'undefined') module.exports.countWords = () => ({});\n"
        path = "src/counter.js"
        other = "package.json"
        other_body = PACKAGE_JSON
    else:
        broken = counter + "\ncount_words = lambda text: {}\n"
        path = "textstats/counter.py"
        other = "textstats/__init__.py"
        other_body = '"""textstats."""\n'
    factory.overrides[("Developer", "TASK-1", 1)] = ss.script(
        (path, broken, "unfixable bug"), (other, other_body, "package"))
    runner = make_runner(ws, factory)
    res = runner.run()
    rounds = [c.node_id for c in factory.created if c.role == "Debugger"]
    ev = [e for e in runner.bus.since(0) if e.type == "test_run"]
    rep.add("unfixable failure ends in debug_limit, exit 1", res.outcome == "debug_limit" and res.exit_code == 1, res.outcome)
    rep.add("debugger ran exactly 5 rounds", rounds == [f"DEBUG-{i}" for i in range(1, 6)], rounds)
    rep.add("tests ran 6 times (1 + 5 retests)", len(ev) == 6, len(ev))
    rep.add("summary says 5 rounds", res.summary.get("debug", {}).get("rounds") == 5, res.summary.get("debug"))
    rep.add("later stages did not run", not any(c.node_id == "documentation:final" for c in factory.created), "")


def run_stack(stack: str) -> Report:
    rep = Report(stack)
    if stack in ("node", "static-web") and shutil.which("node") is None:
        rep.add("skipped: node is not installed", True)
        return rep
    tmp = Path(tempfile.mkdtemp(prefix=f"bbfactory-{stack}-")).resolve()
    old_cfg = os.environ.get("AGENT_CONFIG_DIR")
    os.environ["AGENT_CONFIG_DIR"] = str(tmp / "gcfg")
    port = free_port()
    try:
        ws = tmp / "build"
        base = check_build(rep, stack, ws, port)
        if base is not None:
            check_iterate(rep, stack, ws, base, port)
        check_debug_limit(rep, stack, tmp / "debug", port)
    finally:
        if old_cfg is None:
            os.environ.pop("AGENT_CONFIG_DIR", None)
        else:
            os.environ["AGENT_CONFIG_DIR"] = old_cfg
        shutil.rmtree(tmp, ignore_errors=True)
    return rep


def run_msh() -> Report:
    """Black-box coverage for the msh subsystems: hooks during a real run, blocked stages, skills."""
    rep = Report("msh")
    tmp = Path(tempfile.mkdtemp(prefix="bbmsh-")).resolve()
    old_cfg = os.environ.get("AGENT_CONFIG_DIR")
    os.environ["AGENT_CONFIG_DIR"] = str(tmp / "gcfg")
    try:
        from agent.hooks import HookRunner, load_hooks
        from agent.skills import SkillRegistry

        # 1) a passing run with post_tool_use recorder + prompt hook
        ws = tmp / "run1"
        hooklog = tmp / "hooks.jsonl"
        (ws / ".agent").mkdir(parents=True, exist_ok=True)
        (ws / ".agent" / "hooks.json").write_text(json.dumps({"version": 1, "hooks": [
            {"id": "rec", "event": "post_tool_use", "match": "", "action": "shell",
             "command": ["/usr/bin/tee", "-a", str(hooklog)]},
            {"id": "style", "event": "post_tool_use", "action": "prompt",
             "snippet": "Prefer explicit imports.", "priority": 1},
        ]}))
        runner = make_runner(ws, make_factory("python-cli"),
                             hook_runner=HookRunner(load_hooks(ws), ws, "msh-1"))
        res = runner.run()
        rep.add("run with hooks passes", res.outcome == "passed" and res.exit_code == 0,
                f"{res.outcome} {res.report[-200:]}")
        rows = []
        if hooklog.exists():
            rows = [json.loads(l) for l in hooklog.read_text().splitlines() if l.strip()]
        rep.add("post_tool_use hooks fired during the run",
                any(r["event"] == "post_tool_use" for r in rows), len(rows))
        rep.add("hook payloads carry tool names",
                any(r.get("tool") for r in rows if r["event"] == "post_tool_use"), "")

        # 2) a blocking pre-stage hook fails closed and is reported
        from agent.hooks import HookConfig
        ws2 = tmp / "run2"
        ws2.mkdir(parents=True, exist_ok=True)
        block = HookConfig(id="freeze-testing", event="pre_factory_stage", match="^testing$",
                           action="shell",
                           command=("/bin/sh", "-c", "printf 'testing frozen' >&2; exit 2"),
                           snippet="", cwd=None, timeout_s=5.0, env={}, priority=0,
                           enabled=True, source="workspace")
        runner2 = make_runner(ws2, make_factory("python-cli"),
                              hook_runner=HookRunner([block], ws2, "msh-2"))
        res2 = runner2.run()
        blocked = (res2.summary or {}).get("blocked_by_hook", {})
        rep.add("blocking pre-stage hook fails closed", res2.outcome != "passed", res2.outcome)
        rep.add("blocked stage reported in summary", bool(blocked.get("testing")), blocked)
        rep.add("block reason reaches the report",
                any("blocked_by_hook" in w for w in res2.warnings), res2.warnings[-3:])

        # 3) skills: builtins load, the tester role grants use_skill
        reg = SkillRegistry(tmp / "run1")
        names = {s.name for s in reg.all()}
        rep.add("builtin skills load", {"write-tests", "code-review"} <= names, names)
        from agent.factory.roles import ROLES
        from agent.factory.store import RunStore
        from agent.factory.tools_for_role import tools_for_role
        store = RunStore.create(tmp / "run1")
        tools = tools_for_role(ROLES["Tester"], store, skill_registry=reg)
        rep.add("tester role gets use_skill", "use_skill" in tools, sorted(tools)[:8])
        rep.add("use_skill returns the body",
                tools["use_skill"].run({"name": "write-tests"}, None).ok
                and "pytest" in tools["use_skill"].run({"name": "write-tests"}, None).content, "")
    finally:
        if old_cfg is None:
            os.environ.pop("AGENT_CONFIG_DIR", None)
        else:
            os.environ["AGENT_CONFIG_DIR"] = old_cfg
        shutil.rmtree(tmp, ignore_errors=True)
    return rep


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--stack", action="append", choices=STACKS, help="limit to a stack (repeatable)")
    args = p.parse_args(argv)
    failed = total = 0
    for stack in args.stack or STACKS:
        t0 = time.time()
        rep = run_stack(stack)
        for c in rep.checks:
            total += 1
            failed += not c.ok
            print(f"{'PASS' if c.ok else 'FAIL'}: {c.name}" + (f" -> {c.detail}" if c.detail else ""))
        print(f"-- {stack}: {len(rep.checks) - len(rep.failed)}/{len(rep.checks)} in {time.time() - t0:.1f}s")
    t0 = time.time()
    rep = run_msh()
    for c in rep.checks:
        total += 1
        failed += not c.ok
        print(f"{'PASS' if c.ok else 'FAIL'}: {c.name}" + (f" -> {c.detail}" if c.detail else ""))
    print(f"-- msh: {len(rep.checks) - len(rep.failed)}/{len(rep.checks)} in {time.time() - t0:.1f}s")
    print(f"{total - failed}/{total} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
