"""WebSocket hub: fan-out of events to browsers and dispatch of commands from them."""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp
from aiohttp import web

from agent.ide.chatctx import ContextError
from agent.ide.security import MAX_WS_BYTES, TokenBucket
from agent.textutil import clean_input

QUEUE_MAX = 2000
MAX_INVALID = 3


@dataclass(eq=False)
class Conn:
    """One browser connection with its outgoing queue and rate limiter."""
    ws: web.WebSocketResponse
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=QUEUE_MAX))
    chat_bucket: TokenBucket = field(default_factory=lambda: TokenBucket(1.0, 5.0))
    invalid: int = 0


def _iso() -> str:
    now = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now * 1000) % 1000:03d}Z"


class CommandError(Exception):
    """A command failed in a way the client should see as an `error` envelope."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class WsHub:
    """Owns the connections. All methods except `publish_event` must run on the event loop."""

    def __init__(self, services) -> None:
        self.svc = services
        self.conns: set[Conn] = set()
        self._grace: asyncio.TimerHandle | None = None
        self._watch_task: asyncio.Task | None = None

    # ---- publishing ----
    def publish_event(self, event: dict) -> None:
        """Thread-safe: queue an event for every connection."""
        loop = self.svc.loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._fan_out, {"v": 1, "kind": "event", "event": event})
        except RuntimeError:
            pass

    def publish_ide(self, type_: str, **data: Any) -> None:
        """Thread-safe: publish an IDE-level event (run_id "ide")."""
        self.publish_event({"seq": 0, "ts": _iso(), "run_id": "ide", "type": type_, "role": None,
                            "task_id": None, "stage": None, "data": data})

    def _fan_out(self, envelope: dict) -> None:
        for conn in list(self.conns):
            try:
                conn.queue.put_nowait(envelope)
            except asyncio.QueueFull:
                self.conns.discard(conn)
                asyncio.ensure_future(conn.ws.close(code=1013, message=b"overloaded"))

    # ---- lifecycle ----
    def start(self) -> None:
        """Start the file watcher loop."""
        self._watch_task = asyncio.ensure_future(self._watch_loop())

    async def _watch_loop(self) -> None:
        interval = self.svc.server.config.watch_interval_s
        while True:
            await asyncio.sleep(interval)
            if self.conns:
                changed = self.svc.watcher.scan()
                if changed:
                    self._fan_out({"v": 1, "kind": "event", "event": {
                        "seq": 0, "ts": _iso(), "run_id": "ide", "type": "fs_changed", "role": None,
                        "task_id": None, "stage": None, "data": {"paths": changed}}})

    async def close(self) -> None:
        """Stop the watcher and close every socket with 1001."""
        if self._watch_task is not None:
            self._watch_task.cancel()
        for conn in list(self.conns):
            await conn.ws.close(code=1001, message=b"server shutdown")
        self.conns.clear()

    def _on_disconnect(self) -> None:
        if self.conns:
            return
        grace = self.svc.server.config.disconnect_grace_s
        loop = asyncio.get_running_loop()
        if self._grace is not None:
            self._grace.cancel()
        self._grace = loop.call_later(grace, self._grace_expired)

    def _grace_expired(self) -> None:
        if not self.conns:
            self.svc.broker.deny_all()
            self.svc.terminals_close_all()

    # ---- snapshot ----
    def snapshot(self) -> dict:
        """State a client needs after (re)connecting."""
        svc = self.svc
        return {"chat": {"running": svc.chat.running(), "run_id": svc.chat.current},
                "factory": svc.factory.snapshot(), "permissions": svc.broker.pending(),
                "checkpoints": [], "usage": svc.usage()}

    # ---- websocket endpoint ----
    async def handler(self, request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse(max_msg_size=MAX_WS_BYTES, heartbeat=20, timeout=2.0)
        await ws.prepare(request)
        conn = Conn(ws)
        self.conns.add(conn)
        if self._grace is not None:
            self._grace.cancel()
            self._grace = None
        sender = asyncio.ensure_future(self._sender(conn))
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    if not await self._on_text(conn, msg.data):
                        break
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                    break
        finally:
            self.conns.discard(conn)
            sender.cancel()
            self._on_disconnect()
        return ws

    async def _sender(self, conn: Conn) -> None:
        try:
            while True:
                item = await conn.queue.get()
                await conn.ws.send_json(item)
        except (asyncio.CancelledError, ConnectionResetError):
            pass

    def _send(self, conn: Conn, envelope: dict) -> None:
        try:
            conn.queue.put_nowait(envelope)
        except asyncio.QueueFull:
            pass

    async def _on_text(self, conn: Conn, raw: str) -> bool:
        """Handle one frame. Returns False when the connection should close."""
        try:
            msg = json.loads(raw)
            if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
                raise TypeError
            cid = msg.get("id")
            cid = cid[:40] if isinstance(cid, str) else ""
            data = msg.get("data", {})
            if not isinstance(data, dict):
                raise TypeError
        except (ValueError, TypeError):
            conn.invalid += 1
            self._send(conn, {"v": 1, "kind": "error", "id": "", "code": "invalid", "message": "invalid message"})
            if conn.invalid >= MAX_INVALID:
                await conn.ws.close(code=1008, message=b"too many invalid messages")
                return False
            return True
        conn.invalid = 0
        try:
            reply = await self._dispatch(conn, msg["type"], data)
            self._send(conn, {"v": 1, "kind": "ack", "id": cid, **(reply or {})})
        except CommandError as exc:
            self._send(conn, {"v": 1, "kind": "error", "id": cid, "code": exc.code, "message": exc.message})
        return True

    async def _dispatch(self, conn: Conn, type_: str, data: dict) -> dict | None:
        svc = self.svc
        if type_ == "hello":
            self._send(conn, {"v": 1, "kind": "snapshot", "data": self.snapshot()})
        elif type_ == "ping":
            pass
        elif type_ == "chat.send":
            text, mode = data.get("text"), data.get("review_mode", "supervised")
            if isinstance(text, str):
                cleaned = clean_input(text)
                if text.strip() and not cleaned.strip():
                    raise CommandError("invalid", "the message held only control characters; type a task")
                text = cleaned
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 8000 or mode not in ("supervised", "auto"):
                raise CommandError("invalid", "text must be 1 to 8000 characters")
            if not conn.chat_bucket.allow():
                raise CommandError("rate_limited", "too many messages; wait a moment")
            model = data.get("model")
            if model is not None and not isinstance(model, str):
                raise CommandError("invalid", "model must be a string")
            try:
                return {"run_id": svc.chat.start(text.strip(), mode, data.get("context"), model)}
            except RuntimeError:
                raise CommandError("busy", "another task is running") from None
            except ContextError as exc:
                raise CommandError("bad_context", str(exc)) from None
            except ValueError as exc:
                raise CommandError("invalid", str(exc)) from None
        elif type_ == "chat.reset":
            try:
                svc.chat.reset()
            except RuntimeError:
                raise CommandError("busy", "stop the running task first") from None
        elif type_ == "chat.stop":
            svc.chat.stop()
        elif type_ == "permission.answer":
            try:
                svc.broker.resolve(str(data.get("request_id", "")), str(data.get("answer", "")))
            except KeyError:
                raise CommandError("not_found", "no such permission request") from None
            except ValueError as exc:
                raise CommandError("invalid", str(exc)) from None
        elif type_ == "factory.start":
            idea = data.get("idea")
            mode = data.get("mode", "autonomous")
            review = data.get("review_mode", "supervised")
            if (not isinstance(idea, str) or not 1 <= len(idea.strip()) <= 4000
                    or mode not in ("interactive", "autonomous") or review not in ("supervised", "auto")
                    or set(data) - {"idea", "mode", "review_mode"}):
                raise CommandError("invalid", "Provide a goal, execution mode and review preference.")
            try:
                return {"run_id": svc.factory.start(idea.strip(), mode, review)}
            except RuntimeError:
                raise CommandError("busy", "another task is running") from None
            except (OSError, ValueError):
                raise CommandError("invalid", "Unable to create local goal session.") from None
        elif type_ == "factory.stop":
            svc.factory.stop()
        elif type_ == "factory.pause":
            if not isinstance(data.get("paused"), bool):
                raise CommandError("invalid", "paused must be true or false")
            if not svc.factory.set_paused(data["paused"]):
                raise CommandError("not_found", "no factory run is active")
        elif type_ == "fs.watch":
            paths = data.get("paths")
            if not isinstance(paths, list) or len(paths) > 50 or not all(isinstance(p, str) for p in paths):
                raise CommandError("invalid", "paths must be a list of at most 50 strings")
            svc.watcher.set_paths(paths)
        else:
            raise CommandError("invalid", f"unknown command {type_[:40]}")
        return None
