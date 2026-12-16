"""MCPClient: one client per server, on a supervisor-task asyncio bridge.

The MCP SDK is async (anyio); the agent is sync (threads). The bridge
(the design's single hardest decision, fully specified there):

- one dedicated asyncio loop on one background daemon thread;
- one long-lived supervisor coroutine that owns the transport async context
  manager AND the ClientSession (the only task that ever touches them);
- every public sync method enqueues an operation and blocks on a
  `concurrent.futures.Future`; no other task ever touches the session;
- `_teardown()` is the single destruction path, used by both `connect()`
  (first, so a reconnect starts clean) and `disconnect()`; idempotent and
  lock-guarded. The transport CM `__aexit__` runs on cancellation, so the
  stdio subprocess is reaped and never zombies.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import threading
import time
from collections import deque
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent import secrets as secrets_mod
from agent.mcp.config import MCPServerConfig, resolve_env_value
from agent.mcp.errors import MCPBackendUnavailable, MCPError
from agent.mcp.toolinfo import MCPToolInfo

log = logging.getLogger(__name__)

try:  # the official SDK; the seam below is the only place it is touched
    from mcp import ClientSession
    from mcp.client.stdio import (
        StdioServerParameters,
        get_default_environment,
        stdio_client,
    )
    _SDK_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on the environment
    _SDK_AVAILABLE = False

_TEARDOWN_GRACE_S = 1.0
_TEARDOWN_CANCEL_WAIT_S = 5.0
_TEARDOWN_JOIN_S = 2.0
_TEARDOWN_STOP_RETRIES = 3
_RECONNECT_BACKOFF_S = 2.0


@dataclass(frozen=True)
class MCPResult:
    """One tool call outcome: success flag plus already-extracted text."""
    ok: bool
    text: str


class MCPClient:
    """Synchronous, thread-safe client for one MCP server."""

    def __init__(self, cfg: MCPServerConfig, env: Mapping[str, str] | None = None,
                 workspace: Path | None = None) -> None:
        self.cfg = cfg
        self.env: Mapping[str, str] = os.environ if env is None else dict(env)
        self.workspace = workspace
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ops: asyncio.Queue | None = None
        self._supervisor_task: asyncio.Task | None = None
        self._session: Any = None
        self._ready = threading.Event()
        self._exited = threading.Event()
        self._spawned = threading.Event()
        self._tools: list[MCPToolInfo] | None = None
        self._supervisor_error: BaseException | None = None
        self._call_times: deque[float] = deque()
        self._http_client: Any = None  # httpx.AsyncClient, owned by _open_transport

    # ---- lifecycle ---------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._session is not None and not self._exited.is_set()

    @property
    def server_name(self) -> str:
        return self.cfg.name

    def _run_loop(self) -> None:
        assert self._loop is not None
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            try:
                self._loop.close()
            except RuntimeError:
                log.debug("MCP event loop already closing")

    def _spawn_supervisor(self) -> None:
        assert self._loop is not None
        self._supervisor_task = self._loop.create_task(self._supervisor())

    def connect(self) -> None:
        """Connect (or reconnect): total teardown first, then a fresh bridge.

        Raises MCPError on timeout or crash; leaves the client disconnected
        and retryable. Never raises from `call_tool` — only direct callers
        (startup, registry Retry) see the exception.
        """
        with self._lock:
            self._teardown()
            if not _SDK_AVAILABLE:
                raise MCPBackendUnavailable("the mcp SDK is not importable in this environment")
            self._session = None
            self._tools = None
            self._supervisor_error = None
            self._ready = threading.Event()
            self._exited = threading.Event()
            self._spawned = threading.Event()
            self._loop = asyncio.new_event_loop()
            self._ops = asyncio.Queue()
            self._thread = threading.Thread(
                target=self._run_loop, daemon=True, name=f"mcp-{self.cfg.name}")
            self._thread.start()
            self._loop.call_soon_threadsafe(self._spawn_supervisor)

            deadline = time.monotonic() + self.cfg.connect_timeout_s
            while not self._ready.is_set() and not self._exited.is_set():
                if time.monotonic() > deadline:
                    self._teardown()
                    raise MCPError(
                        f"MCP server '{self.cfg.name}' connect timed out after "
                        f"{self.cfg.connect_timeout_s}s")
                time.sleep(0.02)
            if not self._ready.is_set():
                err = self._supervisor_error
                self._teardown()
                if isinstance(err, MCPError):
                    raise err
                raise MCPError(f"MCP server '{self.cfg.name}' failed to start: {err!r}")

    def _teardown(self) -> None:
        """The single destruction path, idempotent.

        Order matters: the graceful sentinel lets the supervisor unwind its
        transport context managers WITHOUT a pending cancellation (the SDK's
        shielded shutdown can be defeated by a native `task.cancel()`, which
        is how stdio servers and loop threads were observed to leak on
        Linux). Only if the graceful exit does not land within the grace
        window do we escalate to cancellation. The loop stop is re-issued
        until the thread exits, because a single scheduled stop can race
        with the loop's callback processing.
        """
        loop, thread = self._loop, self._thread
        task, ops = self._supervisor_task, self._ops
        if loop is None or thread is None:
            return
        # 1. graceful sentinel first: the supervisor breaks its ops loop and
        #    closes the transports on an orderly cancellation-free path
        if ops is not None:
            try:
                loop.call_soon_threadsafe(ops.put_nowait, None)
            except RuntimeError:
                pass
        waited = 0.0
        while task is not None and not task.done() and waited < _TEARDOWN_GRACE_S:
            time.sleep(0.05)
            waited += 0.05
        # 2. escalate to cancellation so the CM __aexit__ still runs
        if task is not None and not task.done():
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass
            # sentinel again: a supervisor blocked on ops.get() wakes on it
            if ops is not None:
                try:
                    loop.call_soon_threadsafe(ops.put_nowait, None)
                except RuntimeError:
                    pass
            # 3. wait (bounded) for the supervisor to finish; the CM exit
            #    here reaps the stdio subprocess (graceful 2s + kill 2s)
            waited = 0.0
            while task is not None and not task.done() and waited < _TEARDOWN_CANCEL_WAIT_S:
                time.sleep(0.05)
                waited += 0.05
        # 4. stop the loop and join the (daemon) thread; re-issue the stop
        #    until the thread is gone or the retries are exhausted
        for _ in range(_TEARDOWN_STOP_RETRIES):
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:
                break  # loop already closed: the thread has exited
            thread.join(timeout=_TEARDOWN_JOIN_S)
            if not thread.is_alive():
                break
        if thread.is_alive():
            log.warning("mcp: loop thread for '%s' did not exit; leaving the "
                        "daemon thread behind", self.cfg.name)
        # 5. clear every handle so the next connect() starts clean
        self._thread = None
        self._ops = None
        self._supervisor_task = None
        self._session = None
        self._loop = None

    def disconnect(self) -> None:
        """Idempotent teardown."""
        with self._lock:
            self._teardown()

    # ---- the bridge --------------------------------------------------------

    async def _supervisor(self) -> None:
        try:
            async with (
                self._open_transport() as (read, write),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                ops = self._ops
                assert ops is not None
                self._session = session
                self._ready.set()
                while True:
                    op = await ops.get()
                    if op is None:  # shutdown sentinel
                        break
                    method, args, fut = op
                    try:
                        res = await getattr(session, method)(**args)
                        fut.set_result(res)
                    except Exception as exc:  # noqa: BLE001 — surfaced via future
                        fut.set_exception(exc)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:  # noqa: BLE001 — recorded for connect()
            self._supervisor_error = exc
            log.warning("mcp: supervisor for '%s' exited: %r", self.cfg.name, exc)
        finally:
            self._exited.set()

    @asynccontextmanager
    async def _open_transport(self):
        """The single seam that builds the transport context manager."""
        if self.cfg.transport == "stdio":
            child_env = self._child_env()
            cwd = self.cfg.cwd or (str(self.workspace) if self.workspace else None)
            params = StdioServerParameters(
                command=self.cfg.command[0],
                args=list(self.cfg.command[1:]),
                cwd=cwd,
                env=child_env,
            )
            async with stdio_client(params) as streams:
                yield streams[0], streams[1]
        else:
            # streamable-HTTP: the SDK's transport takes no headers kwarg, so
            # resolved headers ride in on a pre-configured httpx client
            import httpx
            from mcp.client.streamable_http import streamable_http_client
            headers = {}
            for key, template in self.cfg.headers.items():
                value = resolve_env_value(template, self.env)
                if value is None:
                    raise MCPError(
                        f"MCP server '{self.cfg.name}': header '{key}' env var "
                        f"({template}) is not set; server skipped")
                headers[key] = value
            self._http_client = httpx.AsyncClient(
                headers=headers, timeout=self.cfg.connect_timeout_s)
            try:
                async with streamable_http_client(
                        self.cfg.url, http_client=self._http_client) as streams:
                    yield streams[0], streams[1]
            finally:
                try:
                    await self._http_client.aclose()
                except Exception:
                    log.debug("mcp: http client close failed for '%s'", self.cfg.name,
                              exc_info=True)
                self._http_client = None

    def _child_env(self) -> dict[str, str]:
        """`{**get_default_environment(), **resolved_env}` minus secret-named keys.

        A key flagged by `agent.secrets.secret_name` never reaches the
        untrusted server child (even from the SDK defaults) while PATH,
        HOME, etc. survive so an `npx`-launched server finds Node.
        """
        base = dict(get_default_environment())
        resolved: dict[str, str] = {}
        for key, template in self.cfg.env.items():
            value = resolve_env_value(template, self.env)
            if value is None:
                m = template
                raise MCPError(
                    f"MCP server '{self.cfg.name}': env var for '{key}' ({m}) is not set; "
                    f"server skipped")
            resolved[key] = value
        merged = {**base, **resolved}
        return {k: v for k, v in merged.items() if not secrets_mod.secret_name(k)}

    def _rate_wait(self) -> float | None:
        """Seconds until a call is allowed again, or None (per-minute window)."""
        limit = self.cfg.max_calls_per_minute
        if limit <= 0:
            return None
        now = time.monotonic()
        while self._call_times and now - self._call_times[0] >= 60.0:
            self._call_times.popleft()
        if len(self._call_times) >= limit:
            return 60.0 - (now - self._call_times[0])
        return None

    def _submit_op(self, method: str, args: dict, timeout: float, rate: bool = False) -> Any:
        if self._loop is None or self._ops is None:
            raise MCPError(f"MCP server '{self.cfg.name}' is not connected")
        if rate:
            self._call_times.append(time.monotonic())
        fut: concurrent.futures.Future = concurrent.futures.Future()
        try:
            self._loop.call_soon_threadsafe(self._ops.put_nowait, (method, args, fut))
        except RuntimeError as exc:
            raise MCPError(f"MCP server '{self.cfg.name}' bridge is down: {exc}") from None
        try:
            return fut.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            raise MCPError(
                f"MCP server '{self.cfg.name}' timed out after {timeout}s") from None

    # ---- public API --------------------------------------------------------

    def call_tool(self, name: str, arguments: dict | None = None) -> MCPResult:
        """Call a tool; reconnect-with-backoff once on a drop, else fail soft."""
        wait = self._rate_wait()
        if wait is not None:  # no subprocess traffic, no blocking
            return MCPResult(
                False,
                f"ERROR: MCP server '{self.cfg.name}' rate limit exceeded; "
                f"retry in {wait:.0f}s")
        if not self.connected:
            try:
                self.connect()
            except Exception:  # noqa: BLE001 — connect() must never escape call_tool
                return MCPResult(
                    False, f"ERROR: MCP server '{self.cfg.name}' is not reachable; try again")
        last_err: Exception | None = None
        for attempt in (1, 2):
            was_connected = self.connected
            try:
                result = self._submit_op(
                    "call_tool", {"name": name, "arguments": dict(arguments or {})},
                    self.cfg.call_timeout_s, rate=True)
                return self._extract(result)
            except Exception as exc:  # noqa: BLE001 — any bridge failure is a drop
                last_err = exc
                if attempt == 1 and was_connected:
                    # transport drop: teardown, backoff, one fresh connect + refresh
                    with self._lock:
                        self._teardown()
                    time.sleep(_RECONNECT_BACKOFF_S)
                    try:
                        self.connect()
                        self.refresh()
                        continue
                    except (MCPError, MCPBackendUnavailable):
                        pass
                break
        log.warning("mcp: call to '%s' on server '%s' failed: %s", name, self.cfg.name, last_err)
        return MCPResult(
            False, f"ERROR: MCP server '{self.cfg.name}' is not reachable; try again")

    def refresh(self) -> list[MCPToolInfo]:
        """Re-discover tools from the live session; rebuilds the cache."""
        result = self._submit_op("list_tools", {}, self.cfg.call_timeout_s)
        self._tools = [MCPToolInfo.from_sdk_tool(t) for t in result.tools]
        return list(self._tools)

    def list_tools(self) -> list[MCPToolInfo]:
        """Served from cache; `refresh()` re-reads from the session."""
        if self._tools is None:
            return self.refresh()
        return list(self._tools)

    @staticmethod
    def _extract(result: Any) -> MCPResult:
        """TextContent-only extraction (design: non-text parts counted, omitted)."""
        parts = list(getattr(result, "content", None) or [])
        texts = [p.text for p in parts if getattr(p, "type", "") == "text" and hasattr(p, "text")]
        non_text = len(parts) - len(texts)
        text = "\n".join(texts) if texts else "(no text output)"
        if non_text:
            text += f"\n[{non_text} non-text parts omitted]"
        ok = not bool(getattr(result, "is_error", False))
        return MCPResult(ok=ok, text=text)
