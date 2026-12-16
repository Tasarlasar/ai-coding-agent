from __future__ import annotations

from collections.abc import Callable

from agent.config import CATEGORIES, Settings
from agent.tools import Tool
from agent.workspace import Workspace, WorkspaceError

__all__ = ["CATEGORIES", "PermissionGate", "resolve_mode"]

_PATH_TOOLS = {"read_file", "write_file", "edit_file", "list_dir", "search"}


def resolve_mode(category: str, settings: Settings) -> str:
    """Return the permission mode (allow, ask or deny) for a category."""
    return settings.permissions.get(category, "ask")


class PermissionGate:
    """Decides whether a tool call may run, prompting the user when the mode is ask."""
    def __init__(self, settings: Settings, confirm: Callable[[str], str],
                 session_allow: set[str], workspace: Workspace,
                 scope: Callable[[Tool, str, dict], str | None] | None = None):
        self.settings = settings
        self.confirm = confirm
        self.session_allow = session_allow
        self.workspace = workspace
        self.scope = scope
        # Out-of-band record of the last decision (design: valid only
        # immediately after a check() call; None = no decision was made).
        self.last_decision: dict | None = None

    def _record(self, decision: str, tool: Tool, key: str) -> None:
        self.last_decision = {
            "decision": decision,
            "tool": tool.name,
            "key": key,
            "server": getattr(tool, "server", None),
        }

    def check(self, tool: Tool, args: dict, force_ask: bool = False) -> tuple[bool, str]:
        """Return (allowed, error message) for a tool call.

        `force_ask=True` bypasses both the allow-mode and session-allow
        short-circuits and forces the human prompt.
        """
        self.last_decision = None
        shown = ""
        verb = tool.name
        key = tool.category
        if tool.name in _PATH_TOOLS:
            raw = args.get("path", ".")
            try:
                real = self.workspace.resolve(raw)
            except WorkspaceError:
                return False, f"ERROR: path escapes workspace: {raw}"
            shown = self.workspace.rel(real)
            if tool.name == "write_file":
                verb = "overwrite" if real.exists() else "write"
                verb = f"{tool.name} ({verb})"
            if self.scope is not None:
                err = self.scope(tool, shown, args)
                if err:
                    return False, err
        elif tool.category == "mcp":
            server = getattr(tool, "server", None) or "?"
            first = next((v for v in args.values() if isinstance(v, str)), "")
            shown = f"{server}: {first}"[:200]
            verb = f"mcp {tool.name}"
            key = f"mcp:{getattr(tool, 'server', '')}"
        else:
            shown = str(args.get("command", ""))[:200]
        mode = resolve_mode(tool.category, self.settings)
        if mode == "deny":
            self._record("denied_by_settings", tool, tool.category)
            return False, f"ERROR: {tool.name} is denied by permission settings"
        if not force_ask and (mode == "allow" or key in self.session_allow):
            self._record("allow", tool, key)
            return True, ""
        reason = args.get("reason")
        prompt = f"{verb}: {shown}" + (f"  ({reason[:200]})" if isinstance(reason, str) and reason else "")
        try:
            answer = self.confirm(prompt)
        except EOFError:
            answer = "no"
        if answer == "always":
            self.session_allow.add(key)
            self._record("always", tool, key)
            return True, ""
        if answer == "yes":
            self._record("allow", tool, key)
            return True, ""
        self._record("deny", tool, key)
        return False, f"ERROR: user declined {tool.name}"
