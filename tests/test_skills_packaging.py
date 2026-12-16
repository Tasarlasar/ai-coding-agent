"""msh-011: builtin skills load from the shipped package, and the wheel carries them."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import venv
from pathlib import Path

import pytest

from agent.skills import SkillRegistry

EXPECTED = ("code-review", "debug-loop-discipline", "docs-update", "git-commit-hygiene",
            "write-tests")


def test_builtin_skills_present():
    import agent.skills.loader as loader
    registry = SkillRegistry(Path("/tmp") if not Path("/tmp").exists() else Path("/tmp"))
    names = {s.name for s in registry.all()}
    assert set(EXPECTED) <= names
    for s in registry.all():
        if s.name in EXPECTED:
            assert s.source == "builtin"
            assert s.when_to_use and s.description and s.body.strip()


def test_builtin_skills_pass_validator():
    import agent.skills.loader as loader
    from agent.skills.validator import validate_skill
    for skill in loader.load_skills(Path("/tmp")):
        if skill.name in EXPECTED:
            assert validate_skill(skill) is None, skill.name


def test_builtin_dir_layout():
    base = Path(__file__).resolve().parent.parent / "agent" / "skills_builtin"
    for name in EXPECTED:
        d = base / name
        assert (d / "__init__.py").is_file(), name
        assert (d / "SKILL.md").is_file(), name


def _build_wheel(tmp_path: Path) -> Path:
    repo = Path(__file__).resolve().parent.parent
    # Build from current source only. A pre-existing build/lib can contain deleted modules.
    source = tmp_path / "source"
    shutil.copytree(repo / "agent", source / "agent", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        if (repo / name).is_file():
            shutil.copy2(repo / name, source / name)
    out = tmp_path / "dist"
    out.mkdir()
    # the build needs setuptools in the running interpreter (a bare venv has none)
    proc = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "setuptools"],
                          capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        pytest.fail(f"setuptools install failed:\n{proc.stdout}\n{proc.stderr}")
    proc = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
         "-w", str(out), str(source)],
        capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        pytest.fail(f"wheel build failed:\n{proc.stdout}\n{proc.stderr}")
    wheels = list(out.glob("*.whl"))
    assert len(wheels) == 1
    return wheels[0]


def test_wheel_contains_msh_packages(tmp_path):
    import zipfile
    wheel = _build_wheel(tmp_path)
    names = set(zipfile.ZipFile(wheel).namelist())
    assert "agent/factory/scheduler.py" not in names
    assert "agent/factory/graph.py" not in names
    for required in (
        "agent/factory/runner.py",
        "agent/factory/knowledge.py",
        "agent/factory/memory.py",
        "agent/providers/ollama.py",
        "agent/mcp/__init__.py",
        "agent/skills/__init__.py",
        "agent/hooks/__init__.py",
        "agent/skills_builtin/write-tests/__init__.py",
        "agent/skills_builtin/write-tests/SKILL.md",
        "agent/skills_builtin/git-commit-hygiene/SKILL.md",
        "agent/skills_builtin/code-review/SKILL.md",
        "agent/skills_builtin/debug-loop-discipline/SKILL.md",
        "agent/skills_builtin/docs-update/SKILL.md",
    ):
        assert required in names, f"missing from wheel: {required}"


def test_wheel_imports_in_fresh_venv(tmp_path):
    wheel = _build_wheel(tmp_path)
    vdir = tmp_path / "venv"
    venv.create(vdir, with_pip=False)
    py = vdir / "bin" / "python"
    proc = subprocess.run(
        [str(py), "-c",
         "import sys; sys.path.insert(0, %r); "
         "import agent, agent.skills_builtin, agent.mcp, agent.skills, agent.hooks; "
         "print('ok')" % str(wheel)],
        capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert "ok" in proc.stdout
