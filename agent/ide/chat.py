"""Agent chat for the IDE: the existing AgentLoop on a worker thread, with browser permission prompts."""
from __future__ import annotations

import dataclasses
import itertools
import os
import threading
import uuid
from collections.abc import Callable

from agent import config, secrets
from agent.changelog import ChangeLog
from agent.context import ContextManager
from agent.factory.events import EventBus
from agent.factory.runner import FactoryRunner
from agent.ide.chatctx import MAX_MODEL_CHARS, build_context, with_context
from agent.loop import AgentLoop
from agent.permissions import PermissionGate
from agent.providers.fake import FakeProvider
from agent.providers.ollama import MODEL
from agent.tools import build_tools

MAX_TEXT = 8000


class PermissionBroker:
    """Turns the gate's confirm() calls into browser requests. Blocks the asking worker thread."""

    def __init__(self, publish: Callable[[str, dict], None], timeout_s: float = 120.0) -> None:
        self.publish, self.timeout_s = publish, timeout_s
        self._lock = threading.Lock()
        self._pending: dict[str, dict] = {}

    def ask(self, prompt: str) -> str:
        """Return "yes", "always" or "no". Timeout, disconnect and shutdown answer "no"."""
        rid = uuid.uuid4().hex[:12]
        entry: dict = {"event": threading.Event(), "answer": "no", "prompt": prompt[:500]}
        with self._lock:
            self._pending[rid] = entry
        self.publish("permission_request", {"request_id": rid, "prompt": entry["prompt"]})
        entry["event"].wait(self.timeout_s)
        with self._lock:
            self._pending.pop(rid, None)
        answer = entry["answer"]
        self.publish("permission_resolved", {"request_id": rid, "answer": answer})
        return answer

    def resolve(self, request_id: str, answer: str) -> None:
        """Answer a pending request. KeyError if unknown, ValueError for a bad answer."""
        if answer not in ("yes", "always", "no"):
            raise ValueError("answer must be yes, always or no")
        with self._lock:
            entry = self._pending[request_id]
            entry["answer"] = answer
        entry["event"].set()

    def deny_all(self) -> None:
        """Answer every pending request with "no" (disconnect, shutdown)."""
        with self._lock:
            entries = list(self._pending.values())
        for e in entries:
            e["answer"] = "no"
            e["event"].set()

    def pending(self) -> list[dict]:
        """Requests waiting for an answer."""
        with self._lock:
            return [{"request_id": rid, "prompt": e["prompt"]} for rid, e in self._pending.items()]


