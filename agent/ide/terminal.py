"""Integrated terminal: a PTY shell in the workspace, behind the `shell` permission (POSIX only)."""
from __future__ import annotations

import asyncio
import codecs
import json
import os
import signal
import subprocess
import sys
import threading
import time

from aiohttp import web

from agent import secrets
from agent.ide.security import TokenBucket

MAX_SESSIONS = 4
MAX_INPUT_CHARS = 4096
BOOT = ("import fcntl,os,sys,termios; fcntl.ioctl(0, termios.TIOCSCTTY, 1); "
        "os.execvp(sys.argv[1], sys.argv[1:])")


def child_env() -> dict[str, str]:
    """Environment for the shell: no secret-looking variables, plus terminal settings."""
    env = {k: v for k, v in os.environ.items() if not secrets.secret_name(k)}
    env.update({"TERM": "xterm-256color", "COLORTERM": "truecolor", "AGENT_IDE_TERMINAL": "1"})
    return env


def pick_shell() -> str:
    """$SHELL when it is an absolute path to an executable file, else /bin/sh."""
    shell = os.environ.get("SHELL", "")
    if shell.startswith("/") and os.path.isfile(shell) and os.access(shell, os.X_OK):
        return shell
    return "/bin/sh"


class PtySession:
    """One shell on a pseudo-terminal."""

    def __init__(self, master: int, proc: subprocess.Popen) -> None:
        self.master, self.proc = master, proc
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.closed = False
        self._terminated = False
        self.bucket = TokenBucket(400, 800)
        self._last_notice = 0.0
        self._lock = threading.Lock()

    @classmethod
    def open(cls, root, cols: int, rows: int) -> "PtySession":
        """Start the shell as a session leader with the PTY as controlling terminal."""
        import fcntl
        import struct
        import termios
        master, slave = os.openpty()
        try:
            fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            proc = subprocess.Popen([sys.executable, "-c", BOOT, pick_shell(), "-i"], stdin=slave, stdout=slave,
                                    stderr=slave, cwd=str(root), env=child_env(), close_fds=True,
                                    start_new_session=True)
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        os.set_blocking(master, False)
        return cls(master, proc)

    def resize(self, cols: int, rows: int) -> None:
        """Tell the shell the window size changed."""
        import fcntl
        import struct
        import termios
        if not self.closed:
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def write(self, data: str) -> None:
        """Send keystrokes to the shell."""
        if not self.closed:
            try:
                os.write(self.master, data.encode("utf-8"))
            except (BlockingIOError, OSError):
                pass

    def read(self) -> str | None:
        """Read available output. None means the shell has exited."""
        try:
            chunk = os.read(self.master, 65536)
        except BlockingIOError:
            return ""
        except OSError:
            return None
        if not chunk:
            return None
        return self.decoder.decode(chunk)

    def terminate(self) -> None:
        """Hang up the process group, wait up to 2 s, then kill it. The master stays open (idempotent)."""
        with self._lock:
            if self._terminated:
                return
            self._terminated = True
        pid = self.proc.pid
        for sig in (signal.SIGHUP, signal.SIGKILL):
            try:
                os.killpg(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                self.proc.wait(2.0)
                break
            except subprocess.TimeoutExpired:
                continue

    def close(self) -> None:
        """Terminate the shell and close the master descriptor. Idempotent."""
        self.terminate()
        with self._lock:
            if self.closed:
                return
            self.closed = True
        try:
            os.close(self.master)
        except OSError:
            pass


class TerminalManager:
    """Tracks open sessions and implements the websocket endpoint."""

    def __init__(self, services) -> None:
        self.svc = services
        self.sessions: list[PtySession] = []
        self._opened_in_run = False
        self._lock = threading.Lock()

    def mark_run_start(self) -> None:
        """A factory run began: a terminal already open counts as open during the run."""
        with self._lock:
            self._opened_in_run = bool(self.sessions)

    def opened_during_run(self) -> bool:
        """True if a terminal was open at any point since the current run started."""
        with self._lock:
            return self._opened_in_run or bool(self.sessions and self.svc.factory.active)

    def close_all(self) -> None:
        """Close every session (shutdown or disconnect grace)."""
        with self._lock:
            sessions = list(self.sessions)
        for s in sessions:
            s.terminate()  # the handler sees EOF, closes the socket and the master

    async def _permit(self) -> str | None:
        """None when the terminal may open, else the refusal message."""
        mode = self.svc.settings.effective().settings.permissions.get("shell", "ask")
        if mode == "deny":
            return "shell is denied by permission settings"
        if mode == "allow" or "shell" in self.svc.session_allow:
            return None
        loop = asyncio.get_running_loop()
        answer = await loop.run_in_executor(None, self.svc.broker.ask,
                                            f"open terminal in {self.svc.server.config.workspace.root.name}")
        if answer == "always":
            self.svc.session_allow.add("shell")
        return None if answer in ("yes", "always") else "terminal was not approved"

    async def handler(self, request: web.Request) -> web.StreamResponse:
        if sys.platform == "win32":
            return web.json_response({"error": "not_supported", "message": "the terminal needs a POSIX system"},
                                     status=501)
        try:
            cols = int(request.query.get("cols", "80"))
            rows = int(request.query.get("rows", "24"))
        except ValueError:
            return web.json_response({"error": "invalid", "message": "cols and rows must be integers"}, status=400)
        if not (1 <= cols <= 500 and 1 <= rows <= 500):
            return web.json_response({"error": "invalid", "message": "cols and rows must be 1 to 500"}, status=400)
        if len(self.sessions) >= MAX_SESSIONS:
            return web.json_response({"error": "busy", "message": "too many terminals"}, status=429)
        refusal = await self._permit()
        if refusal:
            return web.json_response({"error": "denied", "message": refusal}, status=403)
        try:
            session = PtySession.open(self.svc.server.config.workspace.root, cols, rows)
        except OSError as exc:
            return web.json_response({"error": "pty_failed", "message": exc.strerror or "could not start"},
                                     status=500)
        with self._lock:
            self.sessions.append(session)
            if self.svc.factory.active:
                self._opened_in_run = True
        self.svc.hub.publish_ide("terminal_state", open=True)
        ws = web.WebSocketResponse(max_msg_size=65536, heartbeat=20, timeout=2.0)
        await ws.prepare(request)
        loop = asyncio.get_running_loop()
        done = asyncio.Event()
        outq: asyncio.Queue = asyncio.Queue()

        async def drain() -> None:
            while True:
                await self._send(ws, await outq.get())
                outq.task_done()

        def on_readable() -> None:
            text = session.read()
            if text is None:
                loop.remove_reader(session.master)
                done.set()
            elif text:
                outq.put_nowait({"t": "o", "d": text})

        loop.add_reader(session.master, on_readable)

        async def pump() -> None:
            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    continue
                try:
                    frame = json.loads(msg.data)
                    kind = frame["t"]
                    if kind == "i":
                        data = frame["d"]
                        if not isinstance(data, str) or len(data) > MAX_INPUT_CHARS:
                            continue
                        if session.bucket.allow():
                            session.write(data)
                        elif time.monotonic() - session._last_notice > 1.0:
                            session._last_notice = time.monotonic()
                            outq.put_nowait({"t": "n", "code": "rate_limited"})
                    elif kind == "r":
                        c, r = int(frame["cols"]), int(frame["rows"])
                        if 1 <= c <= 500 and 1 <= r <= 500:
                            session.resize(c, r)
                except (ValueError, KeyError, TypeError):
                    continue

        reader = asyncio.ensure_future(pump())
        waiter = asyncio.ensure_future(done.wait())
        drainer = asyncio.ensure_future(drain())
        try:
            await asyncio.wait({reader, waiter}, return_when=asyncio.FIRST_COMPLETED)
            if done.is_set() and not ws.closed:
                code = await loop.run_in_executor(None, self._exit_code, session)
                outq.put_nowait({"t": "x", "code": code})
                await asyncio.wait_for(outq.join(), 5)
        except asyncio.TimeoutError:
            pass
        finally:
            for t in (reader, waiter, drainer):
                t.cancel()
            try:
                loop.remove_reader(session.master)
            except (ValueError, OSError):
                pass
            await loop.run_in_executor(None, session.close)
            with self._lock:
                if session in self.sessions:
                    self.sessions.remove(session)
            self.svc.hub.publish_ide("terminal_state", open=bool(self.sessions))
            if not ws.closed:
                await ws.close()
        return ws

    @staticmethod
    def _exit_code(session: PtySession) -> int | None:
        try:
            return session.proc.wait(2)
        except subprocess.TimeoutExpired:
            return None

    @staticmethod
    async def _send(ws: web.WebSocketResponse, frame: dict) -> None:
        if not ws.closed:
            try:
                await ws.send_str(json.dumps(frame))
            except ConnectionResetError:
                pass
