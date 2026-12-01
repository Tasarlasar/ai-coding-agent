"""Hosts FactoryRunner for the IDE: start, stop, resume, checkpoints and live snapshots."""
from __future__ import annotations

import threading
from typing import Any

from agent.config import ConfigError
from agent.factory import iterate
from agent.factory.agents import litellm_provider_factory
from agent.factory.config import resolve_api_key, resolve_role_model
from agent.factory.roles import ROLES
from agent.factory.stacks import apply_stack
from agent.factory.runner import FactoryRunner, RunHandle
from agent.factory.store import UserTouched
from agent.ide import runs

STUB_GRANT = {"write", "edit", "shell"}
MAX_IDEA = 4000


class FactoryService:
    """One factory run at a time per server."""

    def __init__(self, services) -> None:
        self.svc = services
        self.runner: FactoryRunner | None = None
        self.handle: RunHandle | None = None
        self.user_touched: UserTouched | None = None
        self._watcher: threading.Thread | None = None

    @property
    def active(self) -> bool:
        """True while a run is going."""
        return self.handle is not None and not self.handle.done

    def note_user_change(self, rel: str) -> None:
        """A human edit during a run must not trip the shell audit."""
        if self.active and self.user_touched is not None:
            self.user_touched.add(rel)

    def start(self, idea: str = "", concurrency: int | None = None, debug_rounds: int | None = None,
              yes_checkpoints: bool = False, resume: str | None = None, review_mode: str = "supervised",
              stack: str = "auto", change_request: str = "", iterate_of: str | None = None) -> str:
        """Start or resume a run and return its id. Raises RuntimeError("busy") or ValueError(message)."""
        idea = (idea or "").strip()
        change_request = (change_request or "").strip()
        if change_request:
            if resume is not None:
                raise ValueError("a change request starts a new run")
            if len(change_request) > MAX_IDEA:
                raise ValueError(f"the change request is too long (limit {MAX_IDEA} characters)")
            base_run, problem = iterate.pick_base(self.svc.server.config.workspace.root, iterate_of)
            if problem:
                raise ValueError(problem)
            iterate_of, idea = base_run, ""
        if review_mode not in ("supervised", "auto"):
            raise ValueError("review mode must be supervised or auto")
        if resume is None and not idea and not change_request:
            raise ValueError("an idea is required")
        if len(idea) > MAX_IDEA:
            raise ValueError(f"the idea is too long (limit {MAX_IDEA} characters)")
        if stack != "auto" and resume is None and not change_request:
            idea = apply_stack(idea, stack)
        if resume is not None:
            runs.run_dir(self.svc.server.config.workspace, resume)
        if not self.svc.activity.acquire(blocking=False):
            raise RuntimeError("busy")
        try:
            cfg = self.svc.server.config
            loaded = self.svc.settings.effective()
            base = loaded.settings
            fs, _ = self.svc.settings.factory_settings()
            if concurrency is not None or debug_rounds is not None:
                from agent.factory.config import load_factory_settings
                fs, _ = load_factory_settings(cfg.workspace.root, {
                    "concurrency": concurrency, "debug_max_rounds": debug_rounds})
            explicit = loaded.sources.get("max_steps") != "default"
            session_allow = self.svc.session_allow
            if cfg.stub:
                from agent.factory.stub_scripts import StubProviderFactory
                factory = self.svc.server.provider_factory or StubProviderFactory(
                    iterate_cr=iterate.peek_next_cr(cfg.workspace.root) if change_request else None)
                session_allow = set(STUB_GRANT)
            else:
                factory = self.svc.server.provider_factory or litellm_provider_factory
                if self.svc.server.provider_factory is None:
                    from agent.providers.litellm_provider import LiteLLMProvider
                    for role in ROLES:
                        spec = resolve_role_model(role, fs, base, explicit)
                        try:
                            key = resolve_api_key(spec, base)
                        except ConfigError as exc:
                            raise ValueError(f"{role}: {exc}") from None
                        problem = (f"{role}: no model set; open Settings" if not spec.model
                                   else LiteLLMProvider.preflight(spec.model, key, spec.api_base))
                        if problem:
                            raise ValueError(problem)
            self.user_touched = UserTouched()
            runner = FactoryRunner(
                cfg.workspace, base, fs, factory, idea, resume=resume, confirm=self.svc.broker.ask,
                session_allow=session_allow, auto_checkpoints=yes_checkpoints, stub=cfg.stub,
                user_touched=self.user_touched, terminal_active=self.svc.terminal_active,
                max_steps_explicit=explicit, iterate_of=iterate_of if change_request else None,
                change_request=change_request,
                mcp_registry=getattr(self.svc, "mcp", None),
                skill_registry=getattr(self.svc, "skills", None),
                hook_runner=getattr(self.svc, "hooks", None),
                tool_wrapper=lambda tools, role, node_id, run_id: self.svc.changes.wrap_tools(
                    tools, role, node_id, review_mode, run_id))
        except BaseException:
            self.svc.activity.release()
            raise
        self.runner = runner
        self.svc.terminal.mark_run_start()
        runner.bus.subscribe(lambda ev: self.svc.hub.publish_event(ev.to_json()))
        runner.bus.subscribe(self._note_commit)
        self.handle = runner.start()
        handle = self.handle

        def finish() -> None:
            try:
                handle.wait()
            finally:
                self.svc.activity.release()
                self.svc.hub.publish_event({"seq": 0, "ts": "", "run_id": runner.store.run_id,
                                            "type": "factory_idle", "role": None, "task_id": None,
                                            "stage": None, "data": {}})

        self._watcher = threading.Thread(target=finish, name="ide-factory-watch", daemon=True)
        self._watcher.start()
        return runner.store.run_id

    def _note_commit(self, ev) -> None:
        """A task commit marks its change records, so the diff view can warn that a reject will not undo the commit."""
        if ev.type == "git_commit" and ev.task_id:
            self.svc.changes.mark_committed(ev.run_id, ev.task_id, list(ev.data.get("files", [])), str(ev.data.get("sha", "")))
    def stop(self) -> None:
        """Cancel the running factory (idempotent)."""
        if self.handle is not None and not self.handle.done:
            self.handle.cancel("stopped by user")

    def set_paused(self, paused: bool) -> bool:
        """Pause (stop starting new nodes; running ones finish) or continue. False when no run is active."""
        if not self.active or self.runner is None:
            return False
        self.runner.set_paused(paused)
        return True
    def resolve_checkpoint(self, checkpoint_id: str, action: str, note: str = "") -> None:
        """Approve, reject (with a note) or abort. KeyError if unknown, ValueError if invalid."""
        if self.runner is None:
            raise KeyError(checkpoint_id)
        self.runner.checkpoints.resolve(checkpoint_id, action, note)

    def pending_checkpoints(self) -> list[dict]:
        """Checkpoints waiting for the user."""
        if self.runner is None or not self.active:
            return []
        return [{"checkpoint_id": p.id, "stage": p.stage, "artifacts": list(p.artifacts),
                 "summary": p.summary, "can_reject": p.can_reject}
                for p in self.runner.checkpoints.pending()]

    def snapshot(self) -> dict | None:
        """Live state of the current or last run, built from its event ring and recorder."""
        runner = self.runner
        if runner is None:
            return None
        events = runner.bus.since(0)
        nodes: list[dict] = []
        debug: dict[str, Any] = {"round": 0, "max": runner.fs.debug_max_rounds}
        stages = list(runner.fs.stages)
        for ev in events:
            if ev.type == "graph_updated":
                nodes = list(ev.data.get("nodes", []))
            elif ev.type == "debug_round":
                debug["round"] = ev.data.get("round", debug["round"])
        extras = runner.store.extras()
        done = self.handle is not None and self.handle.done
        state = runner.result.outcome if done and runner.result else str(extras.get("state", "running"))
        return {"run_id": runner.store.run_id, "state": state, "nodes": nodes, "stages": stages, "debug": debug,
                "pending_checkpoints": self.pending_checkpoints(), "metrics": runner.recorder.totals(),
                "live": not done, "paused": self.runner.paused.is_set(), "idea": runner.idea[:200],
                "summary": runner.result.summary if done and runner.result else None,
                "last_seq": runner.bus.last_seq()}

    def close(self) -> None:
        """Cancel and join (server shutdown)."""
        self.stop()
        if self.handle is not None:
            self.handle.wait(10)