class ChatSession:
    """Runs one chat task at a time. Events use run_id chat-<n> on a per-task EventBus."""

    def __init__(self, services) -> None:
        self.svc = services
        self._counter = itertools.count(1)
        self._thread: threading.Thread | None = None
        self.cancel = threading.Event()
        self.current: str | None = None

    def running(self) -> bool:
        """True while a task thread is alive."""
        return self._thread is not None and self._thread.is_alive()

    def stop(self) -> None:
        """Ask the running task to stop at its next step."""
        self.cancel.set()

    def reset(self) -> None:
        """Forget nothing on the server (each task starts fresh); only refuses while a task runs."""
        if self.running():
            raise RuntimeError("busy")
    def start(self, text: str, review_mode: str, context: object = None, model: str | None = None) -> str:
        """Start a task and return its run id. Raises RuntimeError("busy"), ContextError or ValueError(message)."""
        workspace = self.svc.server.config.workspace
        block = build_context(workspace, context)
        if model is not None and model != "default":
            if not isinstance(model, str) or len(model) > MAX_MODEL_CHARS or model not in self.svc.settings.models():
                raise ValueError("unknown model; pick one from the list")
        else:
            model = None
        shown = text
        text = with_context(text, block)
        if not self.svc.activity.acquire(blocking=False):
            raise RuntimeError("busy")
        try:
            loaded = self.svc.settings.effective()
            settings = loaded.settings
            if model:
                settings = dataclasses.replace(settings, model=model)
            api_key = config.resolve_api_key(os.environ)
            chat_factory = self.svc.server.chat_provider_factory
            if chat_factory is not None:
                provider = chat_factory(settings, api_key)
            elif self.svc.server.config.stub:
                from agent.factory.stub_scripts import chat_script
                provider = FakeProvider(chat_script(workspace.root.name))
            elif (model or self.svc.server.config.overrides.get("model")) in (None, MODEL):
                provider = None
                if len(text) > 4000:
                    raise ValueError("Local goal and attachments exceed 4000 characters. Attach less or reference paths.")
            else:
                from agent.providers.litellm_provider import LiteLLMProvider
                if not settings.model:
                    raise ValueError("no model set; open Settings and choose a model")
                problem = LiteLLMProvider.preflight(settings.model, api_key, settings.api_base)
                if problem:
                    raise ValueError(problem)
                provider = LiteLLMProvider(settings.model, api_key, settings.api_base)
        except BaseException:
            self.svc.activity.release()
            raise
        run_id = f"chat-{next(self._counter)}"
        values = secrets.secret_values(os.environ, api_key)
        bus = EventBus(run_id, scrub=lambda s: secrets.scrub(s, values))
        bus.subscribe(lambda ev: self.svc.hub.publish_event(ev.to_json()))
        self.cancel = threading.Event()
        self.current = run_id
        bus.publish("chat_started", text=shown[:200], review_mode=review_mode, model=model, context=len(block) > 0)

        def worker() -> None:
            try:
                gate = PermissionGate(settings, self.svc.broker.ask, self.svc.session_allow, workspace)

                def emit(kind: str, msg: str) -> None:
                    if kind in ("warning", "error"):
                        bus.publish(kind, message=msg)

                def on_event(kind: str, data: dict) -> None:
                    if kind == "assistant":
                        bus.publish("agent_message", text=data["text"][:4000])
                    elif kind == "tool":
                        bus.publish("tool_call", **data)
                    elif kind == "result":
                        bus.publish("tool_result", **data)
                    elif kind == "context":
                        self.svc.last_usage = {"context_tokens": data["tokens"], "context_budget": data["budget"]}
                        bus.publish("context_usage", **data)
                    elif kind == "step":
                        bus.publish("step", **data)
                    elif kind == "usage":
                        bus.publish("usage", **data)

                if provider is None:
                    runner = FactoryRunner(
                        workspace, settings, mode="interactive", confirm=self.svc.broker.ask,
                        session_allow=self.svc.session_allow, hook_runner=self.svc.hooks, emit=emit,
                        on_event=on_event, cancel=self.cancel,
                        tool_wrapper=lambda tools, role, task, rid: self.svc.changes.wrap_tools(
                            tools, role, task, review_mode, run_id))
                    result = runner.run(text)
                    bus.publish("done", outcome=result.outcome, steps=result.steps, final_text=result.final_text)
                    return
                tools = {**build_tools(),
                         **(self.svc.mcp.all_tools() if getattr(self.svc, "mcp", None) else {})}
                loop = AgentLoop(provider, self.svc.changes.wrap_tools(tools, None, run_id, review_mode, run_id), workspace,
                                 settings, gate, ContextManager(provider, settings, lambda m: emit("warning", m)),
                                 ChangeLog(workspace), emit, cancel=self.cancel, on_event=on_event,
                                 skill_registry=getattr(self.svc, "skills", None),
                                 skill_index=(self.svc.skill_index()
                                              if getattr(self.svc, "skills", None) else ""),
                                 hook_runner=getattr(self.svc, "hooks", None))
                result = loop.run_task(text)
                bus.publish("done", outcome=result.outcome, steps=result.steps, final_text=result.final_text)
            except Exception:  # noqa: BLE001
                bus.publish("error", message="internal error")
                bus.publish("done", outcome="internal_error", steps=0, final_text=None)
            finally:
                self.svc.activity.release()

        self._thread = threading.Thread(target=worker, name=f"ide-{run_id}", daemon=True)
        self._thread.start()
        return run_id

    def join(self, timeout: float = 10.0) -> None:
        """Wait for the task thread (shutdown)."""
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout)
