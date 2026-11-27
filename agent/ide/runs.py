"""Read-only access to factory runs on disk: list, snapshot and artifacts. Run ids are validated first."""
from __future__ import annotations

import json
import re
from pathlib import Path

from agent.factory.config import load_factory_settings
from agent.factory.graph import build_static_nodes, expand_tasks
from agent.factory.store import RunStore, valid_run_id
from agent.ide.files import FileError
from agent.workspace import PathEscapeError, Workspace

_ARTIFACT = re.compile(r"^(?:[a-z][a-z0-9-]*|(?:reviews|handoffs|history)/[a-z0-9._-]+)\.md$")
ROLE_NAMES = ("Analyst", "Architect", "Developer", "Tester", "Debugger", "Writer", "Reviewer")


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
    if not path.is_dir():
        raise FileError(404, "not_found", "no such run")
    return path


def _summary(path: Path) -> dict | None:
    try:
        data = json.loads((path / "summary.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def list_runs(workspace: Workspace) -> list[dict]:
    """Runs found under .factory/runs, newest first."""
    base = workspace.root / ".factory" / "runs"
    out: list[dict] = []
    try:
        names = sorted((p.name for p in base.iterdir() if p.is_dir() and valid_run_id(p.name)), reverse=True)
    except OSError:
        return out
    for name in names:
        status = RunStore(workspace.root, name).read_status()
        summary = _summary(base / name) or {}
        out.append({"run_id": name, "state": summary.get("outcome") or status.get("state", "unknown"),
                    "started": status.get("started"), "idea": summary.get("idea", ""),
                    "wall_seconds": summary.get("wall_seconds"),
                    "debug_rounds": (summary.get("debug") or {}).get("rounds")})
    return out


def snapshot_from_disk(workspace: Workspace, run_id: object) -> dict:
    """Graph, debug counter, pending checkpoint and metrics reconstructed from status.md and summary.json."""
    path = run_dir(workspace, run_id)
    rid = path.name
    store = RunStore(workspace.root, rid)
    status = store.read_status()
    fs, _ = load_factory_settings(workspace.root)
    rows = {r[0]: r for r in status.get("_rows", []) if len(r) >= 7}
    nodes = build_static_nodes(fs.stages)
    tasks_doc = store.parse("tasks.md")
    if tasks_doc is not None and "coding" in fs.stages:
        nodes += expand_tasks([e for e in tasks_doc.entries if e.type == "TASK"], fs.stages)
    graph = []
    for n in sorted(nodes, key=lambda x: x.order):
        row = rows.get(n.id)
        graph.append({"id": n.id, "stage": n.stage, "role": n.role, "kind": n.kind, "deps": list(n.deps),
                      "owns": sorted(n.owns), "status": row[3] if row else "pending", "order": n.order})
    summary = _summary(path)
    debug_rounds = status.get("debug_rounds", 0)
    return {"run_id": rid, "state": (summary or {}).get("outcome") or status.get("state", "unknown"),
            "nodes": graph, "stages": list(fs.stages),
            "debug": {"round": int(debug_rounds) if str(debug_rounds).isdigit() else 0, "max": fs.debug_max_rounds},
            "pending_checkpoints": [], "metrics": summary, "live": False}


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
