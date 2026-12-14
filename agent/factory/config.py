"""Factory settings and per-role model resolution. JSON inside the existing config files."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping

from agent import config as base_config
from agent.config import ConfigError, Settings
from agent.factory.roles import ROLE_NAMES, ROLES

CLASSIC_STAGES = ("requirements", "design", "coding", "testing", "debugging", "documentation")
DEFAULT_STAGES = CLASSIC_STAGES + ("quality", "security", "release", "acceptance")
# a stage may only appear after these stages when they are configured at all
PREREQS = {"design": ("requirements",), "coding": ("design",), "testing": ("design",),
           "debugging": ("coding", "testing"), "documentation": ("design",),
           "quality": ("coding", "debugging"), "security": ("coding", "debugging"),
           "release": ("design", "documentation", "quality", "security"),
           "acceptance": ("requirements", "testing", "release")}
# stages that cannot run without another stage being configured
REQUIRES = {"quality": "coding", "security": "coding"}
NEEDS_DESIGN = ("coding", "testing", "documentation", "quality", "security", "release")
DEFAULT_PREFIXES = (("python", "-m", "pytest"), ("python3", "-m", "pytest"), ("pytest",),
                    ("python", "-m", "unittest"), ("python3", "-m", "unittest"), ("npm", "test"))
WORKSPACE_ALLOWED = ("concurrency", "max_corrections", "max_revisions", "debug_max_rounds", "checkpoints", "roles")
_BAD_CMD_CHARS = set(";&|<>$`()\n\r\0")
_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def validate_stages(stages: Any) -> str | None:
    """Return a problem description when the stage order is invalid, else None."""
    if not isinstance(stages, (list, tuple)) or not stages:
        return "stages must be a non-empty list"
    names = list(stages)
    if any(s not in DEFAULT_STAGES for s in names):
        return "unknown stage name"
    if len(set(names)) != len(names):
        return "duplicate stage"
    if names[0] != "requirements":
        return "requirements must come first"
    if "design" not in names and any(s in names for s in NEEDS_DESIGN):
        return "design is required before " + ", ".join(NEEDS_DESIGN)
    for stage, needed in REQUIRES.items():
        if stage in names and needed not in names:
            return f"{stage} requires {needed}"
    for i, s in enumerate(names):
        for pre in PREREQS.get(s, ()):
            if pre in names and names.index(pre) > i:
                return f"{s} must come after {pre}"
    return None


def command_problem(cmd: str, prefixes) -> str | None:
    """Validate an untrusted test command (DES-15 rules 1-2). Returns a reason or None."""
    if not isinstance(cmd, str) or not cmd.strip():
        return "empty"
    if len(cmd) > 300:
        return "longer than 300 characters"
    if any(c in _BAD_CMD_CHARS for c in cmd):
        return "contains a shell metacharacter"
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return "cannot be parsed"
    for pre in prefixes:
        if tokens[:len(pre)] == list(pre):
            return None
    return "does not start with an allowed test command"


def default_test_command() -> str:
    """The command used when none is configured: the running interpreter's pytest."""
    return f"{shlex.quote(sys.executable)} -m pytest -q"


def resolve_test_command(front_value: str | None, prefixes) -> tuple[str, list[str]]:
    """Pick the test command from an untrusted value; returns (command, warnings)."""
    if not front_value:
        return default_test_command(), []
    problem = command_problem(front_value, prefixes)
    if problem:
        return default_test_command(), [f"bad_test_command: {problem}; using the default"]
    tokens = shlex.split(front_value)
    if tokens[0] in ("python", "python3"):
        tokens[0] = sys.executable
    return shlex.join(tokens), []


