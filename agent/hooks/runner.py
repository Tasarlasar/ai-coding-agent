"""HookRunner: shell + prompt actions, fail-closed pre hooks, fail-open post hooks.

Semantics (design Part 3):
- `pre_tool_use` / `pre_factory_stage` are fail-CLOSED: exit 2 blocks with
  the stderr reason, any other exit or a timeout blocks with a failure
  reason; exit 0 with `{"decision": "ask"}` on stdout forces a permission
  prompt; plain exit 0 allows.
- Everything else is fail-OPEN: failures log WARNING and never change a
  result; stdout/snippets queue as prompt snippets.
- Shell hooks run with `Popen(shell=False, start_new_session=...)`, the
  JSON payload on stdin, secrets stripped from the environment, and the
  process group killed on timeout.
- An aggregate 15 s budget caps the combined wall time of a single
  `fire("pre_*")` call; a hook that would start after the deadline is
  skipped with a WARNING and treated as allow.
- A `threading.local` depth counter makes `fire` non-reentrant; the
  module-level `_writing_config` flag makes config writers silent.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from agent import secrets
from agent.hooks.config import HookConfig
from agent.hooks.events import MATCHLESS_EVENTS, PRE_EVENTS, build_payload, matches

log = logging.getLogger(__name__)

#: Set by the Python config writers while they write hook/mcp config files;
#: `fire()` no-ops for every event while it is true.
_writing_config = threading.Event()

from agent.context import SNIPPET_CAP  # noqa: E402 — shared constant (design Part 3)

STDOUT_CAP = 4000
STDERR_FOR_REASON = 200
PRE_BUDGET_S = 15.0
KILL_GRACE_S = 2.0


@dataclass
class HookDecision:
    """What one `fire()` decided: allow/block, block reason, snippets, force-ask."""
    allow: bool = True
    block_reason: str = ""
    snippets: list[str] = field(default_factory=list)
    force_ask: bool = False


def writing_config() -> Any:
    """Context manager marking a config write so no hook fires on it."""
    return _writing_config_marker()


class _writing_config_marker:
    def __enter__(self):
        _writing_config.set()
        return self

    def __exit__(self, *exc):
        _writing_config.clear()
        return False


class HookRunner:
    """Runs the configured hooks for one workspace and session."""

    def __init__(self, hooks: Iterable[HookConfig], workspace, session_id: str,
                 on_invoked=None) -> None:
        self.hooks = list(hooks)
        self.workspace = Path(getattr(workspace, "root", workspace))
        self.session_id = session_id
        self._on_invoked = on_invoked  # optional per-hook observability callback
        self._depth = threading.local()
        self._pending: list[str] = []
        self._lock = threading.Lock()

    # ---- selection ----

    def _matching(self, event: str, tool_name: str, stage: str) -> list[HookConfig]:
        name = tool_name or stage or ""
        out = []
        for hook in self.hooks:
            if hook.event != event:
                continue
            if event in MATCHLESS_EVENTS or matches(hook.match, name):
                out.append(hook)
        return out

    # ---- execution ----

    def _hook_env(self, hook: HookConfig) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not secrets.secret_name(k)}
        for key, template in hook.env.items():
            value = template
            if template.startswith("${") and template.endswith("}"):
                value = os.environ.get(template[2:-1], "")
                if not value:
                    log.warning("hook '%s': env var %s is not set; empty", hook.id, template)
            env[key] = value
        return env

    def _run_shell(self, hook: HookConfig, payload: Mapping) -> tuple[int | None, str, str]:
        """Run one shell hook; returns (exit_code|None on timeout, stdout<=4000, stderr)."""
        try:
            stdin = json.dumps(payload) + "\n"
        except Exception:  # noqa: BLE001 — payload must serialize
            stdin = "{}\n"
        try:
            proc = subprocess.Popen(
                list(hook.command), shell=False,
                cwd=hook.cwd or str(self.workspace),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=self._hook_env(hook),
                start_new_session=(sys.platform != "win32"),
            )
        except OSError as exc:
            return 127, "", f"spawn failed: {exc}"
        try:
            out, err = proc.communicate(input=stdin.encode("utf-8"), timeout=hook.timeout_s)
        except subprocess.TimeoutExpired:
            _kill_group(proc.pid)
            try:
                out, err = proc.communicate(timeout=KILL_GRACE_S)
            except subprocess.TimeoutExpired:
                out, err = b"", b""
            return None, _decode(out)[:STDOUT_CAP], _decode(err)
        return proc.returncode, _decode(out)[:STDOUT_CAP], _decode(err)

    # ---- the one public entry point ----

    def fire(self, event: str, payload: Mapping, tool_name: str = "",
             stage: str = "") -> HookDecision:
        """Run every matching hook for `event` and collect the decision."""
        if _writing_config.is_set():
            log.debug("hooks: event %s suppressed while config is being written", event)
            return HookDecision()
        depth = getattr(self._depth, "value", 0)
        if depth > 0:
            return HookDecision()  # reentrant fire: skip silently (depth cap 1)
        self._depth.value = depth + 1
        try:
            return self._fire(event, payload, tool_name, stage)
        finally:
            self._depth.value = 0

    def _fire(self, event: str, payload: Mapping, tool_name: str,
              stage: str) -> HookDecision:
        decision = HookDecision()
        is_pre = event in PRE_EVENTS
        budget_deadline = time.monotonic() + PRE_BUDGET_S if is_pre else None
        for hook in self._matching(event, tool_name, stage):
            if budget_deadline is not None and time.monotonic() > budget_deadline:
                log.warning("%s hook '%s' skipped: hook budget exhausted", event, hook.id)
                self._note_invoked(hook, event, tool_name or stage, "skipped", 0.0)
                continue  # budget trade: skipped pre hook is treated as allow
            started = time.monotonic()
            try:
                if hook.action == "prompt":
                    self._prompt_action(hook, payload, decision)
                    self._note_invoked(hook, event, tool_name or stage, "snippet",
                                       time.monotonic() - started)
                    continue
                code, out, err = self._run_shell(hook, payload)
                log.debug("hook '%s' (%s) exit %s", hook.id, event, code)
                if is_pre and code == 2:
                    outcome_word = "block"
                else:
                    outcome_word = "allow" if code == 0 else "error"
                self._note_invoked(hook, event, tool_name or stage, outcome_word,
                                   time.monotonic() - started)
                if is_pre:
                    if code == 0:
                        ask = _asks(out)
                        if ask:
                            decision.force_ask = True
                    elif code == 2:
                        decision.allow = False
                        decision.block_reason = (f"blocked by hook '{hook.id}': "
                                                 f"{err.strip()[:STDERR_FOR_REASON] or 'no reason given'}")
                        break
                    else:
                        if code is None:
                            decision.allow = False
                            decision.block_reason = (f"pre hook '{hook.id}' timed out "
                                                     f"after {hook.timeout_s:.0f}s")
                        else:
                            decision.allow = False
                            decision.block_reason = (f"pre hook '{hook.id}' failed "
                                                     f"(exit {code})")
                        break
                else:
                    # fail-open observational event: a successful hook's
                    # stdout becomes a snippet; a failed one only warns
                    text = out.strip()
                    if code == 0 and text:
                        self._queue_snippet(text, decision)
            except Exception as exc:  # noqa: BLE001 — a hook must never crash the caller
                self._note_invoked(hook, event, tool_name or stage, "error",
                                   time.monotonic() - started)
                if is_pre:
                    decision.allow = False
                    decision.block_reason = f"pre hook '{hook.id}' raised {exc!r}"
                    break
                log.warning("hook '%s' (%s) failed open: %s", hook.id, event, exc)
        return decision

    def _note_invoked(self, hook: HookConfig, event: str, target: str,
                      outcome: str, duration_s: float) -> None:
        """Per-hook observability (used by the IDE's hook_invoked events)."""
        if self._on_invoked is None:
            return
        try:
            self._on_invoked({
                "event": event,
                "hook_id": hook.id,
                "target": target,
                "decision": outcome,  # allow | block | error | snippet | skipped
                "duration_ms": round(duration_s * 1000, 1),
            })
        except Exception:  # noqa: BLE001 — observability must never break a hook
            log.debug("hook observer failed", exc_info=True)

    def _prompt_action(self, hook: HookConfig, payload: Mapping,
                       decision: HookDecision) -> None:
        text = hook.snippet
        if hook.command:
            _code, out, _err = self._run_shell(hook, payload)
            text = (out.strip() + "\n\n" + text) if out.strip() else text
        self._queue_snippet(text, decision)

    def _queue_snippet(self, text: str, decision: HookDecision) -> None:
        snippet = text[:SNIPPET_CAP]
        if len(text) > SNIPPET_CAP:
            snippet += f"\n[snippet truncated at {SNIPPET_CAP} chars]"
        with self._lock:
            self._pending.append(snippet)
        decision.snippets.append(snippet)

    # ---- drain / shutdown ----

    def pending_snippets(self) -> list[str]:
        """Return and clear the queued prompt snippets, in hook-priority order."""
        with self._lock:
            out = list(self._pending)
            self._pending.clear()
        return out

    def close(self) -> None:
        """Shutdown hook (subprocesses are synchronous, so a no-op today)."""
        with self._lock:
            self._pending.clear()


# ---- helpers ----

def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (AttributeError, ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""


def _asks(stdout: str) -> bool:
    try:
        parsed = json.loads(stdout)
    except (json.JSONDecodeError, ValueError):
        return False
    return isinstance(parsed, dict) and parsed.get("decision") == "ask"
