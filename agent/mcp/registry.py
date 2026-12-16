"""MCP registry: multi-server manager, namespacing, rate limits, caps.

`MCPToolInfo` is the normalized tool description the client produces and
the schema converter consumes. `MCPRegistry` eagerly connects every enabled,
confirmed server (synchronously, or on a daemon thread when
`connect_async=True` — the IDE's background mode), converts the discovered
tools into namespaced agent `Tool` objects behind the extract -> scrub ->
secrets -> truncate pipeline, and owns the single `close()` that reaps
every client.
"""
from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent import secrets as secrets_mod
from agent.context import truncate_output
from agent.mcp.config import load_mcp_confirmed, record_mcp_confirmed
from agent.mcp.schema import (
    mcp_tool_to_agent_tool,
    namespaced_tool_name,
    unique_tool_name,
)
from agent.mcp.security import scrub_mcp_result
from agent.mcp.toolinfo import MCPToolInfo
from agent.tools import Tool, ToolContext, ToolResult
from agent.workspace import Workspace

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from agent.mcp.client import MCPClient


# Plain fallback constants, not settings shadows (mcp_max_servers lives in
# Settings and bounds load_mcp_configs instead).
_MAX_TOOLS_PER_SERVER = 50
_MAX_TOTAL_TOOLS = 100

__all__ = ["MCPRegistry", "MCPToolInfo"]


