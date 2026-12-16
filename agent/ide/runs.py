"""Read-only access to factory runs on disk: list, snapshot and artifacts. Run ids are validated first."""
from __future__ import annotations

import json
import re
from pathlib import Path

from agent.factory.store import valid_run_id
from agent.ide.files import FileError
from agent.workspace import PathEscapeError, Workspace

_ARTIFACT = re.compile(r"^(?:[a-z][a-z0-9-]*|(?:reviews|handoffs|history)/[a-z0-9._-]+)\.md$")
ROLE_NAMES = ("primary", "coder", "reviewer", "explorer", "Analyst", "Architect", "Developer", "Tester", "Debugger", "Writer", "Reviewer")


def check_run_id(run_id: object) -> str:
    """Return a valid run id or raise FileError 400 `invalid_run`."""
    if not isinstance(run_id, str) or not valid_run_id(run_id):
        raise FileError(400, "invalid_run", "invalid run id")
    return run_id


def run_dir(workspace: Workspace, run_id: object) -> Path:
    """Directory of a validated run, resolved through the workspace path checks."""
    rid = check_run_id(run_id)
    try:
        path = workspace.resolve(f".factory/runs/{rid}")
    except PathEscapeError:
        raise FileError(403, "path_escape", "path is outside the workspace") from None
    if path != workspace.root / ".factory" / "runs" / rid or not path.is_dir():
        raise FileError(404, "not_found", "no such run")
    return path


def _summary(path: Path) -> dict | None:
    if (path / "summary.json").is_symlink():
        return None
    try:
        data = json.loads((path / "summary.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def list_runs(workspace: Workspace) -> list[dict]:
    """Runs found under .factory/runs, newest first."""
    base = workspace.root / ".factory" / "runs"
    out: list[dict] = []
    if base.resolve() != base:
        return out
    try:
        names = sorted((p.name for p in base.iterdir() if p.is_dir() and not p.is_symlink() and valid_run_id(p.name)), reverse=True)
    except OSError:
        return out
    for name in names:
        summary = _summary(base / name) or {}
        out.append({"run_id": name, "state": summary.get("outcome") or "unknown",
                    "started": summary.get("started"), "idea": summary.get("idea", ""),
                    "wall_seconds": summary.get("wall_seconds"),
                    "calls": summary.get("calls")})
    return out


def snapshot_from_disk(workspace: Workspace, run_id: object) -> dict:
    """The saved trace reflects tools actually used."""
    path = run_dir(workspace, run_id)
    summary = _summary(path) or {}
    return {"run_id": path.name, "state": summary.get("outcome", "unknown"),
            "trace": summary.get("trace", []), "answer": summary.get("answer", ""),
            "mode": summary.get("mode"), "metrics": summary, "live": False}


def read_artifact(workspace: Workspace, run_id: object, name: object) -> dict:
    """Return one Markdown file of a run. The name must match the allow-list and exist in the run listing."""
    path = run_dir(workspace, run_id)
    if not isinstance(name, str) or ".." in name or not _ARTIFACT.match(name):
        raise FileError(400, "invalid_path", "invalid artifact name")
    known = {p.relative_to(path).as_posix() for p in path.rglob("*.md") if p.is_file() and not p.is_symlink()}
    if name not in known:
        raise FileError(404, "not_found", "no such artifact")
    try:
        text = (path / name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise FileError(404, "not_found", "no such artifact") from None
    return {"name": name, "content": text[:400_000]}


def list_artifacts(workspace: Workspace, run_id: object) -> list[str]:
    """Markdown artifact names of a run (excluding per-node change logs)."""
    path = run_dir(workspace, run_id)
    return sorted(p.relative_to(path).as_posix() for p in path.rglob("*.md")
                  if p.is_file() and not p.is_symlink() and _ARTIFACT.match(p.relative_to(path).as_posix()))
