"""Quality, security, scaffold, trace matrix and acceptance checks of the delivery module."""
import subprocess
import pytest
from agent.factory import delivery as d
from agent.factory.formats import parse_document
from agent.factory.testrun import TestRun
from factory_fixtures import make_runner

AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
GH = "ghp_" + "a" * 36


def rules(findings):
    return {(f.category, f.rule) for f in findings}


# ---- security: positive and negative samples
@pytest.mark.parametrize("line,rule", [
    (f'key = "{AWS}"', "aws-access-key"),
    ("-----BEGIN RSA PRIVATE KEY-----", "private-key"),
    (f'token = "{GH}"', "github-token"),
    ('password = "hunter2hunter2"', "hardcoded-credential"),
    ('API_KEY: "q8w7e6r5t4y3"', "hardcoded-credential"),
])
def test_secrets_are_found_and_never_echoed(line, rule):
    found = d.scan_text("app/config.py", line + "\n")
    assert ("secret", rule) in rules(found)
    assert all(AWS not in f.detail and GH not in f.detail and "hunter2" not in f.detail for f in found)


@pytest.mark.parametrize("line", [
    'password = os.environ["PASSWORD"]', 'password = ""', 'api_key = "your-api-key-here"',
    'secret = "changeme-please"', "# password = 'hunter2hunter2'  # nosec", 'token = getenv("T")',
    'password = "short"', 'name = "AKIA is a prefix"',
])
def test_clean_secret_lines_pass(line):
    assert [f for f in d.scan_text("app/c.py", line + "\n") if f.category == "secret"] == []


@pytest.mark.parametrize("line,rule,sev", [
    ("subprocess.run(cmd, shell=True)", "shell-true", "medium"),
    ('subprocess.run(f"ls {path}", shell=True)', "shell-true", "high"),
    ('os.system("rm -rf " + path)', "os-system", "high"),
    ('os.system("clear")', "os-system", "medium"),
    ("result = eval(user_text)", "eval", "medium"),
    ('exec(f"x = {value}")', "exec", "high"),
])
def test_python_injection_patterns(line, rule, sev):
    found = [f for f in d.scan_text("app/run.py", line + "\n") if f.category == "shell-injection"]
    assert [(f.rule, f.severity) for f in found] == [(rule, sev)]


def test_javascript_exec_with_interpolation_is_high():
    src = 'const cp = require("child_process");\ncp.exec(`ls ${dir}`);\nchild_process.exec("ls " + dir);\n'
    found = d.scan_text("src/a.js", src)
    assert [(f.rule, f.severity, f.line) for f in found] == [("child-process-exec", "high", 2), ("child-process-exec", "high", 3)]
    assert d.scan_text("src/a.js", "regex.exec(text);\nconst x = cache.get(1);\n") == []
    assert ("shell-injection", "eval") in rules(d.scan_text("src/a.js", "eval(input)\n"))


@pytest.mark.parametrize("line", [
    "subprocess.run(['ls', path])", "ast.literal_eval(text)", "cursor.execute(sql, args)", "model.eval()",
    "# os.system('x')", 'text = "never call eval( here"  # nosec',
])
def test_safe_python_lines_pass(line):
    assert d.scan_text("app/run.py", line + "\n") == []


def test_tests_directory_is_exempt_from_injection_rules_but_not_secrets():
    assert d.scan_text("tests/test_x.py", "os.system('x')\n") == []
    assert d.scan_text("tests/test_x.py", f'k = "{AWS}"\n')


def test_permission_and_dependency_smells():
    assert ("permission", "chmod-777") in rules(d.scan_text("scripts/x.sh", "chmod 777 data\n"))
    assert ("permission", "tls-verify-off") in rules(d.scan_text("a.py", "requests.get(u, verify=False)\n"))
    req = "flask==2.0\nrequests\n-r other.txt\n# note\nfoo @ git+http://host/x.git\nbar>=1\n"
    found = d.scan_dependencies("requirements.txt", req)
    assert {(f.rule, f.line) for f in found} == {("unpinned", 2), ("url-dependency", 5)}
    pkg = '{"dependencies": {"left": "*", "ok": "^1.2.0"}, "devDependencies": {"x": "latest"}}'
    assert [f.rule for f in d.scan_dependencies("package.json", pkg)] == ["loose-dependency"] * 2
    assert d.scan_dependencies("package.json", "{not json") == []


