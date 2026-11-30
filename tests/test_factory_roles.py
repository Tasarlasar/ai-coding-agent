import pytest

from agent.factory.roles import ROLES, ROLE_NAMES, ScopeContext
from agent.factory.scopes import ScopeChecker, audit_changes, audit_ignored, matches
from agent.tools import build_tools

CTX = ScopeContext("20261201-101500-ab12", ("pkg/a.py", "src/", "tests/evil.py"), "reviews")
R = ".factory/runs/20261201-101500-ab12/"


def scopes(role, ctx=CTX):
    return ROLES[role].scopes(ctx)


def test_ten_roles_exist():
    assert set(ROLE_NAMES) == {"Analyst", "Architect", "Developer", "Tester", "Debugger", "Writer", "Reviewer",
                               "SecurityAuditor", "DevOps", "Integrator"}


@pytest.mark.parametrize("role,path,ok", [
    ("Analyst", R + "spec.md", True), ("Analyst", R + "design.md", False), ("Analyst", "src/a.py", False),
    ("Architect", R + "tasks.md", True), ("Architect", "README.md", False),
    ("Developer", "pkg/a.py", True), ("Developer", "src/deep/x.py", True), ("Developer", "pkg/b.py", False),
    ("Developer", "tests/evil.py", False), ("Developer", ".agent/x", False),
    ("Tester", "tests/test_x.py", True), ("Tester", "tests/sub/test_y.py", True), ("Tester", "src/a.py", False),
    ("Tester", R + "tests.md", True),
    ("Writer", "docs/a.md", True), ("Writer", "README.md", True), ("Writer", "src/a.py", False),
    ("Reviewer", R + "reviews/reviews.md", True), ("Reviewer", R + "reviews/design.md", False),
    ("Debugger", "pkg/a.py", True), ("Debugger", "tests/test_x.py", False),
])
def test_role_write_scope(role, path, ok):
    assert matches(scopes(role), path) is ok


def test_glob_rules():
    assert matches(["a/**"], "a/b/c.py") and not matches(["a/*"], "a/b/c.py")
    assert not matches(["A.py"], "a.py") and matches(["src/"], "src/x/y.py")
    assert not matches(["src/"], "../src/x") and matches(["a/b.py"], "a/./b.py")


def test_scope_checker_message_and_events():
    events = []

    class Bus:
        def publish(self, *a, **k): events.append((a, k))
    chk = ScopeChecker("Tester", ("tests/**",), Bus())
    w = build_tools()["write_file"]
    assert chk(w, "tests/a.py", {}) is None
    assert chk(build_tools()["read_file"], "src/a.py", {}) is None
    err = chk(w, "src/a.py", {})
    assert err.startswith("ERROR: Tester may not write src/a.py; allowed: tests/**")
    assert events and events[0][0][0] == "scope_violation"


def test_audit_changes_cases():
    before = {"src/a.py": "1", "tests/x.py": "1"}
    after = {"src/a.py": "2", "tests/x.py": "1", "src/evil.py": "n", "out.txt": "n", "tests/y.py": "n"}
    res = audit_changes(before, after, lambda p: p.startswith("tests/"), lambda p: p == "out.txt")
    assert res.violations == ["src/a.py", "src/evil.py"] and res.warnings == ["out.txt"]
    res = audit_changes({}, {".factory/x": "1"}, lambda p: False, lambda p: True)
    assert res.violations == [".factory/x"]


def test_audit_ignore_by_products():
    for p in (".pytest_cache/v/x", "pkg/__pycache__/a.pyc", ".coverage", "x.egg-info/PKG", ".git/HEAD"):
        assert audit_ignored(p), p
    assert not audit_ignored("src/a.py")
