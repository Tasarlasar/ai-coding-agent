"""The agent loop: model call, tool calls, results, repeat."""
from __future__ import annotations

import os
import re
import threading
import uuid
from dataclasses import dataclass
from typing import Callable

from agent.prompts import SYSTEM_PROMPT
from agent.providers import Provider, ProviderError
from agent.changelog import ChangeLog
from agent.config import Settings
from agent import secrets
from agent.context import ContextManager, estimate_tokens
from agent.permissions import PermissionGate
from agent.workspace import Workspace, WorkspaceError
from agent.tools import Tool, ToolContext, ToolResult, validate_args


@dataclass
class TaskResult:
    """Outcome of one task."""
    outcome: str  # done | step_limit | provider_error | interrupted | internal_error
    final_text: str | None
    steps: int


class AgentLoop:
    """Runs the model/tool loop for one task at a time."""
    def __init__(self, provider: Provider, tools: dict[str, Tool], workspace: Workspace,
                 settings: Settings, gate: PermissionGate, context: ContextManager,
                 changelog: ChangeLog, emit: Callable[[str, str], None], *,
                 system_prompt: str | None = None,
                 cancel: threading.Event | None = None,
                 on_event: Callable[[str, dict], None] | None = None,
                 skill_registry=None, skill_index: str = "",
                 hook_runner=None):
        self.provider = provider
        self.tools = tools
        self.workspace = workspace
        self.system_prompt = system_prompt
        self.cancel = cancel
        self.on_event = on_event
        self.skill_registry = skill_registry
        self.skill_index = skill_index
        self.hook_runner = hook_runner
        self.session_id = uuid.uuid4().hex[:12]
        if skill_registry is not None and "use_skill" not in tools:
            from agent.skills.tool import use_skill_tool
            tools = dict(tools)
            tools["use_skill"] = use_skill_tool(skill_registry)
            self.tools = tools
        self.ctx = ToolContext(workspace, settings, cancel=cancel)
        self.max_steps = settings.max_steps
        self.gate = gate
        self.context = context
        self.changelog = changelog
        self._log_warned = False
        self.emit = emit

    @property
    def schemas(self) -> list[dict]:
        """Derived from `self.tools` so a live tools-dict mutation is always reflected."""
        return [t.schema for t in self.tools.values()]

    def _notify(self, kind: str, data: dict) -> None:
        """Call on_event if set; a failing callback never affects the task."""
        if self.on_event is None:
            return
        try:
            self.on_event(kind, data)
        except Exception:  # noqa: BLE001
            pass

    def _cancelled(self) -> bool:
        return self.cancel is not None and self.cancel.is_set()

    def run_task(self, request: str) -> TaskResult:
        """Run one task to completion, a limit or an error, and return a TaskResult."""
        summary = self.changelog.project_summary()  # before begin_task, so it excludes this task
        self.changelog.begin_task(request)
        messages = self.context.start_task(self.system_prompt or SYSTEM_PROMPT, summary, request,
                                           skill_index=self.skill_index)
        if self.hook_runner is not None:
            self.hook_runner.fire("task_start",
                                  self._hook_payload("task_start", result=request[:200]))
        outcome, final_text, steps = "step_limit", None, 0
        pending: list = []
        try:
            for steps in range(1, self.max_steps + 1):
                if self._cancelled():
                    outcome = "cancelled"
                    break
                self._notify("step", {"n": steps})
                messages = self.context.prepare(messages)
                if self.on_event is not None:
                    self._notify("context", {"tokens": estimate_tokens(messages),
                                             "budget": getattr(self.ctx.settings, "context_budget_tokens", None)})
                try:
                    resp = self.provider.complete(messages, self.schemas)
                except ProviderError as exc:
                    self.emit("error", str(exc))
                    self._notify("error", {"message": str(exc)})
                    if self.hook_runner is not None:
                        self.hook_runner.fire("on_error",
                                               self._hook_payload("on_error", error=str(exc)))
                    outcome = "provider_error"
                    break
                self.context.note_usage(resp.usage_total_tokens)
                self._notify("usage", {"total_tokens": resp.usage_total_tokens})
                messages.append(self._assistant_message(resp))
                if resp.text:
                    self.emit("assistant", resp.text)
                    self._notify("assistant", {"text": resp.text})
                if not resp.tool_calls:
                    outcome, final_text = "done", resp.text
                    break
                pending = list(resp.tool_calls)
                while pending:
                    call = pending[0]
                    if self._cancelled():
                        outcome = "cancelled"
                        for rest in pending:
                            self.context.add_tool_result(messages, rest.id, "ERROR: cancelled")
                        pending = []
                        break
                    result = self._execute(call)
                    pending.pop(0)
                    self.emit("result", "ok" if result.ok else result.content[:100])
                    if self.on_event is not None:
                        preview = secrets.scrub(result.content[:4000], secrets.secret_values(os.environ))
                        self._notify("result", {"id": call.id, "ok": result.ok, "preview": preview})
                    self.context.add_tool_result(messages, call.id, result.content)
                # Hook snippets are injected only after the full batch of tool
                # results is contiguous: a user message between tool results
                # breaks the assistant tool_use -> tool_result pairing required
                # by Anthropic-style backends.
                if self.hook_runner is not None:
                    for snippet in self.hook_runner.pending_snippets():
                        self.context.inject_snippet(messages, snippet)
                if outcome == "cancelled":
                    break
            else:
                self.emit("error", f"stopped after {self.max_steps} steps")
        except KeyboardInterrupt:
            for call in pending:
                self.context.add_tool_result(messages, call.id, "ERROR: interrupted by user")
            outcome = "interrupted"
        except Exception:  # noqa: BLE001
            self.emit("error", "internal error")
            if self.hook_runner is not None:
                self.hook_runner.fire("on_error",
                                       self._hook_payload("on_error", error="internal error"))
            outcome = "internal_error"
        finally:
            if self.hook_runner is not None:
                self.hook_runner.fire(
                    "task_end", self._hook_payload("task_end", result=(final_text or "")[:200]))
            for line in self.changelog.end_task(final_text, outcome):
                self.emit("info", line)
            self._warn_log_error()
        return TaskResult(outcome, final_text, steps)

    def _warn_log_error(self) -> None:
        error = self.changelog.pop_error()
        if error and not self._log_warned:
            self._log_warned = True
            self.emit("warning", error)

    @staticmethod
    def _assistant_message(resp) -> dict:
        msg: dict = {"role": "assistant", "content": resp.text}
        if resp.tool_calls:
            msg["tool_calls"] = [{
                "id": tc.id, "type": "function",
                "function": {"name": tc.name,
                             "arguments": "{}" if "__parse_error" in tc.arguments else tc.raw_arguments},
            } for tc in resp.tool_calls]
        return msg

    def _display_target(self, args: dict) -> str:
        path = args.get("path")
        if isinstance(path, str) and path:
            try:
                return self.workspace.rel(self.workspace.resolve(path))
            except WorkspaceError:
                return path
        first = next((v for v in args.values() if isinstance(v, str)), "")
        return str(first)[:60] or str(args.get("command", ""))[:60]

    def _hook_payload(self, event: str, **kw) -> dict:
        from agent.hooks.events import build_payload
        return build_payload(self.session_id, event, workspace=str(self.workspace.root), **kw)

    def _execute(self, call) -> ToolResult:
        tool = self.tools.get(call.name)
        if tool is None:
            return ToolResult(False, f"ERROR: unknown tool {call.name}. Available: {', '.join(self.tools)}")
        if "__parse_error" in call.arguments:
            return ToolResult(False, "ERROR: bad arguments: arguments were not a valid JSON object")
        problem = validate_args(tool.schema, call.arguments)
        if problem:
            return ToolResult(False, f"ERROR: bad arguments: {problem}")
        target = self._display_target(call.arguments)
        self.emit("tool", f"-> {call.name} {target}".rstrip())
        self._notify("tool", {"id": call.id, "name": call.name, "target": target})
        force_ask = False
        if self.hook_runner is not None:
            decision = self.hook_runner.fire(
                "pre_tool_use", self._hook_payload("pre_tool_use", tool=call.name,
                                                   args=call.arguments),
                tool_name=call.name)
            if not decision.allow:
                return ToolResult(False, f"ERROR: {decision.block_reason}")
            force_ask = decision.force_ask
        allowed, message = self.gate.check(tool, call.arguments, force_ask=force_ask)
        if self.hook_runner is not None:
            record = getattr(self.gate, "last_decision", None)
            if record is not None:  # None = no decision was made (no event)
                self.hook_runner.fire(
                    "on_permission_decision",
                    self._hook_payload("on_permission_decision", tool=call.name,
                                       decision=record.get("decision"),
                                       key=record.get("key", ""),
                                       server=record.get("server")),
                    tool_name="")
        if not allowed:
            return ToolResult(False, message)
        try:
            result = tool.run(call.arguments, self.ctx)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(False, f"ERROR: {type(exc).__name__}: {exc}")
        if self.hook_runner is not None:
            self.hook_runner.fire(
                "post_tool_use",
                self._hook_payload("post_tool_use", tool=call.name, result=result.content),
                tool_name=call.name)
        self._log(tool, call.arguments, result)
        return result

    def _log(self, tool: Tool, args: dict, result: ToolResult) -> None:
        """Feed the change log. Only successful write/edit calls are logged; shell text never is."""
        if tool.category in ("write", "edit") and result.ok:
            rel = self.workspace.rel(self.workspace.resolve(args["path"]))
            self.changelog.record(tool.category, rel, args.get("reason"))
        elif tool.category == "shell":
            match = re.match(r"exit_code: (-?\d+)", result.content)
            self.changelog.record_verification(str(args.get("command", "")),
                                               int(match.group(1)) if match and result.ok else -1)
        self._warn_log_error()
