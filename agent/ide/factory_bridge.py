"""Keep model inference off the IDE event loop and serialize chat and goals."""
from __future__ import annotations

import threading

from agent.factory.runner import FactoryRunner
from agent.factory.stub_scripts import goal_script
from agent.providers.fake import FakeProvider


class FactoryService:
    def __init__(self, services):
        self.svc = services
        self.runner = None
        self.worker = None

    @property
    def active(self):
        return self.worker is not None and self.worker.is_alive()

    def start(self, idea, mode="autonomous", review_mode="supervised"):
        if not self.svc.activity.acquire(blocking=False):
            raise RuntimeError("busy")
        try:
            cfg = self.svc.server.config
            factory = self.svc.server.provider_factory
            provider = factory() if factory else (FakeProvider(goal_script()) if cfg.stub else None)
            runner = FactoryRunner(
                cfg.workspace, self.svc.settings.effective().settings, provider, mode=mode,
                confirm=self.svc.broker.ask, session_allow=self.svc.session_allow,
                hook_runner=self.svc.hooks,
                tool_wrapper=lambda tools, role, task, rid: self.svc.changes.wrap_tools(
                    tools, role, task, review_mode, rid))
            runner.bus.subscribe(self._event)
            self.runner = runner
            self.worker = threading.Thread(target=self._run, args=(runner, idea), daemon=True)
            self.worker.start()
            return runner.store.run_id
        except BaseException:
            self.svc.activity.release()
            raise

    def _event(self, ev):
        if ev.type == "context_usage":
            self.svc.last_usage = {"context_tokens": ev.data["tokens"], "context_budget": ev.data["budget"]}
        self.svc.hub.publish_event(ev.to_json())

    def _run(self, runner, idea):
        try:
            runner.run(idea)
        except Exception:  # noqa: BLE001 — never leak worker exceptions to the browser
            runner.bus.publish("error", message="Could not finish local run.")
            runner.bus.publish("run_finished", outcome="internal_error")
        finally:
            self.svc.activity.release()
            runner.bus.publish("factory_idle")

    def stop(self):
        if self.active:
            self.runner.cancel.set()
            self.runner.ready.set()
            self.svc.broker.deny_all()

    def set_paused(self, paused):
        if not self.active:
            return False
        if paused:
            self.runner.ready.clear()
        else:
            self.runner.ready.set()
        self.runner.bus.publish("run_paused" if paused else "run_resumed")
        return True

    def snapshot(self):
        runner = self.runner
        if runner is None:
            return None
        return {"run_id": runner.store.run_id, "state": runner.summary.get("outcome", "running"),
                "live": self.active, "paused": not runner.ready.is_set(), "trace": list(runner.trace),
                "answer": runner.summary.get("answer", ""), "mode": runner.mode,
                "idea": runner.summary.get("idea", ""),
                "metrics": {"calls": runner.calls, "tokens": runner.tokens}}

    def close(self):
        self.stop()
        if self.worker:
            self.worker.join(10)
