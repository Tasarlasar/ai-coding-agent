"""Raw MCP server configuration: loading, validation, and the workspace state file.

`mcp_servers` blocks never flow through `load_settings`/`_clean` (which strip
unknown keys); this module reads the raw JSON files itself, reusing
`agent.config._read_json` so corrupt-file warnings behave identically.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent import config as appconfig

log = logging.getLogger(__name__)

_NAME_RE = re.compile(r"^[a-z0-9_\-]{1,50}$")
_ENV_REF_RE = re.compile(r"^\$\{[A-Z_][A-Z0-9_]*\}$")
_ENV_VAR_RE = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}")
_CRED_TOKEN_RE = re.compile(r"^[A-Za-z0-9+/=_\-]{32,}$")

_ALLOWED_KEYS = {
    "transport", "command", "env", "cwd", "url", "headers", "enabled",
    "connect_timeout_s", "call_timeout_s", "max_calls_per_minute",
    "tool_allow", "tool_deny",
}
_TRANSPORTS = ("stdio", "http")


@dataclass(frozen=True)
class MCPServerConfig:
    """One configured MCP server, fully validated at load time."""
    name: str
    transport: str                      # "stdio" | "http"
    command: tuple[str, ...]            # stdio only: the FULL argument list, no shell
    env: dict[str, str]                 # ${...} templates, resolved at connect time
    cwd: str | None
    url: str | None                     # http only
    headers: dict[str, str]             # http only: ${...} templates
    enabled: bool
    connect_timeout_s: float
    call_timeout_s: float
    max_calls_per_minute: int           # 0 = unlimited
    tool_allow: frozenset[str]          # raw server-side tool names; empty = allow all
    tool_deny: frozenset[str]           # raw server-side tool names; always denied


def resolve_env_value(value: str, env: Mapping[str, str]) -> str | None:
    """Resolve a `${VAR}` template against env; return None when the var is missing.

    A value that is not a `${VAR}` reference is returned unchanged (it already
    passed the value rule at load time).
    """
    m = _ENV_VAR_RE.match(value) if value.startswith("${") else None
    if m is None:
        return value
    return env.get(m.group(1))


def _valid_short_value(v: Any) -> bool:
    """Value rule: a `${VAR}` reference or a literal of at most 31 characters."""
    return isinstance(v, str) and (bool(_ENV_REF_RE.match(v)) or len(v) <= 31)


def _credential_token(s: str) -> bool:
    """Backstop for command/cwd strings: a bare high-entropy run of >= 32 chars.

    Path-like values (containing "/") and package IDs (starting with "@") are
    legal and never flagged.
    """
    return bool(_CRED_TOKEN_RE.match(s)) and "/" not in s and not s.startswith("@")


def _valid_url(u: Any) -> bool:
    if not isinstance(u, str):
        return False
    parsed = urllib.parse.urlparse(u)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _warn(msg: str) -> None:
    log.warning(msg)


def _parse_str_list(raw: Any, what: str) -> list[str]:
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if isinstance(item, str) and 0 < len(item) <= 100:
            out.append(item)
        else:
            _warn(f"mcp: invalid {what} entry {item!r}; skipped")
    return out


def _parse_server(name_raw: Any, entry: Any) -> MCPServerConfig | None:
    """Validate one raw mcp_servers entry; None (with a warning) when it is rejected."""
    if not isinstance(name_raw, str) or not _NAME_RE.match(name_raw):
        _warn(f"mcp server name '{name_raw}' is invalid (must match [a-z0-9_-], max 50 chars); skipped")
        return None
    name = name_raw
    if not isinstance(entry, dict):
        _warn(f"mcp server '{name}': entry must be an object; skipped")
        return None
    if "permission_category" in entry:
        _warn(f"mcp server '{name}': unknown key 'permission_category' (category is always 'mcp'); skipped")
        return None
    for key in entry:
        if key not in _ALLOWED_KEYS:
            _warn(f"mcp server '{name}': unknown key '{key}' ignored")

    transport = entry.get("transport", "stdio")
    if transport not in _TRANSPORTS:
        _warn(f"mcp server '{name}': unknown transport {transport!r}; skipped")
        return None

    enabled = entry.get("enabled", True)
    if not isinstance(enabled, bool):
        _warn(f"mcp server '{name}': 'enabled' must be a boolean; skipped")
        return None

    def _timeout(key: str) -> float:
        v = entry.get(key, 30)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 1 <= v <= 300:
            return float(v)
        _warn(f"mcp server '{name}': invalid {key}; using 30")
        return 30.0

    rate = entry.get("max_calls_per_minute", 60)
    if not (isinstance(rate, int) and not isinstance(rate, bool) and 0 <= rate <= 600):
        _warn(f"mcp server '{name}': invalid max_calls_per_minute; using 60")
        rate = 60

    env_map = entry.get("env", {})
    if not isinstance(env_map, dict):
        _warn(f"mcp server '{name}': 'env' must be an object; skipped")
        return None
    for k, v in env_map.items():
        if not _valid_short_value(v):
            _warn(f"mcp server '{name}': env value for '{k}' is neither a ${{VAR}} reference "
                  f"nor a <=31-char literal; skipped")
            return None

    headers = entry.get("headers", {})
    if not isinstance(headers, dict):
        _warn(f"mcp server '{name}': 'headers' must be an object; skipped")
        return None
    for k, v in headers.items():
        if not _valid_short_value(v):
            _warn(f"mcp server '{name}': header value for '{k}' is neither a ${{VAR}} reference "
                  f"nor a <=31-char literal; skipped")
            return None

    command: tuple[str, ...] = ()
    url: str | None = None
    cwd: str | None = entry.get("cwd")
    if cwd is not None and (not isinstance(cwd, str) or not cwd or _credential_token(cwd)):
        _warn(f"mcp server '{name}': invalid cwd; skipped")
        return None

    if transport == "stdio":
        raw_cmd = entry.get("command")
        if not isinstance(raw_cmd, list) or not raw_cmd or not all(isinstance(a, str) and a for a in raw_cmd):
            _warn(f"mcp server '{name}': 'command' must be a non-empty list of strings; skipped")
            return None
        for a in raw_cmd:
            if _credential_token(a):
                _warn(f"mcp server '{name}': command element looks like a credential token; skipped")
                return None
        if entry.get("url") is not None:
            _warn(f"mcp server '{name}': 'url' is not valid for stdio transport; skipped")
            return None
        command = tuple(raw_cmd)
        first = command[0]
        if not (Path(first).is_absolute() or shutil.which(first)):
            _warn(f"mcp server '{name}': command '{first}' is not on PATH or not absolute; server disabled")
            enabled = False
    else:
        url = entry.get("url")
        if not _valid_url(url):
            _warn(f"mcp server '{name}': 'url' must be a valid http(s) URL; skipped")
            return None
        if entry.get("command") is not None:
            _warn(f"mcp server '{name}': 'command' is not valid for http transport; skipped")
            return None

    return MCPServerConfig(
        name=name,
        transport=transport,
        command=command,
        env=dict(env_map),
        cwd=cwd,
        url=url,
        headers=dict(headers),
        enabled=enabled,
        connect_timeout_s=_timeout("connect_timeout_s"),
        call_timeout_s=_timeout("call_timeout_s"),
        max_calls_per_minute=rate,
        tool_allow=frozenset(_parse_str_list(entry.get("tool_allow", []), "tool_allow")),
        tool_deny=frozenset(_parse_str_list(entry.get("tool_deny", []), "tool_deny")),
    )


def set_mcp_enabled(workspace: Path, name: str, enabled: bool) -> dict | None:
    """Flip one workspace mcp_servers entry's `enabled` flag in the raw file.

    Returns the updated entry, or None when the server is not configured.
    """
    path = appconfig.workspace_config_path(workspace)
    data, warns = appconfig._read_json(path)
    for w in warns:
        _warn(w)
    servers = (data or {}).get("mcp_servers")
    if not isinstance(servers, dict) or name not in servers or not isinstance(servers[name], dict):
        return None
    entry = dict(servers[name])
    entry["enabled"] = bool(enabled)
    save_mcp_server(workspace, name, entry)
    return entry


def load_mcp_configs(workspace: Path, env: Mapping[str, str] | None = None) -> list[MCPServerConfig]:
    """Load and merge mcp_servers from the global and workspace raw config files.

    Workspace entries override global ones by server name (the workspace entry
    wins entirely, not field-by-field). The number of returned servers is
    capped by the `mcp_max_servers` setting (default 20).
    """
    if env is None:
        env = os.environ
    merged: dict[str, Any] = {}
    for path in (appconfig.global_config_path(), appconfig.workspace_config_path(workspace)):
        data, warns = appconfig._read_json(path)
        for w in warns:
            _warn(w)
        if not data:
            continue
        block = data.get("mcp_servers")
        if block is None:
            continue
        if not isinstance(block, dict):
            _warn(f"mcp_servers in {path} is not an object; ignored")
            continue
        for name, entry in block.items():
            merged[name] = entry

    max_servers = appconfig.load_settings(workspace).settings.mcp_max_servers
    out: list[MCPServerConfig] = []
    for name, entry in merged.items():
        cfg = _parse_server(name, entry)
        if cfg is None:
            continue
        if len(out) >= max_servers:
            _warn(f"mcp server '{name}': mcp_max_servers={max_servers} reached; skipped")
            continue
        # Early visibility for ${VAR} references that will not resolve at
        # connect time (the server is then skipped there, recoverably).
        for v in (*cfg.env.values(), *cfg.headers.values()):
            m = _ENV_VAR_RE.match(v)
            if m and m.group(1) not in env:
                _warn(f"mcp server '{cfg.name}': env var '{m.group(1)}' is not set; "
                      f"the server will be skipped at connect time")
        out.append(cfg)
    return out


# ---- workspace state (mcp_confirmed) ----------------------------------------

def _state_path(workspace: Path) -> Path:
    return Path(workspace) / ".agent" / "state.json"


def load_mcp_confirmed(workspace: Path) -> list[str]:
    """Return the workspace's confirmed MCP server names (missing file -> [])."""
    data, warns = appconfig._read_json(_state_path(workspace))
    for w in warns:
        _warn(w)
    if not data:
        return []
    names = data.get("mcp_confirmed")
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        _warn("state.json: 'mcp_confirmed' is not a list of names; treated as empty")
        return []
    return list(names)