def test_scan_project_skips_ignored_dirs_and_flags_env_file(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "m.py").write_text("os.system('a' + b)\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.js").write_text("eval(a)\n")
    (tmp_path / ".env").write_text("K=1\n")
    (tmp_path / ".env.example").write_text("K=\n")
    (tmp_path / "blob.bin").write_bytes(b"\0\1\2")
    found = d.scan_project(tmp_path)
    assert [(f.file, f.rule) for f in found] == [("app/m.py", "os-system"), (".env", "env-file")]
    assert [f.severity for f in found] == ["high", "medium"]
    assert d.blocking(found) == found[:1]
    text = d.render_security(found, 3)
    assert "FAIL: 1 high" in text and "## Scan" in text and "app/m.py:1" in text
    assert "PASS" in d.render_security([], 0) and "No findings" in d.render_security([], 0)


# ---- quality
def fake_runner(codes):
    calls = []

    def run(argv, cwd, timeout):
        calls.append(argv[0])
        return codes.get(argv[0], 0), f"{argv[0]} output\n"
    run.calls = calls
    return run


def test_quality_tools_run_when_installed_and_skip_otherwise(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    (tmp_path / "b.js").write_text("let y = 1;\n")
    run = fake_runner({"mypy": 1})
    have = {"ruff", "mypy", "node"}
    res = {r.name: r for r in d.run_quality(tmp_path, TestRun(True, 0, command="pytest"), run, lambda n: n if n in have else None)}
    assert (res["ruff"].status, res["mypy"].status, res["node-check"].status) == ("PASS", "FAIL", "PASS")
    assert res["python-syntax"].status == "PASS" and res["pytest"].status == "PASS"
    assert [r.name for r in d.quality_failures(res.values())] == ["mypy"]
    res = {r.name: r for r in d.run_quality(tmp_path, None, run, lambda n: None)}
    assert res["ruff"].status == res["mypy"].status == res["node-check"].status == "SKIPPED"
    assert "ruff is not installed" in res["ruff"].detail and res["pytest"].detail == "no test run recorded"
    text = d.render_quality(list(res.values()))
    assert "## Tools" in text and "## Findings" in text and "SKIPPED" in text


def test_quality_detects_syntax_errors_and_failed_tests_and_timeouts(tmp_path):
    (tmp_path / "bad.py").write_text("def f(:\n")
    (tmp_path / "ok.js").write_text("let a = 1;\n")

    def boom(argv, cwd, timeout):
        raise subprocess.TimeoutExpired(argv, timeout)
    res = {r.name: r for r in d.run_quality(tmp_path, TestRun(False, 1, command="pytest"), boom, lambda n: n)}
    assert res["python-syntax"].status == "FAIL" and "bad.py:1" in res["python-syntax"].output
    assert res["ruff"].status == "FAIL" and "timed out" in res["ruff"].detail
    assert res["pytest"].status == "FAIL"
    assert "FAIL" in d.render_quality(list(res.values())) and "bad.py:1" in d.render_quality(list(res.values()))


def test_quality_with_no_code_skips_everything(tmp_path):
    res = d.run_quality(tmp_path, TestRun(True, None, skipped=True), fake_runner({}), lambda n: n)
    assert {r.status for r in res} == {"SKIPPED"}


# ---- trace matrix
def doc(text):
    return parse_document(text)


FM = "---\nid: {i}\nstage: {s}\nauthor: X\nstatus: final\n---\n"


def docs(tests=True, doc_entry=True, task=True, dropped=False):
    spec = FM.format(i="spec", s="requirements") + (
        "## Requirements\n### REQ-1: Count\npriority: must\nacceptance: a\n"
        f"### REQ-2: Report\npriority: should\nacceptance: b\n{'status: dropped' if dropped else ''}\n")
    design = FM.format(i="design", s="design") + "## Decisions\n### DES-1: Counter\ncovers: [REQ-1]\n### DES-2: Report\ncovers: [REQ-2]\n"
    out = {"spec.md": doc(spec), "design.md": doc(design)}
    if task:
        out["tasks.md"] = doc(FM.format(i="tasks", s="design") + "## Tasks\n### TASK-1: A\nimplements: [DES-1, DES-2]\nreqs: [REQ-1, REQ-2]\n")
    if tests:
        out["tests.md"] = doc(FM.format(i="tests", s="testing") + "## Tests\n### TEST-1: T\nverifies: [REQ-1, REQ-2]\n")
    if doc_entry:
        out["docs.md"] = doc(FM.format(i="docs", s="documentation") + "## Documents\n### DOC-1: U\ndescribes: [DES-1, DES-2]\n")
    return out


def test_complete_matrix_has_no_gaps_and_marks_pass():
    rows = d.build_matrix(docs())
    assert d.unmapped(rows) == [] and d.acceptance_problems(rows, True) == []
    text = d.render_matrix(rows, True)
    assert "| REQ-1 | Count | DES-1 | TASK-1 | TEST-1 | DOC-1 | PASS |" in text and "- none" in text


@pytest.mark.parametrize("kwargs,missing", [({"tests": False}, "TEST"), ({"doc_entry": False}, "DOC"), ({"task": False}, "TASK")])
def test_unmapped_requirement_fails_acceptance_clearly(kwargs, missing):
    rows = d.build_matrix(docs(**kwargs))
    assert d.unmapped(rows) == [f"REQ-1: no {missing}", f"REQ-2: no {missing}"]
    assert d.acceptance_problems(rows, True)[0] == f"REQ-1: no {missing}"
    assert f"UNMAPPED ({missing})" in d.render_matrix(rows, True)


def test_expected_links_follow_configured_stages_and_dropped_reqs_are_ignored():
    assert d.unmapped(d.build_matrix(docs(tests=False, doc_entry=False), expected=("TASK",))) == []
    spec = docs()["spec.md"].text.replace("priority: should", "status: dropped\npriority: should")
    d_ = docs(tests=False)
    d_["spec.md"] = doc(spec)
    assert [r.req for r in d.build_matrix(d_)] == ["REQ-1"]


def test_failed_tests_and_empty_specs_fail_acceptance():
    rows = d.build_matrix(docs())
    assert d.acceptance_problems(rows, False) == ["the last test run failed"]
    assert d.acceptance_problems(rows, False, expect_tests=False) == []
    assert d.acceptance_problems([], True) == ["no requirements were recorded"]
    assert "FAIL" in d.render_matrix(rows, False) and "NOT RUN" in d.render_matrix(rows, None)


def test_delivery_report_sections():
    rows = d.build_matrix(docs())
    text = d.render_delivery("An idea", "r1", rows, "passed", ["python -m app"], ["app.py"], ["none"], "ok", "ok", [])
    for h in ("What was built", "How to run", "Test results", "Known limitations"):
        assert f"## {h}" in text
    assert "ACCEPTED" in text and "Acceptance problems" not in text
    assert "NOT ACCEPTED" in d.render_delivery("i", "r", rows, "t", [], [], [], "q", "s", ["REQ-1: no TEST"])


# ---- scaffolds
def test_scaffold_fills_only_missing_files_for_python(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text('"""pkg."""\n')
    (tmp_path / "pkg" / "core.py").write_text('def run():\n    """Run it."""\n\nclass _Hidden: ...\n')
    (tmp_path / "README.md").write_text("mine\n")
    written = d.scaffold(tmp_path, docs(), "Do things", {"stack": "python-cli", "test_command": "python -m pytest -q"})
    assert "README.md" not in written and (tmp_path / "README.md").read_text() == "mine\n"
    for rel in ("docs/usage.md", "docs/api.md", "docs/architecture.md", "pyproject.toml", "Makefile", "scripts/run.sh",
                ".github/workflows/ci.yml", "CHANGELOG.md", "RELEASE_NOTES.md", "VERSION"):
        assert (tmp_path / rel).exists(), rel
    assert "`def run`" in (tmp_path / "docs/api.md").read_text() and "_Hidden" not in (tmp_path / "docs/api.md").read_text()
    assert "setup-python" in (tmp_path / ".github/workflows/ci.yml").read_text()
    assert "v0.1.0" in (tmp_path / "RELEASE_NOTES.md").read_text()
    assert (tmp_path / "scripts/run.sh").stat().st_mode & 0o111
    assert "- REQ-1: Count" in (tmp_path / "CHANGELOG.md").read_text()
    assert d.scaffold(tmp_path, docs(), "Do things", {}) == []


def test_scaffold_for_node_writes_package_json_and_node_ci(tmp_path):
    (tmp_path / "index.html").write_text("<p>x</p>")
    (tmp_path / "package.json").write_text("{}")
    written = d.scaffold(tmp_path, docs(), "Page", {"stack": "static-web", "test_command": "node --test"})
    assert "package.json" not in written and "pyproject.toml" not in written
    ci = (tmp_path / ".github/workflows/ci.yml").read_text()
    assert "setup-node" in ci and "node --test" in ci
    bare = tmp_path / "other"
    bare.mkdir()
    d.scaffold(bare, docs(), "Page", {"stack": "node"})
    assert '"test": "node --test"' in (bare / "package.json").read_text()


def test_scaffolded_ci_and_run_script_pass_the_security_scan(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    d.scaffold(tmp_path, docs(), "x", {"stack": "python-cli"})
    assert d.blocking(d.scan_project(tmp_path)) == []


# ---- runner integration
def test_stub_run_writes_reports_and_delivery_report(tmp_path):
    runner, _ = make_runner(tmp_path)
    res = runner.run()
    assert res.outcome == "passed", res.report
    ws = tmp_path / "ws"
    reports = ws / ".factory" / "reports"
    for name in ("quality.md", "security.md", "trace-matrix.md", "DELIVERY_REPORT.md"):
        assert (reports / name).exists(), name
    assert "SKIPPED" in (reports / "quality.md").read_text() or "PASS" in (reports / "quality.md").read_text()
    assert "PASS: 0 high" in (reports / "security.md").read_text()
    matrix = (reports / "trace-matrix.md").read_text()
    assert "UNMAPPED" not in matrix and "REQ-3" in matrix
    report = (ws / "DELIVERY_REPORT.md").read_text()
    assert "ACCEPTED" in report and "NOT ACCEPTED" not in report and "## How to run" in report
    for rel in ("RELEASE_NOTES.md", "docs/api.md", "docs/architecture.md", "Makefile", ".github/workflows/ci.yml", "pyproject.toml"):
        assert (ws / rel).exists(), rel


def test_security_gate_fails_the_run_on_a_hardcoded_secret(tmp_path):
    from agent.factory import stub_scripts as ss
    bad = ss.COUNTER_PY + f'\nKEY = "{AWS}"\n'
    runner, _ = make_runner(tmp_path, factory=ss.StubProviderFactory(overrides={
        ("Developer", "TASK-1", 1): ss.script(("textstats/counter.py", bad, "oops"),
                                           ("textstats/__init__.py", '"""textstats."""\n', "init"))}))
    res = runner.run()
    assert res.outcome != "passed"
    assert any("aws-access-key" in w for w in res.warnings), res.warnings
    assert "FAIL" in (tmp_path / "ws" / ".factory" / "reports" / "security.md").read_text()
