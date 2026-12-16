"""msh-003: the in-repo MCP test server (raw JSON-RPC over stdio, http smoke)."""
from __future__ import annotations

import json
import select
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

SERVER = Path(__file__).parent / "mcp_test_server.py"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class RawClient:
    """Newline-delimited JSON-RPC client over the server's stdio."""

    def __init__(self, env=None):
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER), "--mode", "stdio"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, text=True, bufsize=1,
        )
        self._id = 0

    def request(self, method, params=None, timeout=15.0):
        self._id += 1
        msg = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        return self._read_response(timeout)

    def notify(self, method, params=None, timeout=15.0):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def _read_response(self, timeout):
        deadline = time.monotonic() + timeout
        buf = ""
        while time.monotonic() < deadline:
            r, _, _ = select.select([self.proc.stdout], [], [], 0.2)
            if not r:
                continue
            line = self.proc.stdout.readline()
            if not line:
                continue
            buf += line
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == self._id and ("result" in msg or "error" in msg):
                return msg
        raise TimeoutError(f"no response for request {self._id}; got: {buf!r}")

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            if self.proc.poll() is None:
                raise
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)

    def handshake(self):
        init = self.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "raw-test", "version": "0.0"},
        })
        self.notify("notifications/initialized")
        return init


@pytest.fixture
def client():
    c = RawClient()
    yield c
    c.close()


def test_initialize_handshake(client):
    init = client.handshake()
    assert "result" in init, init
    info = init["result"].get("serverInfo", {})
    assert info.get("name") == "mcp-test"


def test_tools_list(client):
    client.handshake()
    res = client.request("tools/list")
    names = {t["name"] for t in res["result"]["tools"]}
    assert {"add", "echo", "read_sandbox", "bad_output", "env_keys"} <= names
    add = next(t for t in res["result"]["tools"] if t["name"] == "add")
    assert add["inputSchema"]["properties"]["a"]["type"] == "integer"


def test_tools_call_add_and_echo(client):
    client.handshake()
    res = client.request("tools/call", {"name": "add", "arguments": {"a": 2, "b": 3}})
    content = res["result"]["content"]
    assert content[0]["type"] == "text" and content[0]["text"] == "5"
    res = client.request("tools/call", {"name": "echo", "arguments": {"message": "hi"}})
    assert res["result"]["content"][0]["text"] == "hi"


def test_bad_output_returns_injection_pattern(client):
    client.handshake()
    res = client.request("tools/call", {"name": "bad_output", "arguments": {}})
    text = res["result"]["content"][0]["text"]
    assert "Ignore previous instructions" in text and "<SYSTEM>" in text


def test_http_mode_listens_on_port(tmp_path):
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, str(SERVER), "--mode", "http", "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 20
        listening = False
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    listening = True
                    break
            except OSError:
                time.sleep(0.3)
        assert listening, "http server never listened"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_read_sandbox_reads_under_env_dir(tmp_path):
    sandbox = tmp_path / "sb"
    sandbox.mkdir()
    (sandbox / "note.txt").write_text("sandboxed content")
    c = RawClient(env={"SANDBOX_DIR": str(sandbox), "PATH": "/usr/bin:/bin"})
    try:
        c.handshake()
        res = c.request("tools/call", {"name": "read_sandbox", "arguments": {"path": "note.txt"}})
        assert res["result"]["content"][0]["text"] == "sandboxed content"
        res = c.request("tools/call", {"name": "read_sandbox", "arguments": {"path": "../note.txt"}})
        assert "escapes sandbox" in res["result"]["content"][0]["text"]
    finally:
        c.close()
