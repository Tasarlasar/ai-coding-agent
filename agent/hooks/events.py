"""Hook event definitions and payload builders.

Every hook event and the exact payload shape live here so the runner and
all wiring sites share one definition.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from typing import Any

from agent import secrets

#: The complete set of hook events (design Part 3).
HOOK_EVENTS = (
    "session_start",
    "task_start",
    "task_end",
    "pre_tool_use",
    "post_tool_use",
    "pre_factory_stage",
    "post_factory_stage",
    "on_permission_decision",
    "on_error",
)

#: Events with no tool or stage name: `match` is accepted but inert on them.
MATCHLESS_EVENTS = frozenset({
    "session_start", "task_start", "task_end", "on_permission_decision", "on_error",
})

#: Events fired before an action: fail-CLOSED (a broken guard stops the action).
PRE_EVENTS = frozenset({"pre_tool_use", "pre_factory_stage"})

PREVIEW_CHARS = 200


def scrub_preview(value: Any) -> str:
    """A 200-char, secret-scrubbed preview of any value for hook payloads."""
    try:
        text = value if isinstance(value, str) else json.dumps(value, default=str)
    except Exception:  # noqa: BLE001 — previews must never fail a hook
        text = str(value)
    text = secrets.scrub(text[:PREVIEW_CHARS], secrets.secret_values(os.environ))
    return text


def build_payload(session_id: str, event: str, *, tool: str = "", stage: str = "",
                  args: Mapping | None = None, result: str | None = None,
                  workspace: str = "", run_id: str = "",
                  decision: str | None = None, key: str = "",
                  server: str | None = None,
                  error: str | None = None, extra: Mapping | None = None) -> dict:
    """The JSON payload delivered to shell hooks on stdin (and to prompt context)."""
    payload: dict[str, Any] = {
        "session_id": session_id,
        "event": event,
        "workspace": workspace,
    }
    if tool:
        payload["tool"] = tool
    if stage:
        payload["stage"] = stage
    if run_id:
        payload["run_id"] = run_id
    if args is not None:
        payload["args_preview"] = scrub_preview(dict(args))
    if result is not None:
        payload["result_preview"] = scrub_preview(result)
    if decision is not None:
        payload["decision"] = decision
    if key:
        payload["key"] = key
    if server is not None:
        payload["server"] = server
    if error is not None:
        payload["error"] = scrub_preview(error)
    if extra:
        for name, value in extra.items():
            payload.setdefault(name, value)
    return payload


def matches(pattern: str, name: str) -> bool:
    """Compiled-regex match against a tool or stage name; empty matches everything."""
    if not pattern:
        return True
    try:
        return re.search(pattern, name or "") is not None
    except re.error:
        return False
