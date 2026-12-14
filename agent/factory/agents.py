"""Run one role agent: the existing AgentLoop with a role prompt, tools, scope and metered provider."""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from agent.changelog import ChangeLog
from agent.config import Settings
from agent.context import ContextManager
from agent.factory.config import (FactorySettings, ModelSpec, resolve_api_key, resolve_role_model,
                                  role_settings)
from agent.factory.roles import ROLES, RoleSpec


def effective_role(role: str, fs: FactorySettings) -> RoleSpec:
    """The RoleSpec for `role` with global-config `mcp_tools`/`skills` overrides applied.

    Overrides replace the code defaults (a role gets exactly the enumerated names).
    """
    spec = ROLES[role]
    entry = fs.roles.get(role) or {}
    if "mcp_tools" not in entry and "skills" not in entry:
        return spec
    import dataclasses
    return dataclasses.replace(
        spec,
        mcp_tools=tuple(entry.get("mcp_tools", spec.mcp_tools)),
        skills=tuple(entry.get("skills", spec.skills)),
    )
from agent.factory import errors
from agent.factory.provider_wrap import MeteredProvider
from agent.factory.recorder import MetricsRecorder
from agent.factory.retry import Clock, RetryPolicy
from agent.factory.roles import ROLES, ScopeContext
from agent.factory.scopes import ScopeChecker
from agent.factory.store import RunStore
from agent.factory.stub_scripts import AgentCall
from agent.factory.tools_for_role import tools_for_role
from agent.loop import AgentLoop
from agent.permissions import PermissionGate
from agent.providers import Provider
from agent.workspace import Workspace

ProviderFactory = Callable[[AgentCall], Provider]
MAX_REQUEST_CHARS = 30000


def litellm_provider_factory(call: AgentCall) -> Provider:
    """Default factory: a LiteLLM provider for the role's resolved model and endpoint."""
    from agent.providers.litellm_provider import LiteLLMProvider
    spec: ModelSpec = call.spec  # type: ignore[assignment]
    return LiteLLMProvider(spec.model, call.api_key, spec.api_base)


@dataclass
class RunContext:
    """Everything shared by the agents of one run."""
    workspace: Workspace
    base_settings: Settings
    fs: FactorySettings
    store: RunStore
    bus: object
    recorder: MetricsRecorder
    provider_factory: ProviderFactory
    cancel: threading.Event
    clock: Clock
    confirm: Callable[[str], str]
    session_allow: set
    limiter: threading.BoundedSemaphore
    max_steps_explicit: bool = False
    stub: bool = False
    spacer: object = None  # CallSpacer shared by all agents of the run
    # optional (tools, role, node_id, run_id) -> tools; the IDE uses it to capture write/edit before/after text
    tool_wrapper: Callable[[dict, str, str, str], dict] | None = None
    # session-level registries threaded in by the CLI/IDE entrypoints (msh slices)
    mcp_registry: object = None
    skill_registry: object = None
    hook_runner: object = None
    rng: random.Random = field(default_factory=random.Random)
    confirm_lock: threading.Lock = field(default_factory=threading.Lock)
    scope_log: list = field(default_factory=list)
    _scope_lock: threading.Lock = field(default_factory=threading.Lock)

    def note_scope(self, node_id: str, patterns: tuple, start: float, end: float | None) -> None:
        """Remember which paths a node could write and when (used by the shell audit window)."""
        with self._scope_lock:
            self.scope_log = [e for e in self.scope_log if not (e[0] == node_id and e[2] == start)]
            self.scope_log.append((node_id, tuple(patterns), start, end))

    def scopes_in_window(self, start: float, end: float) -> list[tuple]:
        """Patterns of every node that overlapped the window."""
        with self._scope_lock:
            return [p for (_, pats, s, e) in self.scope_log for p in [pats]
                    if s <= end and (e is None or e >= start)]

    def skill_prompt(self, spec_role) -> str:
        """The role prompt plus the bodies of its declared skills (instructions upfront)."""
        prompt = spec_role.prompt
        if self.skill_registry is not None and spec_role.skills:
            parts = []
            for name in spec_role.skills:
                skill = self.skill_registry.get(name)
                if skill is not None:
                    parts.append(f"## Skill: {skill.name}\n\n{self.skill_registry.body(skill)}")
            if parts:
                prompt = f"{prompt}\n\n" + "\n\n".join(parts)
        return prompt

    def skill_index_for(self, spec_role) -> str:
        """The always-included index (empty string when there is no registry)."""
        if self.skill_registry is None:
            return ""
        return self.skill_registry.index_snippet()


@dataclass
class AgentOutcome:
    """Outcome of one agent run."""
    ok: bool
    outcome: str
    error: str | None = None
    final_text: str | None = None


def change_log_path(store: RunStore, node_id: str) -> Path:
    """Per-node change log file inside the run directory."""
    return store.dir / "changes" / (node_id.replace(":", "_") + ".log")


