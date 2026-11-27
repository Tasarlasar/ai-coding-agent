"""Change-log and run-history readers for the activity viewer."""
from __future__ import annotations

from pathlib import Path

from agent.factory.report import read_changes
from agent.ide import runs
from agent.ide.files import FileError
from agent.workspace import Workspace


def _project_log(path: Path) -> list[dict]:
    out: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines:
        if ln.startswith("#"):
            continue
        parts = [p.strip() for p in ln.split(" | ")]
        if len(parts) < 4:
            continue
        role = task = None
        for extra in parts[4:]:
            if extra.startswith("role="):
                role = extra[5:]
            elif extra.startswith("task="):
                task = extra[5:]
        out.append({"ts": parts[0], "role": role, "task_id": task, "action": parts[1], "path": parts[2],
                    "reason": parts[3], "run_id": None})
    return out


def read_changes_filtered(workspace: Workspace, role: str | None = None, run: str | None = None,
                          limit: int = 200) -> list[dict]:
    """Newest-first change entries from the project log and per-run logs, filtered by role and run."""
    if role is not None and role not in runs.ROLE_NAMES:
        raise FileError(400, "invalid", "unknown role")
    if not 1 <= limit <= 500:
        raise FileError(400, "invalid", "limit must be between 1 and 500")
    entries: list[dict] = []
    if run is not None:
        run_ids = [runs.run_dir(workspace, run).name]
    else:
        run_ids = [r["run_id"] for r in runs.list_runs(workspace)]
        entries += _project_log(workspace.root / ".agent" / "changelog.log")
    for rid in run_ids:
        for e in read_changes(workspace.root / ".factory" / "runs" / rid / "changes"):
            entries.append({**e, "run_id": rid})
    seen = {(e["path"], e["action"], e["reason"]) for e in entries if e["run_id"]}
    entries = [e for e in entries if e["run_id"] or (e["path"], e["action"], e["reason"]) not in seen
               or e["role"] is not None]
    if role is not None:
        entries = [e for e in entries if e["role"] == role]
    entries.sort(key=lambda e: e["ts"], reverse=True)
    return entries[:limit]