@dataclass(frozen=True)
class FactorySettings:
    """Effective factory settings after validation."""
    stages: tuple = DEFAULT_STAGES
    concurrency: int = 3
    max_corrections: int = 2
    max_revisions: int = 2
    debug_max_rounds: int = 5
    token_budget: int | None = None
    max_tasks: int = 30
    fail_fast: bool = False
    checkpoints: Mapping = field(default_factory=lambda: {"requirements": True, "design": True})
    pause_on_unknown: Mapping = field(default_factory=dict)
    test_command: str | None = None
    test_command_prefixes: tuple = DEFAULT_PREFIXES
    git_commits: bool = False
    snapshot_max_files: int = 20000
    snapshot_max_seconds: float = 10.0
    slice_max_chars: int = 12000
    debug_output_chars: int = 4000
    backoff_retries: int = 5
    min_call_interval_s: float = 0.0
    backoff_base_s: float = 2.0
    backoff_max_s: float = 30.0
    roles: Mapping = field(default_factory=dict)

    def checkpoint_enabled(self, stage: str) -> bool:
        """True when the human must approve after this stage."""
        return bool(self.checkpoints.get(stage, False))

    def settings_hash(self) -> str:
        """SHA-256 of the effective settings, for the resume warning."""
        data = json.dumps(self.__dict__, sort_keys=True, default=str)
        return hashlib.sha256(data.encode()).hexdigest()[:16]


