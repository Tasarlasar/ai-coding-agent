"""Final run report rendered for the CLI and the IDE."""
from __future__ import annotations


def read_changes(change_dir) -> list[dict]:
    """Parse every per-node change log into role/task/action/path/reason records."""
    out: list[dict] = []
    try:
        files = sorted(change_dir.glob("*.log"))
    except OSError:
        return out
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for ln in lines:
            if ln.startswith("#"):
                continue
            parts = [p.strip() for p in ln.split(" | ")]
            if len(parts) >= 6 and parts[4].startswith("role="):
                out.append({"ts": parts[0], "role": parts[4][5:], "task_id": parts[5][5:], "action": parts[1],
                            "path": parts[2], "reason": parts[3]})
    out.sort(key=lambda c: c.get("ts", ""))
    return out
