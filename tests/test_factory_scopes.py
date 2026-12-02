import os
import subprocess
import sys

from agent import config
from agent.factory.roles import ROLES, ScopeContext
from agent.factory.scopes import ScopeChecker, audit_changes, audit_ignored
from agent.factory.store import snapshot_hashes
from agent.permissions import PermissionGate
from agent.tools import build_tools
from agent.workspace import Workspace


def gate(tmp_path, perms, scope):
    settings = config.load_settings(tmp_path, {"permissions": perms}).settings
    return PermissionGate(settings, lambda p: "yes", set(), Workspace.validate(str(tmp_path)), scope=scope)


def test_scope_narrows_and_deny_wins(tmp_path):
    chk = ScopeChecker("Tester", ("tests/**",))
    w = build_tools()["write_file"]
    g = gate(tmp_path, {"write": "allow"}, chk)
    assert g.check(w, {"path": "tests/a.py"})[0] is True
    assert "may not write" in g.check(w, {"path": "src/a.py"})[1]
    g = gate(tmp_path, {"write": "deny"}, chk)
    assert g.check(w, {"path": "tests/a.py"})[0] is False


def test_symlink_in_scope_is_judged_by_target(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "src").mkdir()
    os.symlink(tmp_path / "src", tmp_path / "tests" / "link")
    g = gate(tmp_path, {"write": "allow"}, ScopeChecker("Tester", ("tests/**",)))
    assert "may not write src/x.py" in g.check(build_tools()["write_file"], {"path": "tests/link/x.py"})[1]
    outside = tmp_path.parent / "outside_dir"
    outside.mkdir(exist_ok=True)
    os.symlink(outside, tmp_path / "tests" / "out")
    assert "escapes workspace" in g.check(build_tools()["write_file"], {"path": "tests/out/x.py"})[1]


def test_shell_audit_flags_evil_and_allows_overlap(tmp_path):
    (tmp_path / "src").mkdir()
    before = snapshot_hashes(tmp_path, audit_ignored)
    (tmp_path / "src" / "evil.py").write_text("x")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "x.py").write_text("x")
    after = snapshot_hashes(tmp_path, audit_ignored)
    allowed = lambda p: p.startswith("tests/")
    res = audit_changes(before, after, allowed, lambda p: False)
    assert res.violations == ["src/evil.py"]


def test_real_pytest_run_leaves_audit_empty(tmp_path):
    (tmp_path / "test_a.py").write_text("def test_a():\n    assert True\n")
    before = snapshot_hashes(tmp_path, audit_ignored)
    subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=tmp_path, capture_output=True, check=True)
    after = snapshot_hashes(tmp_path, audit_ignored)
    res = audit_changes(before, after, lambda p: False, lambda p: False)
    assert res.violations == [] and res.warnings == []


def test_audit_ignores_macos_and_editor_noise(tmp_path):
    (tmp_path / "src").mkdir()
    before = snapshot_hashes(tmp_path, audit_ignored)
    (tmp_path / ".DS_Store").write_bytes(b"\x00\x00")
    (tmp_path / "src" / "._cache").write_text("x")
    (tmp_path / "Thumbs.db").write_text("x")
    after = snapshot_hashes(tmp_path, audit_ignored)
    res = audit_changes(before, after, lambda p: False, lambda p: False)
    assert res.violations == [] and res.warnings == []
    assert audit_ignored(".DS_Store") and audit_ignored("src/._foo") and audit_ignored("Thumbs.db")
