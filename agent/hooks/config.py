"""hooks.json parsing and the global-then-workspace merge.

Merge rule (single rule, design finding 8): concatenate global entries then
workspace entries, then stable-sort the combined list by `priority` (ties
broken by list position — global first). Bad entries are skipped with
warnings; the rest load.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from agent import config as appconfig
from agent.hooks.events import HOOK_EVENTS

log = logging.getLogger(__name__)

HOOK_SCHEMA_VERSION = 1
_ENV_REF_RE = re.compile(r"^\$\{[A-Z_][A-Z0-9_]*\}$")
_ID_RE = re.compile(r"^[a-z0-9_\-]{1,50}$")
_ACTIONS = ("shell", "prompt")


@dataclass(frozen=True)
class HookConfig:
    """One configured hook, fully validated at load time."""
    id: str
    event: str
    match: str = ""            # regex on tool/stage name; "" matches everything
    action: str = "shell"     # "shell" | "prompt"
    command: tuple[str, ...] = ()
    snippet: str = ""          # prompt-action text; shell stdout is prepended when command set
    cwd: str | None = None
    timeout_s: float = 10.0
    env: dict[str, str] = field(default_factory=dict)  # ${VAR} templates, resolved at fire time
    priority: int = 0
    enabled: bool = True
    source: str = "workspace"  # "global" | "workspace"


def _warn(msg: str) -> None:
    log.warning(msg)


def _parse_hook(entry: Any, source: str) -> HookConfig | None:
    if not isinstance(entry, dict):
        _warn(f"hook entry ({source}) must be an object; skipped")
        return None
    hid = entry.get("id")
    if not isinstance(hid, str) or not _ID_RE.match(hid):
        _warn(f"hook id {hid!r} is invalid (must match [a-z0-9_-], max 50 chars); skipped")
        return None
    event = entry.get("event")
    if event not in HOOK_EVENTS:
        _warn(f"hook '{hid}': unknown event {event!r}; skipped")
        return None
    action = entry.get("action", "shell")
    if action not in _ACTIONS:
        _warn(f"hook '{hid}': unknown action {action!r}; skipped")
        return None

    match = entry.get("match", "") or ""
    if not isinstance(match, str):
        _warn(f"hook '{hid}': 'match' must be a string; skipped")
        return None
    if match:
        try:
            re.compile(match)
        except re.error as exc:
            _warn(f"hook '{hid}': 'match' is not a valid regex ({exc}); skipped")
            return None
    from agent.hooks.events import MATCHLESS_EVENTS
    if match and event in MATCHLESS_EVENTS:
        log.info("hook '%s': 'match' is ignored for event '%s'", hid, event)

    command: tuple[str, ...] = ()
    snippet = entry.get("snippet", "") or ""
    raw_cmd = entry.get("command")
    if raw_cmd is not None:
        if not isinstance(raw_cmd, list) or not raw_cmd or not all(isinstance(a, str) and a for a in raw_cmd):
            _warn(f"hook '{hid}': 'command' must be a non-empty list of strings; skipped")
            return None
        first = raw_cmd[0]
        if not (Path(first).is_absolute() or shutil.which(first)):
            _warn(f"hook '{hid}': command '{first}' is not on PATH or not absolute; skipped")
            return None
        command = tuple(raw_cmd)
    if action == "shell" and not command:
        _warn(f"hook '{hid}': a shell hook needs 'command'; skipped")
        return None
    if action == "prompt" and (not isinstance(snippet, str) or not snippet.strip()):
        _warn(f"hook '{hid}': a prompt hook needs non-empty 'snippet'; skipped")
        return None

    timeout = entry.get("timeout_s", 10)
    if not (isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and 1 <= timeout <= 300):
        _warn(f"hook '{hid}': invalid timeout_s; using 10")
        timeout = 10
    priority = entry.get("priority", 0)
    if not (isinstance(priority, int) and not isinstance(priority, bool)):
        _warn(f"hook '{hid}': invalid priority; using 0")
        priority = 0
    enabled = entry.get("enabled", True)
    if not isinstance(enabled, bool):
        _warn(f"hook '{hid}': 'enabled' must be a boolean; skipped")
        return None

    env = entry.get("env", {})
    if not isinstance(env, dict) or not all(
            isinstance(v, str) and (_ENV_REF_RE.match(v) or len(v) <= 31)
            for v in env.values()):
        _warn(f"hook '{hid}': 'env' values must be ${{VAR}} refs or short literals; skipped")
        return None

    cwd = entry.get("cwd")
    if cwd is not None and (not isinstance(cwd, str) or not cwd):
        _warn(f"hook '{hid}': invalid cwd; ignored")
        cwd = None

    return HookConfig(
        id=hid, event=event, match=match, action=action, command=command,
        snippet=snippet, cwd=cwd, timeout_s=float(timeout), env=dict(env),
        priority=priority, enabled=enabled, source=source)


def _read_block(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _warn(f"hooks config {path} unreadable: {exc}; ignored")
        return []
    if not isinstance(data, dict):
        _warn(f"hooks config {path} is not an object; ignored")
        return []
    block = data.get("hooks")
    if block is None:
        return []
    if not isinstance(block, list):
        _warn(f"'hooks' in {path} is not a list; ignored")
        return []
    return block


def load_hooks(workspace: Path) -> list[HookConfig]:
    """Load global then workspace hooks, stable-sorted by priority (global first on ties)."""
    entries: list[tuple[str, dict]] = []
    for source, path in (
        ("global", appconfig.global_dir() / "hooks.json"),
        ("workspace", Path(workspace) / ".agent" / "hooks.json"),
    ):
        entries.extend((source, e) for e in _read_block(path))
    hooks: list[HookConfig] = []
    for source, entry in entries:
        parsed = _parse_hook(entry, source)
        if parsed is not None and parsed.enabled:
            hooks.append(parsed)
    return sorted(hooks, key=lambda h: h.priority)  # stable: global first on ties
