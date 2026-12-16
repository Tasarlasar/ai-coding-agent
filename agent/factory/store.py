"""Small run records for activity and reconnects. No generated SDLC artifacts."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from secrets import token_hex

from agent.tools import atomic_write_bytes


def valid_run_id(value: str) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{4}", value))


class RunStore:
    def __init__(self, workspace):
        self.run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + token_hex(2)
        self.path = workspace.root / ".factory" / "runs" / self.run_id
        if workspace.resolve(f".factory/runs/{self.run_id}") != self.path:
            raise ValueError("Run history must be inside the workspace without symlinks.")
        self.path.mkdir(parents=True)

    def save(self, summary: dict) -> None:
        atomic_write_bytes(self.path / "summary.json", json.dumps(summary, ensure_ascii=False).encode())