def record_mcp_confirmed(workspace: Path, name: str) -> None:
    """Record a confirmed MCP server name in the workspace state file (atomic)."""
    path = _state_path(workspace)
    data, warns = appconfig._read_json(path)
    for w in warns:
        _warn(w)
    data = dict(data) if data else {}
    names = data.get("mcp_confirmed")
    names = list(names) if isinstance(names, list) and all(isinstance(n, str) for n in names) else []
    if name not in names:
        names.append(name)
    data["mcp_confirmed"] = names
    data.setdefault("version", 1)
    appconfig._atomic_write(path, json.dumps(data, indent=2) + "\n")


def save_mcp_server(workspace: Path, name: str, entry: dict | None) -> None:
    """Set (entry) or remove (None) one mcp_servers entry in the workspace config."""
    from agent.hooks.runner import writing_config
    with writing_config():
        path = appconfig.workspace_config_path(workspace)
        data, warns = appconfig._read_json(path)
        if warns:
            raise appconfig.ConfigError(f"refusing to overwrite {path}: file is corrupt; fix or delete it")
        data = dict(data) if data else {}
        servers = data.get("mcp_servers")
        servers = dict(servers) if isinstance(servers, dict) else {}
        if entry is None:
            servers.pop(name, None)
        else:
            servers[name] = entry
        if servers:
            data["mcp_servers"] = servers
        else:
            data.pop("mcp_servers", None)
        data.setdefault("version", 1)
        appconfig._atomic_write(path, json.dumps(data, indent=2) + "\n")
