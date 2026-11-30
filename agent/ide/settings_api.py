"""Settings for the IDE: the same files and validation as the CLI /config menu. Never returns key values."""
from __future__ import annotations

import json
import os
import re
import threading
from typing import Any, Mapping

from agent import config
from agent.config import CATEGORIES, ConfigError, LoadedSettings, UNSET
from agent.factory import config as fconfig
from agent.ide.files import READ_ONLY_TOP, FileError
from agent.ide.runs import ROLE_NAMES

GLOBAL_ONLY_KEYS = ("model", "api_base", "api_key")
FACTORY_VIEW_KEYS = ("concurrency", "debug_max_rounds", "max_corrections", "max_revisions", "git_commits",
                     "fail_fast", "checkpoints", "test_command")
MAX_KEY_CHARS = 4096
SECRET_NAME = re.compile(r"(api[_-]?key|token|secret|password|credential)$", re.I)
MASK = "********"
MAX_RAW_CHARS = 200_000
def mask_secrets(value: Any) -> Any:
    """Copy of parsed JSON with the value of every secret-looking key replaced. `*_env` names stay (they are names, not keys)."""
    if isinstance(value, dict):
        return {k: (MASK if SECRET_NAME.search(str(k)) and not isinstance(v, (dict, list)) else mask_secrets(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [mask_secrets(v) for v in value]
    return value


class SettingsService:
    """Loads and saves settings for one workspace."""

    def __init__(self, workspace, overrides: Mapping[str, Any]) -> None:
        self.workspace = workspace
        self.overrides = dict(overrides)
        self.honor_loosening = False
        self._lock = threading.Lock()

    def effective(self) -> LoadedSettings:
        """Settings for a run: a workspace file that loosens permissions is ignored until the user honors it."""
        loaded = config.load_settings(self.workspace.root, self.overrides)
        if config.loosened_categories(loaded) and not self.honor_loosening:
            merged = {**self.overrides, **config.overrides_without_loosening(loaded)}
            loaded = config.load_settings(self.workspace.root, merged)
        return loaded

    def factory_settings(self):
        """Effective factory settings and their warnings."""
        return fconfig.load_factory_settings(self.workspace.root)

    def view(self) -> dict:
        """Everything the settings UI shows. Key values are never included."""
        raw = config.load_settings(self.workspace.root, self.overrides)
        loaded = self.effective()
        s = loaded.settings
        fs, fwarn = self.factory_settings()
        roles = {}
        for role in ROLE_NAMES:
            spec = fconfig.resolve_role_model(role, fs, s)
            entry = fs.roles.get(role, {})
            roles[role] = {"model": entry.get("model"), "api_base": entry.get("api_base"),
                           "api_key_env": entry.get("api_key_env"), "max_steps": entry.get("max_steps"),
                           "effective_model": spec.model, "default_max_steps": spec.max_steps}
        factory = {k: (dict(getattr(fs, k)) if isinstance(getattr(fs, k), Mapping) else getattr(fs, k))
                   for k in FACTORY_VIEW_KEYS}
        return {
            "settings": {"model": s.model, "api_base": s.api_base, "permissions": dict(s.permissions),
                         "max_steps": s.max_steps, "shell_timeout_s": s.shell_timeout_s,
                         "output_limit_chars": s.output_limit_chars,
                         "context_budget_tokens": s.context_budget_tokens},
            "sources": dict(loaded.sources),
            "warnings": list(raw.warnings) + list(fwarn) + ([w] if (w := config.credentials_warning()) else []),
            "loosened": dict(raw.loosened), "honor_loosening": self.honor_loosening,
            "key_set": config.resolve_api_key(os.environ) is not None,
            "factory": factory, "roles": roles, "categories": list(CATEGORIES),
            "security": self.security_view(),
        }

    def models(self) -> list[str]:
        """Model names the chat picker may use: the global model plus per-role models. No keys, no env names."""
        loaded = self.effective()
        fs, _ = self.factory_settings()
        names: list[str] = []
        for name in [loaded.settings.model, *[fs.roles.get(r, {}).get("model") for r in ROLE_NAMES]]:
            if isinstance(name, str) and name.strip() and name not in names and len(name) <= 200:
                names.append(name)
        return names
    def raw_files(self, scope: object) -> dict:
        """The settings file(s) of one scope as masked JSON text for the read-only JSON view."""
        if scope not in ("global", "workspace"):
            raise FileError(400, "invalid", "scope must be global or workspace")
        paths = ([("config.json (global)", config.global_config_path())] if scope == "global" else
                 [(".agent/config.json", config.workspace_config_path(self.workspace.root)),
                  (".agent/factory.json", fconfig.workspace_factory_path(self.workspace.root))])
        files = []
        for name, path in paths:
            try:
                text = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                files.append({"name": name, "exists": False, "text": "{}\n"})
                continue
            except OSError as exc:
                files.append({"name": name, "exists": True, "text": f"// could not read: {exc.strerror}\n"})
                continue
            try:
                shown = json.dumps(mask_secrets(json.loads(text)), indent=2) + "\n"
            except ValueError:
                shown = "// the file is not valid JSON; fix it on disk\n"
            files.append({"name": name, "exists": True, "text": shown[:MAX_RAW_CHARS]})
        return {"scope": scope, "files": files}
    def security_view(self) -> dict:
        """Read-only facts for the Security section. No tokens or keys."""
        return {"bind": "127.0.0.1 only", "auth": "launch link token (HttpOnly cookie) and same-origin checks",
                "protected_dirs": sorted(READ_ONLY_TOP), "key_storage": "credentials file (0600) or environment variable",
                "workspace_loosening": "ignored until you honor it"}
    def save(self, scope: object, key: object, value: object) -> None:
        """Save one setting. Raises FileError 400 invalid or 403 global_only."""
        if scope not in ("global", "workspace") or not isinstance(key, str) or not key:
            raise FileError(400, "invalid", "scope must be global or workspace and key a string")
        if scope == "workspace" and (key in GLOBAL_ONLY_KEYS or (
                key.startswith("factory.roles.") and not key.endswith(".max_steps"))):
            raise FileError(403, "global_only", f"'{key}' can only be saved to global scope")
        if value is None:
            value = UNSET
        try:
            with self._lock:
                if key.startswith("factory."):
                    fconfig.save_factory_setting(scope, key[len("factory."):], value, self.workspace.root)
                else:
                    config.save_setting(scope, key, value, self.workspace.root)
        except ConfigError as exc:
            msg = str(exc)
            if "global" in msg and "only" in msg:
                raise FileError(403, "global_only", msg) from None
            raise FileError(400, "invalid", msg) from None
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not save") from None

    def save_api_key(self, key: object) -> None:
        """Store the key (mode 0600). The value is never echoed or logged."""
        if not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY_CHARS:
            raise FileError(400, "invalid", "key must be a non-empty string")
        try:
            config.save_api_key(key)
        except ConfigError as exc:
            raise FileError(400, "invalid", str(exc)) from None
        except OSError as exc:
            raise FileError(500, "io_error", exc.strerror or "could not save") from None

    def set_honor_loosening(self, honor: object) -> None:
        """Remember the user's answer about a workspace file that loosens permissions."""
        if not isinstance(honor, bool):
            raise FileError(400, "invalid", "honor must be a boolean")
        self.honor_loosening = honor