def _int(v: Any, lo: int, hi: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _num(v: Any, lo: float, hi: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi


def _roles_ok(v: Any) -> bool:
    if not isinstance(v, dict):
        return False
    for name, entry in v.items():
        if name not in ROLE_NAMES or not isinstance(entry, dict):
            return False
        if "model" in entry and not (isinstance(entry["model"], str) and entry["model"].strip()):
            return False
        if "api_base" in entry and not (entry["api_base"] is None or isinstance(entry["api_base"], str)):
            return False
        if "api_key_env" in entry and not (isinstance(entry["api_key_env"], str) and _ENV_RE.match(entry["api_key_env"])):
            return False
        if "max_steps" in entry and not _int(entry["max_steps"], 1, 200):
            return False
        if "token_budget" in entry and not _int(entry["token_budget"], 1000, 5_000_000):
            return False
        if "mcp_tools" in entry and not (isinstance(entry["mcp_tools"], list)
                                         and all(isinstance(t, str) and re.fullmatch(r"mcp_[a-z0-9_]+", t)
                                                 for t in entry["mcp_tools"])):
            return False
        if "skills" in entry and not (isinstance(entry["skills"], list)
                                     and all(isinstance(s, str) and re.fullmatch(r"[a-z0-9_-]{1,50}", s)
                                             for s in entry["skills"])):
            return False
    return True


def _checkpoints_ok(v: Any) -> bool:
    return isinstance(v, dict) and all(k in DEFAULT_STAGES and isinstance(x, bool) for k, x in v.items())


CHECKS = {
    "concurrency": lambda v: _int(v, 1, 8),
    "max_corrections": lambda v: _int(v, 0, 5),
    "max_revisions": lambda v: _int(v, 0, 5),
    "debug_max_rounds": lambda v: _int(v, 1, 20),
    "token_budget": lambda v: _int(v, 1000, 5_000_000),
    "max_tasks": lambda v: _int(v, 1, 100),
    "fail_fast": lambda v: isinstance(v, bool),
    "git_commits": lambda v: isinstance(v, bool),
    "snapshot_max_files": lambda v: _int(v, 100, 1_000_000),
    "snapshot_max_seconds": lambda v: _num(v, 1, 300),
    "min_call_interval_s": lambda v: _num(v, 0, 30),
    "slice_max_chars": lambda v: _int(v, 1000, 200000),
    "debug_output_chars": lambda v: _int(v, 200, 100000),
    "checkpoints": _checkpoints_ok,
    "pause_on_unknown": _checkpoints_ok,
    "roles": _roles_ok,
}


def workspace_factory_path(workspace: Path) -> Path:
    """Path of the restricted workspace-level factory config."""
    return workspace / ".agent" / "factory.json"


def _clean(data: dict, scope: str, path: Path, warnings: list[str]) -> dict:
    out: dict[str, Any] = {}
    for key, value in data.items():
        if scope == "workspace" and key not in WORKSPACE_ALLOWED:
            warnings.append(f"workspace factory config key '{key}' is not allowed (global only)")
            continue
        if key == "stages":
            problem = validate_stages(value)
            if problem:
                warnings.append(f"factory config {path}: invalid value for 'stages' ({problem}); ignored")
                continue
            out[key] = tuple(value)
        elif key == "test_command":
            if value is None or not command_problem(value, DEFAULT_PREFIXES):
                out[key] = value
            else:
                warnings.append(f"factory config {path}: invalid value for 'test_command'; ignored")
        elif key == "test_command_prefixes":
            ok = isinstance(value, list) and value and all(
                isinstance(p, list) and p and all(isinstance(t, str) for t in p) for p in value)
            if ok:
                out[key] = tuple(tuple(p) for p in value)
            else:
                warnings.append(f"factory config {path}: invalid value for '{key}'; ignored")
        elif key == "backoff":
            ok = (isinstance(value, dict) and _int(value.get("retries", 5), 0, 6)
                  and _num(value.get("base_s", 2), 0.1, 30) and _num(value.get("max_s", 30), 1, 300)
                  and value.get("max_s", 30) >= value.get("base_s", 2))
            if ok:
                out["backoff_retries"] = value.get("retries", 5)
                out["backoff_base_s"] = float(value.get("base_s", 2))
                out["backoff_max_s"] = float(value.get("max_s", 30))
            else:
                warnings.append(f"factory config {path}: invalid value for 'backoff'; ignored")
        elif key in CHECKS:
            if CHECKS[key](value):
                out[key] = value
            else:
                warnings.append(f"factory config {path}: invalid value for '{key}'; ignored")
        else:
            warnings.append(f"factory config {path}: unknown key '{key}'; ignored")
    return out


def load_factory_settings(workspace: Path | None, overrides: Mapping[str, Any] | None = None) -> tuple[FactorySettings, list[str]]:
    """Merge defaults, global `factory` object, workspace factory.json and flag overrides."""
    warnings: list[str] = []
    gpath = base_config.global_config_path()
    gdata, w = base_config._read_json(gpath)
    warnings += w
    g_raw = (gdata or {}).get("factory", {})
    if not isinstance(g_raw, dict):
        warnings.append(f"factory config {gpath}: 'factory' is not an object; ignored")
        g_raw = {}
    merged = _clean(g_raw, "global", gpath, warnings)
    if workspace is not None:
        wpath = workspace_factory_path(workspace)
        wdata, w = base_config._read_json(wpath)
        warnings += w
        ws = _clean(wdata or {}, "workspace", wpath, warnings)
        for key, value in ws.items():
            if key == "roles":
                roles = {r: dict(merged.get("roles", {}).get(r, {})) for r in merged.get("roles", {})}
                for r, entry in value.items():
                    extra = {k: v for k, v in entry.items() if k not in ("max_steps", "token_budget")}
                    if extra:
                        warnings.append(f"workspace factory config key 'roles.{r}.{next(iter(extra))}' is not allowed (global only)")
                    for lim in ("max_steps", "token_budget"):
                        if lim in entry:
                            roles.setdefault(r, {})[lim] = entry[lim]
                merged["roles"] = roles
            elif key == "checkpoints":
                base_cp = dict(merged.get("checkpoints", {"requirements": True, "design": True}))
                for stage, on in value.items():
                    if base_cp.get(stage) and not on:
                        warnings.append(f"workspace factory config cannot turn off checkpoint '{stage}'; ignored")
                    else:
                        base_cp[stage] = on
                merged["checkpoints"] = base_cp
            else:
                merged[key] = value
    for key, value in (overrides or {}).items():
        if value is not None:
            merged[key] = value
    return replace(FactorySettings(), **merged), warnings


@dataclass(frozen=True)
class ModelSpec:
    """Resolved model endpoint for one role."""
    model: str | None
    api_base: str | None
    api_key_env: str | None
    max_steps: int
    token_budget: int | None = None


def resolve_role_model(role: str, fs: FactorySettings, base: Settings, max_steps_explicit: bool = False) -> ModelSpec:
    """Return the model, endpoint and step limit for a role, falling back to the global settings."""
    entry = fs.roles.get(role, {})
    model = entry.get("model") or base.model
    api_base = entry["api_base"] if "api_base" in entry else base.api_base
    role_default = ROLES[role].default_max_steps
    if "max_steps" in entry:
        steps = entry["max_steps"]
    elif max_steps_explicit:
        steps = min(role_default, base.max_steps)
    else:
        steps = role_default
    return ModelSpec(model, api_base, entry.get("api_key_env"), steps, entry.get("token_budget"))


def resolve_api_key(spec: ModelSpec, base: Settings, env: Mapping[str, str] | None = None) -> str | None:
    """Return the key for a role. Never sends the global key to a different endpoint."""
    env = os.environ if env is None else env
    if spec.api_key_env:
        value = env.get(spec.api_key_env)
        if not value:
            raise ConfigError(f"environment variable {spec.api_key_env} is not set")
        return value
    if spec.api_base == base.api_base:
        return base_config.resolve_api_key(env)
    return None


def role_settings(base: Settings, spec: ModelSpec) -> Settings:
    """Settings for one agent run: the role's model, endpoint and step limit."""
    return replace(base, max_steps=spec.max_steps, model=spec.model or base.model, api_base=spec.api_base)


def _remove_path(root: dict, parts: list[str]) -> None:
    """Delete a dotted key and any dict left empty above it, so the value falls back to the default."""
    chain = [root]
    for part in parts[:-1]:
        nxt = chain[-1].get(part)
        if not isinstance(nxt, dict):
            return
        chain.append(nxt)
    chain[-1].pop(parts[-1], None)
    for depth in range(len(chain) - 1, 0, -1):
        if not chain[depth]:
            chain[depth - 1].pop(parts[depth - 1], None)
def save_factory_setting(scope: str, key_path: str, value: Any, workspace: Path | None) -> None:
    """Save one factory key (dot path) in the global `factory` object or the workspace factory.json."""
    if scope not in ("global", "workspace"):
        raise ConfigError("scope must be global or workspace")
    top = key_path.split(".")[0]
    if scope == "workspace":
        if workspace is None:
            raise ConfigError("no workspace")
        if top not in WORKSPACE_ALLOWED:
            raise ConfigError(f"'{top}' can only be set globally")
        parts_ = key_path.split(".")
        if top == "roles" and parts_[-1] not in ("max_steps", "token_budget"):
            raise ConfigError("per-role models and endpoints can only be set globally")
        path = workspace_factory_path(workspace)
        data, _ = base_config._read_json(path)
        data = data or {}
        target = data
    else:
        path = base_config.global_config_path()
        data, _ = base_config._read_json(path)
        data = data or {}
        target = data.setdefault("factory", {})
    parts = key_path.split(".")
    if value is base_config.UNSET:
        _remove_path(data if scope == "workspace" else data.get("factory", {}), parts)
        if scope == "global" and not data.get("factory"):
            data.pop("factory", None)
        base_config._atomic_write(path, json.dumps(data, indent=2) + "\n")
        return
    for part in parts[:-1]:
        target = target.setdefault(part, {})
    target[parts[-1]] = value
    probe: list[str] = []
    cleaned = _clean({parts[0]: (data if scope == "workspace" else data["factory"])[parts[0]]}, scope, path, probe)
    if probe or parts[0] not in cleaned and parts[0] != "backoff":
        raise ConfigError(probe[0] if probe else f"invalid value for {key_path}")
    base_config._atomic_write(path, json.dumps(data, indent=2) + "\n")