def run_role_agent(rc: RunContext, role: str, node_id: str, task_line: str, slice_text: str,
                   owns: tuple = (), stage: str = "", author_run: int = 1, extra: str = "") -> AgentOutcome:
    """Run `role` on a fresh context. Returns ok only when the loop finished normally."""
    if rc.cancel.is_set():
        return AgentOutcome(False, "cancelled", "cancelled")
    spec_role = effective_role(role, rc.fs)
    spec = resolve_role_model(role, rc.fs, rc.base_settings, rc.max_steps_explicit)
    try:
        api_key = None if rc.stub else resolve_api_key(spec, rc.base_settings)
    except Exception as exc:  # noqa: BLE001
        return AgentOutcome(False, "config_error", str(exc))
    settings = role_settings(rc.base_settings, spec)
    warned: set[str] = set()
    def budget() -> str | None:
        """Error text when the role or run token budget is used up; one warning event at 80%."""
        for label, used, limit in ((role, rc.recorder.role_tokens(role), spec.token_budget),
                                   ("run", rc.recorder.total_tokens(), rc.fs.token_budget)):
            if not limit:
                continue
            if used >= limit:
                return f"token budget exceeded for {label} ({used}/{limit})"
            if used >= limit * 0.8 and label not in warned:
                warned.add(label)
                rc.bus.publish("warning", role=role, task_id=node_id,
                               message=f"token budget for {label} is at {used}/{limit}")
        return None
    call = AgentCall(role, node_id, author_run, rc.store.run_id, spec, api_key)
    inner = rc.provider_factory(call)
    provider = MeteredProvider(
        inner, role, node_id, spec.model, rc.limiter,
        RetryPolicy(rc.fs.backoff_retries, rc.fs.backoff_base_s, rc.fs.backoff_max_s),
        rc.clock, rc.rng, rc.recorder, rc.bus, rc.cancel, budget, rc.spacer, stage)
    patterns = spec_role.scopes(ScopeContext(rc.store.run_id, tuple(owns), stage))
    scope = ScopeChecker(role, patterns, rc.bus, node_id)
    prefix = f"[{role} {node_id}] "

    def confirm(prompt: str) -> str:
        with rc.confirm_lock:
            return rc.confirm(prefix + prompt)

    gate = PermissionGate(settings, confirm, rc.session_allow, rc.workspace, scope=scope)
    context = ContextManager(provider, settings,
                             lambda msg: rc.bus.publish("warning", role=role, task_id=node_id, message=msg))
    changelog = ChangeLog(rc.workspace, role=role, node_id=node_id, path=change_log_path(rc.store, node_id),
                          summary_recent=False)

    def emit(kind: str, text: str) -> None:
        if kind == "error" and rc.cancel.is_set():
            return
        if kind in ("warning", "error"):
            rc.bus.publish(kind, role=role, task_id=node_id, message=text)

    def on_event(kind: str, data: dict) -> None:
        if kind == "assistant":
            rc.bus.publish("agent_message", role=role, task_id=node_id, text=data["text"][:2000])
        elif kind == "tool":
            rc.bus.publish("tool_call", role=role, task_id=node_id, **data)
        elif kind == "result":
            rc.bus.publish("tool_result", role=role, task_id=node_id, **data)
        elif kind == "context":
            rc.bus.publish("context_usage", role=role, task_id=node_id, **data)

    tools = tools_for_role(spec_role, rc.store, rc.bus, node_id,
                           mcp_registry=rc.mcp_registry, skill_registry=rc.skill_registry)
    if rc.tool_wrapper is not None:
        tools = rc.tool_wrapper(tools, role, node_id, rc.store.run_id)
    loop = AgentLoop(provider, tools, rc.workspace, settings,
                     gate, context, changelog, emit,
                     system_prompt=rc.skill_prompt(spec_role), cancel=rc.cancel,
                     on_event=on_event, skill_registry=rc.skill_registry,
                     skill_index=rc.skill_index_for(spec_role),
                     hook_runner=rc.hook_runner)
    where = ", ".join(patterns) or "(none)"
    request = (f"{task_line}\n\nGround truth (read-only):\n{slice_text}\n\nFiles you may write: {where}"
               + (f"\n\n{extra}" if extra else ""))[:MAX_REQUEST_CHARS]
    start = time.monotonic()
    rc.note_scope(node_id, patterns, start, None)
    try:
        result = loop.run_task(request)
    finally:
        rc.note_scope(node_id, patterns, start, time.monotonic())
    if result.outcome == "done":
        return AgentOutcome(True, "done", None, result.final_text)
    if result.outcome == "cancelled" or rc.cancel.is_set():
        return AgentOutcome(False, "cancelled", "cancelled")
    if provider.budget_hit:
        return AgentOutcome(False, "token_budget", f"token_budget: {provider.budget_hit}")
    reasons = {"provider_error": "provider error", "step_limit": f"stopped after {settings.max_steps} steps",
               "internal_error": "internal error"}
    reason = reasons.get(result.outcome, result.outcome)
    code = getattr(provider.last_error, "code", None)
    coded = errors.from_outcome(result.outcome, reason, code)
    return AgentOutcome(False, result.outcome, coded or reason)
