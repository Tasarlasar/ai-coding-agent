"""Settings for the IDE: the same files and validation as the CLI /config menu. Never returns key values."""
from __future__ import annotations

import os
import threading
from typing import Any, Mapping

from agent import config
from agent.config import CATEGORIES, ConfigError, LoadedSettings, UNSET
from agent.factory import config as fconfig
from agent.ide.files import FileError
from agent.ide.runs import ROLE_NAMES

GLOBAL_ONLY_KEYS = ("model", "api_base", "api_key")
FACTORY_VIEW_KEYS = ("concurrency", "debug_max_rounds", "max_corrections", "max_revisions", "git_commits",
                     "fail_fast", "checkpoints", "test_command")
MAX_KEY_CHARS = 4096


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
        }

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