class _ServerState:
    """Bookkeeping for one configured server (not a dataclass: mutable)."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.state = "disabled"  # disabled|unconfirmed|pending-confirm|connecting|connected|error
        self.last_error: str | None = None
        self.tools: dict[str, Tool] = {}

    def status(self, transport: str) -> dict:
        return {
            "name": self.name,
            "transport": transport,
            "state": self.state,
            "tool_count": len(self.tools),
            "last_error": self.last_error,
        }


class MCPRegistry:
    """One instance per process-session; `close()` tears every client down."""

    def __init__(
        self,
        configs: Iterable[Any],
        workspace: Workspace,
        settings: Any = None,
        confirm: Callable[[str], str] | None = None,
        connect_async: bool = False,
        on_status: Callable[[dict], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._workspace = workspace
        self.settings = settings
        self._confirm = confirm
        self._on_status = on_status
        self._closed = False
        self._states: dict[str, _ServerState] = {}
        self._clients: dict[str, MCPClient] = {}
        self._configs: dict[str, Any] = {}
        for cfg in configs:
            self._configs[cfg.name] = cfg
            self._states[cfg.name] = _ServerState(cfg.name)
            if not cfg.enabled:
                self._states[cfg.name].state = "disabled"
            elif connect_async:
                self._states[cfg.name].state = "connecting"
        self._bg_thread: threading.Thread | None = None
        if connect_async and any(s.state == "connecting" for s in self._states.values()):
            self._bg_thread = threading.Thread(
                target=self._connect_all_sync, daemon=True, name="mcp-registry-connect")
            self._bg_thread.start()
        elif not connect_async:
            self._connect_all_sync()

    # ---- eager connection --------------------------------------------------

    def _connect_all_sync(self) -> None:
        for name in list(self._configs):
            if self._closed:
                return
            self._connect_one(name)
            self._publish(name)

    def _confirm_prompt(self, cfg) -> str:
        cmd = " ".join(cfg.command) if cfg.command else ""
        return (f"MCP server '{cfg.name}' will launch subprocess: {cmd}. Allow?")

    def _build_client(self, cfg):
        # imported lazily: agent.mcp.client imports MCPToolInfo from this module
        from agent.mcp.client import MCPClient
        return MCPClient(cfg, env=os.environ, workspace=Path(self._workspace.root))

    def _connect_one(self, name: str) -> None:
        cfg = self._configs[name]
        st = self._states[name]
        if not cfg.enabled:
            st.state = "disabled"
            return
        confirmed = load_mcp_confirmed(Path(self._workspace.root))
        if cfg.transport == "stdio" and cfg.name not in confirmed:
            if self._confirm is None:
                # first-enable deferred to a UI (IDE settings panel)
                st.state = "pending-confirm"
                return
            answer = str(self._confirm(self._confirm_prompt(cfg)) or "").strip().lower()
            if answer not in ("y", "yes", "a", "always"):
                log.warning("mcp stdio server '%s' unconfirmed in headless run; skipping", cfg.name)
                st.state = "unconfirmed"
                return
            record_mcp_confirmed(Path(self._workspace.root), cfg.name)
        st.state = "connecting"
        old = self._clients.get(name)
        if old is not None:
            try:
                old.disconnect()
            except Exception:  # noqa: BLE001 — best-effort
                log.debug("MCP disconnect failed during cleanup")
        client = self._build_client(cfg)
        try:
            client.connect()
        except Exception as exc:  # noqa: BLE001 — recorded, not raised
            st.state = "error"
            st.last_error = str(exc)
            st.tools = {}
            log.warning("mcp: server '%s' failed to connect: %s", name, exc)
            return
        with self._lock:
            self._clients[name] = client
        try:
            self._refresh_one(name)
        except Exception as exc:  # noqa: BLE001 — recorded, not raised
            st.state = "error"
            st.last_error = str(exc)
            st.tools = {}
            log.warning("mcp: server '%s' discovery failed: %s", name, exc)

    def _refresh_one(self, name: str) -> None:
        """Discover, filter, namespace, and convert one server's tools."""
        cfg = self._configs[name]
        st = self._states[name]
        client = self._clients.get(name)
        if client is None:
            return
        raw = client.list_tools()
        usable = [
            t for t in raw
            if t.name not in cfg.tool_deny
            and (not cfg.tool_allow or t.name in cfg.tool_allow)
        ]
        if len(usable) < len(raw):
            dropped = len(raw) - len(usable)
            log.info("mcp: server '%s': %d tool(s) dropped by allow/deny", name, dropped)
        capped = usable[:_MAX_TOOLS_PER_SERVER]
        if len(capped) < len(usable):
            log.warning("mcp: server '%s': tool cap of %d reached; %d omitted",
                        name, _MAX_TOOLS_PER_SERVER, len(usable) - len(capped))
        with self._lock:
            taken: set[str] = set()
            for other in self._states.values():
                if other is not st:
                    taken.update(other.tools)
            total = len(taken)
            new_tools: dict[str, Tool] = {}
            for t in capped:
                if total >= _MAX_TOTAL_TOOLS:
                    log.warning("mcp: total tool cap of %d reached; '%s' tools omitted",
                                _MAX_TOTAL_TOOLS, name)
                    break
                base = namespaced_tool_name(cfg.name, t.name)
                final = unique_tool_name(base, taken)
                if final != base:
                    log.warning("mcp: tool name collision: '%s' -> '%s'", base, final)
                tool = mcp_tool_to_agent_tool(
                    cfg.name, t, cfg, run=self._make_run(name, t.name))
                if final != tool.name:
                    tool.name = final
                    tool.schema["function"]["name"] = final
                taken.add(final)
                new_tools[final] = tool
                total += 1
            st.tools = new_tools
        st.state = "connected"
        st.last_error = None

    def _make_run(self, server_name: str, raw_name: str) -> Callable[[dict, ToolContext], ToolResult]:
        def run(args: dict, ctx: ToolContext) -> ToolResult:
            client = self._clients.get(server_name)
            if client is None or not client.connected:
                return ToolResult(
                    False, f"ERROR: MCP server '{server_name}' is not connected; try again")
            res = client.call_tool(raw_name, dict(args or {}))
            # pipeline: extract (client) -> scrub injection -> scrub secrets -> truncate
            text = scrub_mcp_result(res.text, server_name)
            text = secrets_mod.scrub(text, secrets_mod.secret_values(os.environ))
            limit = ctx.setting("output_limit_chars", 8000) if ctx is not None else 8000
            text = truncate_output(text, limit)
            if res.ok:
                return ToolResult(True, text)
            if text.startswith("ERROR"):
                return ToolResult(False, text)
            return ToolResult(False, f"ERROR: MCP: {text}")
        return run

    def _publish(self, name: str) -> None:
        if self._on_status is None:
            return
        try:
            self._on_status(self._status_one(name))
        except Exception:
            log.debug("mcp: status publish for '%s' failed", name, exc_info=True)

    def _status_one(self, name: str) -> dict:
        st = self._states[name]
        return st.status(self._configs[name].transport)

    # ---- public API --------------------------------------------------------

    def all_tools(self) -> dict[str, Tool]:
        """Namespaced, schema-converted tools of every connected server."""
        with self._lock:
            out: dict[str, Tool] = {}
            for st in self._states.values():
                out.update(st.tools)
            return out

    def status(self) -> list[dict]:
        """Per-server status: name, transport, state, tool_count, last_error."""
        with self._lock:
            return [self._status_one(n) for n in self._configs]

    def connect(self, name: str) -> bool:
        """Manual (re)connect + refresh; returns True when it connected."""
        if name not in self._configs:
            return False
        self._connect_one(name)
        self._publish(name)
        return self._states[name].state == "connected"

    def set_enabled(self, name: str, enabled: bool) -> bool:
        """Enable or disable one server in memory (config writes go through `save_mcp_server`)."""
        import dataclasses
        if name not in self._configs:
            return False
        cfg = self._configs[name]
        if cfg.enabled != enabled:
            self._configs[name] = dataclasses.replace(cfg, enabled=enabled)
        if enabled:
            return self.connect(name)
        st = self._states[name]
        with self._lock:
            client = self._clients.pop(name, None)
        if client is not None:
            try:
                client.disconnect()
            except Exception:  # noqa: BLE001
                log.debug("MCP disconnect failed during cleanup")
        with self._lock:
            st.tools = {}
        st.state = "disabled"
        st.last_error = None
        self._publish(name)
        return True

    def config(self, name: str):
        """The (possibly replaced) MCPServerConfig for one server."""
        return self._configs.get(name)

    def refresh(self, name: str) -> bool:
        """Re-discover one connected server's tools."""
        if name not in self._configs:
            return False
        if name not in self._clients:
            return self.connect(name)
        try:
            self._refresh_one(name)
        except Exception as exc:  # noqa: BLE001
            log.warning("mcp: refresh of '%s' failed: %s", name, exc)
            return False
        self._publish(name)
        return self._states[name].state == "connected"

    def close(self) -> None:
        """Tear everything down; joins the background thread with a 2 s cap."""
        self._closed = True
        thread = self._bg_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            try:
                client.disconnect()
            except Exception:
                log.debug("mcp: client disconnect failed", exc_info=True)
        for st in self._states.values():
            if st.state in ("connected", "connecting"):
                st.state = "disconnected"
            st.tools = {}
