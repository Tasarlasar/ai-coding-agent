"""FactoryRunner: the fixed pipeline, run by a coordinator thread over the DAG scheduler."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from agent import secrets
from agent.changelog import ChangeLog
from agent.config import Settings
from agent.context import truncate_output
from agent.factory.agents import (AgentOutcome, ProviderFactory, RunContext, change_log_path,
                                  run_role_agent)
from agent.factory.checkpoints import CheckpointController
from agent.factory import errors
from agent.factory.clock import SystemClock
from agent.factory.provider_wrap import CallSpacer
from agent.factory.config import FactorySettings, resolve_role_model, resolve_test_command
from agent.factory import delivery, iterate
from agent.factory.debug_loop import DebugLoop, debug_scope
from agent.factory.events import EventBus
from agent.factory.executor import NodeResult, ParallelExecutor
from agent.factory.graph import Node, build_static_nodes, expand_tasks
from agent.factory.metrics import parse_node_summary, parse_pytest_summary
from agent.factory.recorder import MetricsRecorder
from agent.factory.report import read_changes, render_report
from agent.factory.roles import ROLES
from agent.factory.scheduler import Scheduler, SchedulerStuck, Status
from agent.factory.scopes import audit_changes, audit_ignored, matches
from agent.factory.slicing import SliceRequest, build_slice
from agent.factory.gitlock import GitGuard
from agent.factory.stacks import allowed_prefixes, architect_advice, parse_commands, requested_stack, tool_needed
from agent.factory.store import RunStore, UserTouched, snapshot_hashes, valid_run_id
from agent.factory.testrun import TestRun
from agent.factory.trace import build_trace, matrix_gaps
from agent.factory.validator import (Problem, ValidationContext, format_correction, validate_review,
                                     validate_stage, verdict_of, blocking_findings)
from agent.tools import ToolContext, build_tools
from agent.workspace import Workspace

EXIT = {"passed": 0}
_TASK_LINE = re.compile(r"^(TASK-[1-9][0-9]*):\s*(.*)$", re.M)

log = logging.getLogger(__name__)


class TestInfraError(Exception):
    """The test command could not be run at all (shell denied, no pytest, cancelled)."""
    __test__ = False


@dataclass
class RunResult:
    """Final outcome of a run."""
    outcome: str
    exit_code: int
    run_id: str
    run_dir: str
    summary: dict = field(default_factory=dict)
    report: str = ""
    warnings: list = field(default_factory=list)


class RunHandle:
    """Handle on a running factory: cancel it or wait for the result."""

    def __init__(self, runner: "FactoryRunner", thread: threading.Thread) -> None:
        self._runner, self._thread = runner, thread

    def cancel(self, reason: str = "cancelled") -> None:
        """Ask the run to stop; running agents stop at their next step."""
        self._runner.user_cancel(reason)

    def wait(self, timeout: float | None = None) -> RunResult | None:
        """Block until the run finishes (or the timeout passes) and return the result."""
        self._thread.join(timeout)
        return self._runner.result if not self._thread.is_alive() else None

    @property
    def done(self) -> bool:
        """True when the run has finished."""
        return not self._thread.is_alive()


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
TEST_TIMEOUT_S = 300
INCREMENTAL_RULES = (
    "Incremental mode: the artifact below already exists from the previous run. Keep every existing ID and its "
    "number. Add new entries with the next free numbers. Change only entries the change request touches. Mark a "
    "removed requirement `status: dropped` instead of deleting it. Add `cr: [{cr}]` to every new or modified entry. "
    "Do not rewrite untouched entries.")
class _TimeoutSettings:
    """Settings view that gives the shell tool the test timeout and delegates everything else."""
    def __init__(self, base: Any, seconds: int) -> None:
        self._base = base
        self.shell_timeout_s = seconds
    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)
def _with_timeout(base: Any, seconds: int) -> Any:
    """Return `base` with the shell timeout replaced by `seconds` (tests may run longer than a chat command)."""
    return _TimeoutSettings(base, seconds)
class FactoryRunner:
    """Runs the factory for one idea. Create it, subscribe to `bus`, then `start()` or `run()`."""

    def __init__(self, workspace: Workspace, base_settings: Settings, fs: FactorySettings,
                 provider_factory: ProviderFactory, idea: str = "", *, resume: str | None = None,
                 confirm: Callable[[str], str] | None = None, session_allow: set | None = None,
                 clock=None, auto_checkpoints: bool = False, stub: bool = False,
                 user_touched: UserTouched | None = None,
                 terminal_active: Callable[[], bool] = lambda: False,
                 test_executor: Callable[[], TestRun] | None = None, max_steps_explicit: bool = False,
                 config_warnings: list[str] | None = None,
                 tool_wrapper: Callable[[dict, str, str, str], dict] | None = None,
                 iterate_of: str | None = None, change_request: str = "",
                 mcp_registry=None, skill_registry=None, hook_runner=None) -> None:
        self.workspace, self.base, self.fs = workspace, base_settings, fs
        self.idea = idea
        self.resumed = resume is not None
        self.iterate_of: str | None = iterate_of
        self.change_request = change_request.strip()
        self.cr_id: str | None = None
        self._base_docs: dict = {}
        self._affected: iterate.Affected | None = None
        self._restored: set[str] = set()
        self._changelog_before: str | None = None
        self._release_version: str | None = None
        if resume and not iterate_of:
            old = RunStore.open(workspace.root, resume).read_status() if valid_run_id(resume) else {}
            self.iterate_of = old.get("iterate_of") or None
            self.cr_id = old.get("cr") or None
        if self.iterate_of:
            root = workspace.root
            if not (root / ".factory").is_dir():
                raise ValueError(iterate.NO_FACTORY.format(root=root))
            if not valid_run_id(self.iterate_of) or not (root / ".factory" / "runs" / self.iterate_of).is_dir():
                raise ValueError(f"no such base run: {self.iterate_of}")
            if not resume and not 1 <= len(self.change_request) <= iterate.MAX_CR:
                raise ValueError(f"the change request must be 1 to {iterate.MAX_CR} characters")
            self._base_docs = iterate.load_docs(root / ".factory" / "runs" / self.iterate_of)
            if not idea:
                try:
                    text = (root / ".factory" / "runs" / self.iterate_of / "idea.md").read_text(encoding="utf-8")
                    self.idea = text.split("---", 2)[-1].strip()[:4000]
                except OSError:
                    self.idea = ""
        self.store = RunStore.open(workspace.root, resume) if resume else RunStore.create(workspace.root)
        self._resume_status = self.store.read_status() if resume else {}
        if resume and not idea:
            self.idea = self._read_idea()
        if resume and self.iterate_of and not self.change_request:
            doc = self.store.parse("iterate.md")
            self.change_request = doc.text.split("---", 2)[-1].strip() if doc else ""
        self.clock = clock or SystemClock()
        values = secrets.secret_values(os.environ)
        for spec in fs.roles.values():
            env = spec.get("api_key_env")
            if env and os.environ.get(env):
                values.append(os.environ[env])
        self._secret_values = values
        self.bus = EventBus(self.store.run_id, scrub=lambda s: secrets.scrub(s, values))
        self.cancel = threading.Event()
        self.paused = threading.Event()
        self.cancel_reason: str | None = None
        self.recorder = MetricsRecorder()
        self.user_touched = user_touched or UserTouched()
        self.terminal_active = terminal_active
        self.checkpoints = CheckpointController(self.bus, fs.checkpoints, auto_checkpoints, self.cancel, self.store)
        self.test_executor = test_executor
        self.test_timeout_s = TEST_TIMEOUT_S
        self.git_guard = GitGuard(workspace.root, True, self.bus)  # one lock for the whole run
        self.session_allow = session_allow if session_allow is not None else set()
        self.confirm = confirm or (lambda p: "no")
        self.stub = stub
        self.rc = RunContext(workspace, base_settings, fs, self.store, self.bus, self.recorder, provider_factory,
                             self.cancel, self.clock, self.confirm, self.session_allow,
                             threading.BoundedSemaphore(fs.concurrency), max_steps_explicit, stub,
                             tool_wrapper=tool_wrapper,
                             mcp_registry=mcp_registry, skill_registry=skill_registry, hook_runner=hook_runner)
        self.rc.spacer = CallSpacer(fs.min_call_interval_s, self.clock)
        self.warnings: list[str] = list(config_warnings or [])
        self.result: RunResult | None = None
        self._lock = threading.RLock()
        self._counters: dict[str, dict[str, int]] = {"corrections": {}, "revisions": {}, "author_runs": {}}
        self._windows: dict[str, tuple[float, dict | None]] = {}
        self._stage_start: dict[str, float] = {}
        self._task_notes: dict[str, list[str]] = {}
        self._prev_docs: dict[str, dict] = {}
        self.aborted = False
        self.user_cancelled = False
        self.debug_limit = False
        self._started_at = time.time()
        self._prior_wall = 0.0  # seconds spent in earlier segments of a resumed run
        self._reusable_reviews: dict[str, dict] = {}
        self._scheduler: Scheduler | None = None
        self._executor: ParallelExecutor | None = None
        self.scope_violations = 0
        self._stage_hooks_blocked: dict[str, str] = {}

    # ---- public API ----
    def start(self) -> RunHandle:
        """Run the pipeline on a coordinator thread."""
        t = threading.Thread(target=self._main, name="factory-coordinator", daemon=True)
        t.start()
        return RunHandle(self, t)

    def run(self) -> RunResult:
        """Blocking run. Ctrl-C cancels cleanly and returns outcome `cancelled`."""
        handle = self.start()
        try:
            while not handle.done:
                handle.wait(0.2)
        except KeyboardInterrupt:
            handle.cancel("interrupted")
            handle.wait()
        assert self.result is not None
        return self.result

    def set_paused(self, paused: bool) -> None:
        """Stop starting new nodes while paused. Running nodes finish; cancel still works."""
        if paused == self.paused.is_set():
            return
        (self.paused.set if paused else self.paused.clear)()
        self.bus.publish("run_paused" if paused else "run_resumed")
    def user_cancel(self, reason: str) -> None:
        """Cancel on behalf of the user (Ctrl-C, IDE stop)."""
        self.user_cancelled = True
        self.cancel_reason = reason
        self.cancel.set()

    # ---- helpers ----
    def _read_idea(self) -> str:
        doc = self.store.parse("idea.md")
        return (doc.text.split("---", 2)[-1].strip() if doc else "")[:4000]

    def _counter(self, kind: str, key: str) -> int:
        with self._lock:
            return self._counters[kind].get(key, 0)

    def _bump(self, kind: str, key: str, reset: bool = False) -> int:
        with self._lock:
            self._counters[kind][key] = 0 if reset else self._counters[kind].get(key, 0) + 1
            value = self._counters[kind][key]
        self.store.update_extras(**{kind: {key: value}})
        return value

    def _publish_graph(self) -> None:
        sched = self._scheduler
        if sched is None:
            return
        nodes = [{"id": n.id, "stage": n.stage, "role": n.role, "kind": n.kind, "deps": list(n.deps),
                  "owns": sorted(n.owns), "status": s.value, "order": n.order} for n, s in sched.snapshot()]
        self.bus.publish("graph_updated", nodes=nodes)

    def _prev_gate(self, stage: str) -> str | None:
        stages = list(self.fs.stages)
        i = stages.index(stage)
        return stages[i - 1] if i > 0 else None

    # ---- main ----
    def _main(self) -> None:
        outcome, error = "failed", None
        try:
            self._setup()
            outcome = self._execute()
        except SchedulerStuck as exc:
            error = f"scheduler stuck: {exc}"
        except Exception as exc:  # noqa: BLE001
            error = errors.clean(f"{type(exc).__name__}: {exc}", self._secret_values)
        try:
            self._finish(outcome, error)
        except Exception as exc:  # noqa: BLE001
            self.result = RunResult("failed", 1, self.store.run_id, str(self.store.dir), {}, f"report failed: {exc}")
            self.bus.publish("run_finished", state="failed", outcome="failed", exit_code=1)

    def _setup(self) -> None:
        st = self.store
        if not self.resumed:
            st.write_runtime("idea.md", f"---\nid: idea\nstage: input\nauthor: user\nstatus: final\n---\n{self.idea}\n")
            if self.iterate_of:
                self._start_iterate()
        resolved = {r: resolve_role_model(r, self.fs, self.base, self.rc.max_steps_explicit).model for r in ROLES}
        st.set_front(settings_hash=self.fs.settings_hash(), started=_iso_now())
        st.update_extras(state="running")
        if self.resumed:
            extras = self._resume_status
            for kind in self._counters:
                raw = extras.get(kind)
                if isinstance(raw, dict):
                    self._counters[kind] = {k: int(v) for k, v in raw.items()}
            dr = extras.get("debug_rounds")
            if isinstance(dr, str) and dr.isdigit():
                self._counters["author_runs"].setdefault("__debug_rounds__", int(dr))
            # Retry budgets are not progress: a resumed failed run gets fresh
            # correction/revision rounds, or the gate fails again immediately
            # without a single new author attempt (audit issue 3).
            prior_state = (extras.get("state") or "")
            if prior_state in ("failed", "stage_failed", "aborted"):
                for kind in ("corrections", "revisions"):
                    self._counters[kind] = {}
            st.update_extras(**{k: dict(v) for k, v in self._counters.items()})
            last = st.read_test_run()
            if last is not None:
                self.recorder.test = last
            metrics = extras.get("metrics")
            if isinstance(metrics, dict):
                self.recorder.restore(metrics)
                wall = metrics.get("wall_seconds")
                if isinstance(wall, (int, float)) and not isinstance(wall, bool) and wall >= 0:
                    self._prior_wall = float(wall)
            reviewed = extras.get("reviewed")
            if isinstance(reviewed, dict):
                self._reusable_reviews = {k: v for k, v in reviewed.items() if isinstance(v, dict)}
            if self.iterate_of:
                st.update_extras(iterate_of=self.iterate_of, cr=self.cr_id or "")
            if extras.get("settings_hash") not in (None, self.fs.settings_hash()):
                self.warnings.append("factory settings changed since this run started")
        if self.iterate_of:
            for stage in ("requirements", "design", "testing", "documentation"):
                self._prev_docs[stage] = self._base_docs  # existing IDs may not disappear
        self.recorder.on_change = self._persist_metrics  # set after restore so it is not saved half-restored
        self._persist_metrics()
        self.bus.publish("run_started", idea=self.idea[:200], stages=list(self.fs.stages),
                         concurrency=self.fs.concurrency,
                         models={r: m for r, m in resolved.items() if m})
        if self.resumed:
            self.bus.publish("metrics", totals=self.recorder.totals())

    def _start_iterate(self) -> None:
        """New run of an iteration: copy the base ground truth, allocate CR-n, record the link."""
        st = self.store
        base_dir = self.workspace.root / ".factory" / "runs" / str(self.iterate_of)
        for name in iterate.COPY_DOCS:
            try:
                st.write_runtime(name, (base_dir / name).read_text(encoding="utf-8"))
            except OSError:
                continue
        self.cr_id = iterate.append_cr(self.workspace.root, str(self.iterate_of), st.run_id, self.change_request)
        st.write_runtime("iterate.md", f"---\nid: iterate\nstage: input\nauthor: runtime\nstatus: final\n"
                         f"base_run: {self.iterate_of}\ncr: {self.cr_id}\n---\n{self.change_request}\n")
        st.update_extras(iterate_of=self.iterate_of, cr=self.cr_id)
        self.bus.publish("iterate_started", base_run=self.iterate_of, cr=self.cr_id)

    def _cr_block(self) -> str:
        return (f"Change request {self.cr_id} (base run {self.iterate_of}):\n{self.change_request}\n\n"
                + INCREMENTAL_RULES.format(cr=self.cr_id))

    def _affected_lines(self) -> str:
        a = self._affected.describe() if self._affected else {}
        return "Affected IDs: " + "; ".join(f"{k} {', '.join(v) or 'none'}" for k, v in a.items())

    def _skip_unaffected(self, sched: Scheduler, entries: list) -> None:
        """Iterate: tasks the change request does not touch are restored as done and not run again."""
        self._affected = iterate.affected(self._base_docs, self.store.parse_all())
        self._restored = {e.id for e in entries
                          if e.id not in self._affected.tasks or e.fields.get("status") == "dropped"}
        self._apply_restored(sched)
        a = self._affected
        self.bus.publish("iterate_plan", cr=self.cr_id, affected=a.describe(),
                         rerun=sorted(a.tasks & {e.id for e in entries}), kept=sorted(self._restored))
        marker = f"{self.cr_id} changed no requirement"
        if a.empty and marker not in (self.store.read("questions.md") or ""):
            self.store.add_unknown(f"{marker}, design entry or task. Is the change request already satisfied?",
                                   "no change needed", "runtime")
            self.bus.publish("warning", stage="design", message=f"{self.cr_id}: no change needed; "
                             "only quality, security and documentation are refreshed")

    def _apply_restored(self, sched: Scheduler) -> None:
        for tid in self._restored:
            sched.restore(tid, Status.DONE, 0)

    def _wall_seconds(self) -> float:
        return self._prior_wall + (time.time() - self._started_at)
    def _persist_metrics(self) -> None:
        """Save the cumulative metrics in status.md so a resume continues from them."""
        try:
            self.store.update_extras(metrics={**self.recorder.snapshot(), "wall_seconds": round(self._wall_seconds(), 3)})
        except Exception:  # noqa: BLE001
            pass
    def _build_scheduler(self) -> Scheduler:
        nodes = build_static_nodes(self.fs.stages)
        sched = Scheduler(nodes, self.fs.concurrency)
        rows = {}
        if self.resumed:
            rows = {r[0]: r for r in self._resume_status.get("_rows", [])}
        tasks_doc = self.store.parse("tasks.md")
        design_done = rows.get("design:gate", [None] * 4)[3] == "done" if rows else False
        if design_done and tasks_doc and "coding" in self.fs.stages:
            self._expand(sched, tasks_doc)
        for nid, row in rows.items():
            try:
                done = row[3] == "done"
                sched.restore(nid, Status.DONE if done else Status.PENDING, int(row[4]))
            except (KeyError, ValueError):
                continue
        if self._restored:
            self._apply_restored(sched)  # a half-saved table must not re-run kept tasks
        return sched

    def _expand(self, sched: Scheduler, tasks_doc) -> None:
        entries = [e for e in tasks_doc.entries if e.type == "TASK"]
        new = expand_tasks(entries, self.fs.stages)
        sched.add_nodes(new)
        sched.set_deps("coding:gate", ("coding:expanded", *[n.id for n in new]))
        if self.iterate_of:
            self._skip_unaffected(sched, entries)

    def _execute(self) -> str:
        sched = self._scheduler = self._build_scheduler()
        self._publish_graph()
        ex = self._executor = ParallelExecutor(
            sched, self._work, self.cancel, self.bus, self.clock, self.fs.fail_fast,
            after_done=self._after_done, on_change=self.store.set_snapshot,
            scrub=lambda s: secrets.scrub(s, self._secret_values), pause=self.paused)
        ex.run()
        if self.aborted:
            return "aborted"
        if self.user_cancelled:
            return "cancelled"
        if self.debug_limit:
            return "debug_limit"
        bad = [n.id for n, s in sched.snapshot() if s in (Status.FAILED, Status.SKIPPED, Status.CANCELLED)]
        last = self.store.last_test_run
        if bad:
            return "stage_failed"
        if "debugging" not in self.fs.stages and last is not None and not last.passed:
            return "stage_failed"
        return "passed"

    def _after_done(self, node: Node, res: NodeResult, sched: Scheduler) -> None:
        if node.kind == "gate":
            self._write_trace()
            self._stage_done(node.stage, "done")
        if node.id == "design:gate" and "coding" in self.fs.stages:
            doc = self.store.parse("tasks.md")
            if doc is not None:
                self._expand(sched, doc)
                self._publish_graph()

    def _write_trace(self) -> None:
        try:
            self.store.write_runtime("trace.md", build_trace(self.store.parse_all()))
        except Exception:  # noqa: BLE001
            pass

    def _stage_done(self, stage: str, status: str) -> None:
        start = self._stage_start.get(stage)
        if start is not None:
            self.recorder.record_stage(stage, time.monotonic() - start)
        if self.rc.hook_runner is not None:
            from agent.hooks.events import build_payload
            try:
                self.rc.hook_runner.fire(
                    "post_factory_stage",
                    build_payload(self.store.run_id, "post_factory_stage", stage=stage,
                                  run_id=self.store.run_id, workspace=str(self.workspace.root),
                                  result=status),
                    stage=stage)
            except Exception:  # noqa: BLE001 — post stages are fail-open
                log.warning("post_factory_stage hook for '%s' failed open", stage, exc_info=True)
        self.bus.publish("stage_finished", stage=stage, status=status,
                         revisions=self._counter("revisions", stage), corrections=self._counter("corrections", stage))

    # ---- node dispatch ----
    def _work(self, node: Node) -> NodeResult:
        began = time.monotonic()
        try:
            return self._work_node(node)
        finally:
            self.recorder.record_span(began, time.monotonic())
    def _work_node(self, node: Node) -> NodeResult:
        stage = node.stage
        with self._lock:
            first = stage not in self._windows
            if first:
                self._stage_start[stage] = time.monotonic()
                self._windows[stage] = (time.monotonic(), snapshot_hashes(
                    self.workspace.root, audit_ignored, self.fs.snapshot_max_files, self.fs.snapshot_max_seconds))
        if first:
            if self.rc.hook_runner is not None:
                from agent.hooks.events import build_payload
                decision = self.rc.hook_runner.fire(
                    "pre_factory_stage",
                    build_payload(self.store.run_id, "pre_factory_stage", stage=stage,
                                  run_id=self.store.run_id, workspace=str(self.workspace.root)),
                    stage=stage)
                if not decision.allow:
                    reason = decision.block_reason or "no reason given"
                    self._stage_hooks_blocked[stage] = reason
                    self.bus.publish("stage_blocked", stage=stage, reason=reason,
                                     blocked_by_hook=True)
                    self._stage_start.pop(stage, None)
                    return NodeResult(
                        False, f"stage {stage} blocked_by_hook: {reason}")
            self.bus.publish("stage_started", stage=stage)
        nid = node.id
        try:
            if nid in ("requirements", "design", "testing:author", "documentation:draft", "documentation:final",
                       "quality:review", "security:audit", "release", "acceptance") or nid.startswith("TASK-"):
                res = self._run_author(node)
            elif nid == "requirements:gate":
                res = self._single_gate("requirements", "requirements")
            elif nid == "design:gate":
                res = self._single_gate("design", "design")
            elif nid == "testing:check":
                res = self._testing_check()
            elif nid == "testing:run":
                res = self._testing_run()
            elif nid == "testing:gate":
                res = self._single_gate("testing", "testing:author")
            elif nid == "coding:gate":
                res = self._coding_gate()
            elif nid == "debugging:loop":
                res = self._debug_loop()
            elif nid == "debugging:gate":
                res = self._debugging_gate()
            elif nid == "documentation:gate":
                res = self._single_gate("documentation", "documentation:final")
            elif nid == "quality:gate":
                self._quality_report()
                res = self._single_gate("quality", "quality:review", review=False)
            elif nid == "security:gate":
                res = self._security_report() or self._single_gate("security", "security:audit", review=False)
            elif nid == "release:gate":
                if self.iterate_of:
                    self._iterate_release()
                res = self._single_gate("release", "release", review=False)
            elif nid == "acceptance:matrix":
                res = self._acceptance_matrix()
            elif nid == "acceptance:gate":
                res = self._single_gate("acceptance", "acceptance", review=False)
            else:
                res = NodeResult(False, f"unknown node {nid}")
        except TestInfraError as exc:
            res = NodeResult(False, str(exc))
        if not res.ok and node.kind == "gate" and res.error != "cancelled":
            self._stage_done(stage, "failed")
        return res

    # ---- authoring ----
    def _request_for(self, node_id: str) -> tuple[str, str, str, tuple, str]:
        """Return (role, task line, ground-truth slice, owned paths, stage) for an author node."""
        role, line, text, owns, stage = self._plain_request(node_id)
        if self.iterate_of:
            text, line = self._iterate_request(node_id, text, line)
        return role, line, text, owns, stage

    def _iterate_request(self, node_id: str, text: str, line: str) -> tuple[str, str]:
        """Incremental variant of an author request: the existing artifact, the CR and the affected IDs."""
        cr = self._cr_block()
        if node_id == "requirements":
            return (cr + "\n\nExisting spec.md:\n" + (self.store.read("spec.md") or ""),
                    f"Update spec.md for {self.cr_id} incrementally and rewrite the requirements handoff.")
        if node_id == "design":
            return (text + "\n\n" + cr + "\n\nExisting design.md:\n" + (self.store.read("design.md") or "")
                    + "\n\nExisting tasks.md:\n" + (self.store.read("tasks.md") or ""),
                    f"Update design.md and tasks.md for {self.cr_id} incrementally and write the design handoff.")
        if node_id == "testing:author":
            return (text + "\n\n" + cr + "\n" + self._affected_lines() + "\nRewrite only the tests for the affected "
                    "requirements; keep the other test files and TEST entries as they are. The whole suite runs "
                    "afterwards as the regression run.", line)
        if node_id.startswith("documentation:"):
            return (text + "\n\n" + cr + "\n" + self._affected_lines() + "\nRegenerate only the affected DOC entries "
                    "and their files; keep the others.", line)
        if node_id.startswith("TASK-"):
            return (text + "\n\n" + cr + "\nThe files you own may already exist from the previous run: edit them in "
                    "place and keep behaviour the change request does not mention.", line)
        if node_id == "release":
            ver = self._next_version()
            return (text + f"\n\n{self.cr_id}: this is release {ver}. Append a new `## [{ver}]` section to CHANGELOG.md "
                    "and keep every older section untouched. Add a new REV entry for this version, keep the old ones, "
                    f"and write VERSION as {ver}.", line)
        return text + "\n\n" + cr + "\n" + self._affected_lines(), line

    def _next_version(self) -> str:
        if self._release_version is None:
            self._release_version = iterate.bump_minor(iterate.base_version(self._base_docs, self.workspace.root))
        return self._release_version

    def _iterate_release(self) -> None:
        """Runtime: guarantee the new changelog section, VERSION and release record, without touching old entries."""
        root, ver = self.workspace.root, self._next_version()
        a = self._affected or iterate.Affected()
        titles = {e.id: e.title for d in self.store.parse_all().values() for e in d.entries if e.type == "REQ"}
        section = iterate.changelog_section(ver, str(self.cr_id), " ".join(self.change_request.split()), a, titles)
        try:
            current = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        except OSError:
            current = None
        text = iterate.ensure_changelog(current, self._changelog_before, section, ver)
        if text != current:
            (root / "CHANGELOG.md").write_text(text, encoding="utf-8")
        old_ver = iterate.base_version(self._base_docs, root)
        written = ["CHANGELOG.md"] + iterate.bump_manifests(root, old_ver, ver)
        rel = self.store.parse("release.md")
        if rel is not None and not any(e.fields.get("version") == ver for e in rel.entries):
            n = max((e.number for e in rel.entries if e.type == "REV"), default=0) + 1
            entry = (f"\n### REV-{n}: Release {ver}\nversion: {ver}\ntag: v{ver}\nfiles: [CHANGELOG.md, VERSION]\n"
                     f"cr: [{self.cr_id}]\nTag note: run `git tag -a v{ver}` after review; the factory never creates tags.\n")
            self.store.write_runtime("release.md", rel.text.rstrip("\n") + "\n" + entry)
        for p in written:
            self.user_touched.add(p)
        self.bus.publish("iterate_release", cr=self.cr_id, version=ver, files=written)

    def _plain_request(self, node_id: str) -> tuple[str, str, str, tuple, str]:
        docs = self.store.parse_all()
        budget = self.fs.slice_max_chars
        if node_id == "requirements":
            text = self.store.read("idea.md") or self.idea
            body = text.split("---", 2)[-1].strip()
            s = build_slice(SliceRequest("analyst", idea=body), docs, None, budget)
            return "Analyst", "Write spec.md and the requirements handoff from the idea.", s.text, (), "requirements"
        if node_id == "design":
            s = build_slice(SliceRequest("architect"), docs, self.store.read_handoff("requirements"), budget)
            text = s.text + "\n\n" + architect_advice(requested_stack(self.idea))
            return "Architect", "Write design.md, tasks.md and the design handoff.", text, (), "design"
        if node_id == "testing:author":
            s = build_slice(SliceRequest("tester"), docs, self.store.read_handoff("design"), budget)
            return "Tester", "Write the tests under tests/, tests.md and the testing handoff.", s.text, (), "testing"
        if node_id in ("documentation:draft", "documentation:final"):
            kind = "writer_draft" if node_id.endswith("draft") else "writer_final"
            s = build_slice(SliceRequest(kind), docs, self.store.read_handoff("design"), budget)
            line = ("Draft the user documentation under docs/." if kind == "writer_draft" else
                    "Finalize docs/, README.md, docs.md and the documentation handoff.")
            return "Writer", line, s.text, (), "documentation"
        if node_id in ("quality:review", "security:audit"):
            stage = node_id.split(":")[0]
            role = "Reviewer" if stage == "quality" else "SecurityAuditor"
            line = ("Review the code quality of the changed files and write code-review.md." if stage == "quality" else
                    "Audit the changed files for security problems and write security.md.")
            s = build_slice(SliceRequest(stage), docs, self.store.read_handoff("coding"), budget)
            return role, line, s.text + "\n\n" + self._change_summary(), (), stage
        if node_id == "release":
            s = build_slice(SliceRequest("release"), docs, None, budget)
            return "DevOps", "Write CHANGELOG.md, VERSION and release.md.", s.text + "\n\n" + self._facts(), (), "release"
        if node_id == "acceptance":
            s = build_slice(SliceRequest("acceptance"), docs, None, budget)
            text = (s.text + "\n\nTraceability matrix:\n" + (self.store.read("trace.md") or "") + "\n"
                    + self._facts() + "\nMatrix gaps: " + ("; ".join(self._gaps(docs)) or "none"))
            return "Integrator", "Write acceptance.md with your verdict.", text, (), "acceptance"
        if node_id.startswith("TASK-"):
            tasks = docs.get("tasks.md")
            entry = tasks.entry(node_id) if tasks else None
            owns = tuple(entry.list_field("owns")) if entry else ()
            s = build_slice(SliceRequest("coding", (node_id,)), docs, self.store.read_handoff("design"), budget)
            return "Developer", f"Implement {node_id}: {entry.title if entry else ''}.", s.text, owns, "coding"
        raise KeyError(node_id)

    def _run_author(self, node: Node, extra: str = "") -> NodeResult:
        nid = node.id
        if self.iterate_of and nid == "release" and self._changelog_before is None:
            try:
                self._changelog_before = (self.workspace.root / "CHANGELOG.md").read_text(encoding="utf-8")
            except OSError:
                self._changelog_before = ""
        role, line, text, owns, stage = self._request_for(nid)
        notes = self._task_notes.pop(nid, []) if nid.startswith("TASK-") else []
        if nid.startswith("TASK-") and self._counter("author_runs", nid) > 0 and not notes and not extra:
            notes = ["Upstream work was redone; re-check your files against it."]
        if notes:
            extra = (extra + "\n" if extra else "") + "\n".join(notes)
        out = self._agent(role, nid, line, text, owns, stage, extra)
        if out.ok and self.fs.git_commits and nid.startswith("TASK-") and owns:
            self._commit(owns, nid, role)
        if out.ok and self.fs.git_commits and nid == "release":
            self._commit(("CHANGELOG.md", "RELEASE_NOTES.md", "VERSION"), nid, role)
        return NodeResult(out.ok, out.error)

    def _facts(self) -> str:
        """Run facts the release and acceptance agents may cite (never model-written)."""
        last = self.store.last_test_run
        tests = "not run" if last is None else ("pass" if last.passed else "fail")
        return (f"Facts: tests {tests}; debug rounds {self.recorder.debug_rounds}; "
                f"stages {', '.join(self.fs.stages)}.")

    def _gaps(self, docs) -> list[str]:
        last = self.store.last_test_run
        expected = tuple(t for t, s in (("TASK", "coding"), ("TEST", "testing"), ("DOC", "documentation"))
                         if s in self.fs.stages)
        return matrix_gaps(docs, None if last is None else last.passed, expected)

    def _reports_dir(self) -> Path:
        d = self.workspace.root / ".factory" / "reports"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _quality_report(self) -> None:
        """Runtime: run the installed quality tools and write .factory/reports/quality.md."""
        results = delivery.run_quality(self.workspace.root, self.store.last_test_run)
        (self._reports_dir() / "quality.md").write_text(delivery.render_quality(results), encoding="utf-8")
        self._quality_summary = ", ".join(f"{r.name} {r.status}" for r in results)
        for r in delivery.quality_failures(results):
            self.bus.publish("warning", stage="quality", message=f"{r.name} failed: {r.detail}")

    def _security_report(self) -> NodeResult | None:
        """Runtime: scan for secrets, injection and smells; write security.md. Fails on high findings."""
        root = self.workspace.root
        findings = delivery.scan_project(root)
        (self._reports_dir() / "security.md").write_text(
            delivery.render_security(findings, len(delivery.iter_files(root))), encoding="utf-8")
        high = delivery.blocking(findings)
        self._security_summary = f"{len(high)} high, {len(findings) - len(high)} other finding(s)"
        if high:
            return NodeResult(False, "security scan found: " + "; ".join(
                f"{f.rule} at {f.file}:{f.line}" for f in high[:5]))
        return None

    def _acceptance_matrix(self) -> NodeResult:
        """Runtime step: fill missing delivery files, write the trace matrix and DELIVERY_REPORT.md,
        and fail when any requirement is not mapped to design, task, test and documentation."""
        root = self.workspace.root
        docs = self.store.parse_all()
        commands = parse_commands(docs.get("design.md"))[0]
        written = delivery.scaffold(root, docs, self.idea.split("\n\n")[0], commands)
        for rel in written:
            self.user_touched.add(rel)
        if written:
            self.bus.publish("warning", stage="acceptance", message="generated missing delivery files: " + ", ".join(written))
        self._write_trace()
        gaps = self._gaps(docs)
        expected = tuple(t for t, s in (("TASK", "coding"), ("TEST", "testing"), ("DOC", "documentation"))
                         if s in self.fs.stages)
        rows = delivery.build_matrix(docs, expected)
        last = self.store.last_test_run
        passed = None if last is None else last.passed
        problems = delivery.acceptance_problems(rows, passed, "testing" in self.fs.stages)
        reports = self._reports_dir()
        (reports / "trace-matrix.md").write_text(delivery.render_matrix(rows, passed), encoding="utf-8")
        tests = ("not run" if last is None else
                 f"{'passed' if last.passed else 'FAILED'}: `{last.command}`" +
                 (f" ({last.passed_n} passed of {last.total})" if last.total else ""))
        built = sorted({c["path"] for c in read_changes(self.store.dir / "changes")}
                       | set(written)) or [p.relative_to(root).as_posix() for p in delivery.iter_files(root)]
        report = delivery.render_delivery(
            self.idea.split("\n\n")[0], self.store.run_id, rows, tests,
            delivery.run_steps(delivery.detect_stack(root, commands), delivery.project_name(root), commands),
            built, self.warnings[-5:], getattr(self, "_quality_summary", "not run"),
            getattr(self, "_security_summary", "not run"), problems)
        if self.iterate_of:
            report += iterate.render_cr_section(
                str(self.cr_id), " ".join(self.change_request.split()), self.iterate_of,
                self._affected or iterate.Affected(), sorted(self._restored), tests, self._next_version())
        (root / "DELIVERY_REPORT.md").write_text(report, encoding="utf-8")
        (reports / "DELIVERY_REPORT.md").write_text(report, encoding="utf-8")
        self.user_touched.add("DELIVERY_REPORT.md")
        self.bus.publish("acceptance_matrix", gaps=gaps[:20], count=len(gaps))
        unm = delivery.unmapped(rows)
        if unm:
            return NodeResult(False, "acceptance failed, unmapped requirements: " + "; ".join(unm[:5]))
        return NodeResult(True)

    def _agent(self, role: str, node_id: str, line: str, text: str, owns: tuple, stage: str,
               extra: str = "") -> AgentOutcome:
        n = self._bump("author_runs", node_id)
        self.bus.publish("agent_started", role=role, task_id=node_id, stage=stage, run=n)
        out = run_role_agent(self.rc, role, node_id, line, text, owns, stage, n, extra)
        self.bus.publish("agent_finished", role=role, task_id=node_id, stage=stage, ok=out.ok, outcome=out.outcome)
        return out

    def _commit(self, owns: tuple, node_id: str, role: str) -> None:
        files = [p for p in owns if not p.endswith("/") and (self.workspace.root / p).exists()]
        if files:
            sha = self.git_guard.commit(files, node_id, role)
            if sha:
                self.bus.publish("git_commit", role=role, task_id=node_id, sha=sha[:12], files=files[:50])

    # ---- validation helpers ----
    def _vctx(self) -> ValidationContext:
        docs = self.store.parse_all()
        sizes: dict[str, int | None] = {}
        counts: dict[str, int] = {}
        tasks = docs.get("tasks.md")
        rows = self.store.snapshot_copy()
        skipped = frozenset(n.id for n, s, *_ in rows if getattr(s, "value", s) in ("skipped", "failed"))
        done = frozenset(n.id for n, s, *_ in rows if getattr(s, "value", s) == "done" and n.id.startswith("TASK-")
                         and n.id not in self._restored)
        for t in (tasks.entries if tasks else []):
            if t.type != "TASK":
                continue
            counts[t.id] = self._change_count(t.id)
            for p in t.list_field("owns"):
                try:
                    real = self.workspace.resolve(p)
                    sizes[p] = real.stat().st_size if real.is_file() else None
                except Exception:  # noqa: BLE001
                    sizes[p] = None
        def exists(path: str) -> bool:
            try:
                return self.workspace.resolve(path).is_file()
            except Exception:  # noqa: BLE001
                return False
        return ValidationContext(sizes, counts, skipped, done, self.fs.max_tasks, exists, tuple(self._gaps(docs)),
                                 requested_stack(self.idea))

    def _change_count(self, node_id: str) -> int:
        try:
            lines = change_log_path(self.store, node_id).read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0
        start = max((i for i, ln in enumerate(lines) if ln.startswith("# task ")), default=-1)
        return sum(1 for ln in lines[start + 1:] if ln and not ln.startswith("#"))

    def _validate(self, stage: str) -> list[Problem]:
        docs = self.store.parse_all()
        problems = validate_stage(stage, docs, self._prev_docs.get(stage), self._vctx())
        self.bus.publish("validation", stage=stage, ok=not problems,
                         problems=[f"{p.code} {p.file} {p.id or '-'}: {p.message}" for p in problems[:20]])
        return problems

    # ---- shell/file audit ----
    def _audit(self, stage: str) -> str | None:
        """Return an error string when the stage window shows out-of-scope writes."""
        problems: list[str] = []
        tampered = self.store.audit_run_dir()
        if tampered:
            problems += [f".factory/{self.store.run_id}/{p}" for p in tampered]
        start, before = self._windows.get(stage, (time.monotonic(), None))
        after = snapshot_hashes(self.workspace.root, audit_ignored, self.fs.snapshot_max_files,
                                self.fs.snapshot_max_seconds) if before is not None else None
        if before is None or after is None:
            self.bus.publish("warning", message="file audit skipped: snapshot limit", stage=stage)
        else:
            patterns = [p for pats in self.rc.scopes_in_window(start, time.monotonic()) for p in pats]
            ignore = self._gitignore()
            lenient_stage = stage in ("testing", "debugging")
            res = audit_changes(
                before, after,
                lambda p: p.startswith(".factory/") or matches(patterns, p) or self.user_touched.contains(p),
                lambda p: lenient_stage or ignore(p))
            if res.warnings:
                self.bus.publish("warning", stage=stage, via="test-run",
                                 message="files created outside role scopes: " + ", ".join(res.warnings[:10]))
                self.warnings.append("files created outside role scopes: " + ", ".join(res.warnings[:10]))
            if res.violations and self.terminal_active():
                self.bus.publish("warning", stage=stage, via="terminal-possible",
                                 message="possible out-of-scope writes (terminal was open): " + ", ".join(res.violations[:10]))
                self.warnings.append("possible out-of-scope writes while a terminal was open: " + ", ".join(res.violations[:10]))
            else:
                problems += res.violations
        if problems:
            self.scope_violations += len(problems)
            self.bus.publish("scope_violation", stage=stage, path=", ".join(problems[:10]), tool="run_shell", via="shell")
            return "scope violation by shell or tampering: " + ", ".join(problems[:10])
        return None

    def _gitignore(self) -> Callable[[str], bool]:
        try:
            lines = (self.workspace.root / ".gitignore").read_text(encoding="utf-8").splitlines()
        except OSError:
            return lambda p: False
        pats = [ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")]
        import fnmatch

        def ignored(path: str) -> bool:
            parts = path.split("/")
            for pat in pats:
                if pat.endswith("/") and pat[:-1] in parts[:-1]:
                    return True
                if pat.startswith("/") and (path == pat[1:] or path.startswith(pat[1:].rstrip("/") + "/")):
                    return True
                if fnmatch.fnmatch(parts[-1], pat) or pat in parts:
                    return True
            return False
        return ignored

    # ---- review and gates ----
    def _review(self, stage: str, extra_slice: str = "") -> tuple[str | None, str]:
        correction = ""
        for _ in range(self.fs.max_corrections + 1):
            if self.cancel.is_set():
                return None, "cancelled"
            docs = self.store.parse_all()
            text = build_slice(SliceRequest("reviewer", stage=stage), docs, None, self.fs.slice_max_chars).text
            if extra_slice:
                text += "\n\n" + extra_slice
            # the reviewer also reads the artifacts themselves, so they are part of its input
            digest = _sha_text(text + "".join(f"\n{n}\n{self.store.read(n) or ''}" for n in sorted(docs)))
            if not correction:
                reused = self._reuse_review(stage, digest)
                if reused is not None:
                    return reused
            n = self._counter("author_runs", f"{stage}:review") + 1
            out = self._agent("Reviewer", f"{stage}:review",
                              f"Review the {stage} stage and write reviews/{stage}.md.", text, (), stage, correction)
            doc = self.store.parse(f"reviews/{stage}.md")
            problems = validate_review(doc, f"reviews/{stage}.md") if out.ok else [
                Problem("bad_verdict", f"reviews/{stage}.md", None, None, out.error or "review failed")]
            if not problems:
                verdict = verdict_of(doc)
                notes = doc.text.split("## Notes", 1)[-1].strip()
                self.bus.publish("review", stage=stage, verdict=verdict, notes=notes[:1000])
                review_sha = _sha_file(self.store.dir / "reviews" / f"{stage}.md")
                if review_sha:
                    self.store.update_extras(reviewed={stage: {"input": digest, "review": review_sha,
                                                               "verdict": verdict}})
                return verdict, notes
            if out.outcome == "cancelled":
                return None, "cancelled"
            correction = format_correction(problems, f"reviews/{stage}.md")
        return None, "reviewer produced no valid verdict"

    def _reuse_review(self, stage: str, digest: str) -> tuple[str | None, str] | None:
        """On resume, reuse a finished review of exactly the same input (once per stage)."""
        saved = self._reusable_reviews.pop(stage, None)
        if not self.resumed or not saved or saved.get("input") != digest:
            return None
        path = self.store.dir / "reviews" / f"{stage}.md"
        if _sha_file(path) != saved.get("review"):
            return None
        doc = self.store.parse(f"reviews/{stage}.md")
        if doc is None or validate_review(doc, f"reviews/{stage}.md"):
            return None
        verdict = verdict_of(doc)
        notes = doc.text.split("## Notes", 1)[-1].strip()
        self.bus.publish("review", stage=stage, verdict=verdict, notes=notes[:1000], reused=True)
        return verdict, notes
    def _checkpoint(self, stage: str, artifacts: list[str]) -> Any:
        force = bool(self.fs.pause_on_unknown.get(stage)) and bool(self.store.open_unknowns())
        can_reject = self._counter("revisions", stage) < self.fs.max_revisions
        decision = self.checkpoints.request(stage, artifacts, f"{stage} is ready for approval", can_reject, force)
        if decision.action == "approve" and force and decision.note:
            self.store.answer_unknowns(decision.note)
        return decision

    def _abort(self) -> NodeResult:
        if self.user_cancelled:
            return NodeResult(False, "cancelled")
        self.aborted = True
        self.cancel_reason = "aborted at checkpoint"
        self.cancel.set()
        return NodeResult(False, "aborted")

    def _artifacts(self, stage: str) -> list[str]:
        return {"requirements": ["spec.md"], "design": ["design.md", "tasks.md"], "testing": ["tests.md"],
                "documentation": ["docs.md"], "quality": ["code-review.md"], "security": ["security.md"],
                "release": ["release.md"], "acceptance": ["acceptance.md"]}.get(stage, [])

    def _single_gate(self, stage: str, author_id: str, review: bool = True) -> NodeResult:
        artifacts = self._artifacts(stage)
        if stage == "testing":
            digest = _sha_file(self.store.dir / "tests.md")
            if digest and self.store.approved_hash.get("testing") == digest:
                return NodeResult(True)
        reran = False
        extra = ""
        while True:
            if self.cancel.is_set():
                return NodeResult(False, "cancelled")
            problems = self._validate(stage)
            violation = self._audit(stage)
            if violation:
                return NodeResult(False, violation)
            if problems:
                if self._counter("corrections", stage) < self.fs.max_corrections:
                    self._bump("corrections", stage)
                    extra = format_correction(problems, ", ".join(artifacts))
                    reran = self._rerun_author(stage, author_id, artifacts, extra) or reran
                    continue
                return NodeResult(False, "validation failed: " + "; ".join(
                    f"{p.code} {p.id or p.file}" for p in problems[:5]))
            if not review:
                blocked = blocking_findings(stage, self.store.parse_all())
                if blocked:
                    return NodeResult(False, f"{stage} blocked: " + "; ".join(blocked[:5]))
                verdict, notes = "approve", ""
            else:
                verdict, notes = self._review(stage)
            if verdict is None:
                return NodeResult(False, notes)
            if verdict == "revise":
                if self._counter("revisions", stage) < self.fs.max_revisions:
                    self._bump("revisions", stage)
                    self._bump("corrections", stage, reset=True)
                    reran = self._rerun_author(stage, author_id, artifacts, "Reviewer notes: " + notes) or reran
                    continue
                return NodeResult(False, "reviewer asked for changes beyond the revision limit")
            decision = self._checkpoint(stage, artifacts)
            if decision.action == "abort":
                return self._abort()
            if decision.action == "reject":
                self._bump("revisions", stage)
                self._bump("corrections", stage, reset=True)
                reran = self._rerun_author(stage, author_id, artifacts, "Human notes: " + decision.note) or reran
                continue
            break
        if stage == "testing":
            digest = _sha_file(self.store.dir / "tests.md")
            if digest:
                self.store.approved_hash["testing"] = digest
        self._prev_docs.pop(stage, None)
        if reran and stage == "testing":
            return NodeResult(True, rerun=("testing:run",))
        return NodeResult(True)

    def _rerun_author(self, stage: str, author_id: str, artifacts: list[str], extra: str) -> bool:
        self._prev_docs[stage] = self.store.parse_all()
        for name in artifacts:
            self.store.save_history(name)
        role, line, text, owns, st = self._request_for(author_id)
        out = self._agent(role, author_id, line, text, owns, st, extra)
        return out.ok

    # ---- testing ----
    def _testing_check(self) -> NodeResult:
        while True:
            if self.cancel.is_set():
                return NodeResult(False, "cancelled")
            problems = self._validate("testing")
            if not problems:
                return NodeResult(True)
            if self._counter("corrections", "testing") >= self.fs.max_corrections:
                return NodeResult(False, "validation failed: " + "; ".join(f"{p.code} {p.id or p.file}" for p in problems[:5]))
            self._bump("corrections", "testing")
            self._rerun_author("testing", "testing:author", ["tests.md"], format_correction(problems, "tests.md"))

    def _command(self) -> str:
        doc = self.store.parse("tests.md")
        front = doc.front.get("test_command") if doc else None
        designed = parse_commands(self.store.parse("design.md"))[0].get("test_command")
        value = self.fs.test_command or designed or (front if isinstance(front, str) else None)
        cmd, warns = resolve_test_command(value, allowed_prefixes(self.fs.test_command_prefixes))
        for w in warns:
            self.bus.publish("warning", message=w, stage="testing")
        return cmd

    def _execute_tests(self) -> TestRun:
        if self.test_executor is not None:
            return self.test_executor()
        cmd = self._command()
        needed = tool_needed(cmd)
        if needed and shutil.which(needed) is None:
            note = f"skipped: {needed} is not installed, so '{cmd}' was not run"
            self.bus.publish("warning", message=note, stage="testing")
            return TestRun(True, None, note, command=cmd, skipped=True)
        if "-m pytest" in cmd:
            try:
                ok = subprocess.run([sys.executable, "-c", "import pytest"], capture_output=True, timeout=10).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
            if not ok:
                raise TestInfraError(f"pytest is not installed in {sys.executable}; pip install -e '.[dev]'")
        from agent.permissions import PermissionGate
        tool = build_tools()["run_shell"]
        gate = PermissionGate(self.base, self.confirm, self.session_allow, self.workspace)
        allowed, message = gate.check(tool, {"command": cmd, "reason": "run the project tests"})
        if not allowed:
            raise TestInfraError("shell is denied; tests cannot run" if "denied" in message else message)
        res = tool.run({"command": cmd}, ToolContext(self.workspace, _with_timeout(self.base, self.test_timeout_s),
                                                     cancel=self.cancel))
        if res.content == "ERROR: cancelled":
            raise TestInfraError("cancelled")
        m = re.match(r"exit_code: (-?\d+)", res.content)
        code = int(m.group(1)) if m and res.ok else None
        out = truncate_output(res.content, self.fs.debug_output_chars)
        counts = parse_node_summary(res.content) if needed else parse_pytest_summary(res.content)
        passed_n, failed_n = (counts[0], counts[1] + counts[2]) if counts else (None, None)
        total = (counts[0] + counts[1] + counts[2]) if counts else None
        return TestRun(code == 0, code, out, total, failed_n, passed_n, cmd)

    def _execute_and_store(self) -> TestRun:
        run = self._execute_tests()
        self.store.write_test_run(run)
        self.recorder.record_test(run)
        rate = (run.passed_n / run.total) if run.total else None
        self.store.update_extras(last_test_exit="none" if run.exit_code is None else run.exit_code,
                                last_test_pass_rate="unknown" if rate is None else round(rate, 3))
        self.bus.publish("test_run", passed=run.passed, exit_code=run.exit_code, total=run.total,
                         failed=run.failed_n, pass_rate=rate)
        return run

    def _testing_run(self) -> NodeResult:
        self.store.clear_test_run()
        self._execute_and_store()
        return NodeResult(True)

    # ---- coding ----
    def _coding_gate(self) -> NodeResult:
        cap = self.fs.max_corrections
        problems = self._validate("coding")
        violation = self._audit("coding")
        if violation:
            return NodeResult(False, violation)
        if problems:
            ids = sorted({p.id for p in problems if p.id})
            if self._counter("corrections", "coding") < cap and ids:
                self._bump("corrections", "coding")
                for p in problems:
                    if p.id:
                        self._task_notes.setdefault(p.id, []).append(format_correction([p], "your owned files"))
                return NodeResult(True, rerun=tuple(ids))
            return NodeResult(False, "validation failed: " + "; ".join(f"{p.code} {p.id}" for p in problems[:5]))
        summary = self._change_summary()
        verdict, notes = self._review("coding", summary)
        if verdict is None:
            return NodeResult(False, notes)
        all_tasks = self._task_ids()
        if verdict == "revise":
            if self._counter("revisions", "coding") >= self.fs.max_revisions:
                return NodeResult(False, "reviewer asked for changes beyond the revision limit")
            self._bump("revisions", "coding")
            return self._redo(notes, "Reviewer notes", all_tasks)
        decision = self._checkpoint("coding", ["tasks.md"])
        if decision.action == "abort":
            return self._abort()
        if decision.action == "reject":
            self._bump("revisions", "coding")
            return self._redo(decision.note, "Human notes", all_tasks)
        self.store.write_handoff("coding", summary)
        return NodeResult(True)

    def _redo(self, notes: str, label: str, all_tasks: list[str]) -> NodeResult:
        named = _TASK_LINE.findall(notes)
        ids = sorted({t for t, _ in named if t in all_tasks}) or all_tasks
        for tid in ids:
            mine = [txt for t, txt in named if t == tid] or [notes]
            self._task_notes.setdefault(tid, []).extend(f"{label}: {m}" for m in mine)
        return NodeResult(True, rerun=tuple(ids))

    def _task_ids(self) -> list[str]:
        doc = self.store.parse("tasks.md")
        return [e.id for e in doc.entries if e.type == "TASK" and e.id not in self._restored] if doc else []

    def _change_summary(self) -> str:
        lines = []
        for c in read_changes(self.store.dir / "changes"):
            if c["role"] == "Developer":
                lines.append(f"{c['task_id']}: {c['action']} {c['path']} ({c['reason']})")
        return "Changed files:\n" + "\n".join(lines[:60]) if lines else "Changed files: none"

    # ---- debugging ----
    def _debug_loop(self) -> NodeResult:
        initial = self.store.last_test_run or self.store.read_test_run()
        if initial is None:
            return NodeResult(False, "no test result to debug")
        start = self._counters["author_runs"].get("__debug_rounds__", 0)

        def run_debugger(rnd: int, last: TestRun) -> bool:
            docs = self.store.parse_all()
            task_ids, owns = debug_scope(last.output, docs)
            s = build_slice(SliceRequest("debug", tuple(task_ids)), docs, self.store.read_handoff("coding"),
                            self.fs.slice_max_chars)
            text = s.text + "\n\nFailing test output:\n" + truncate_output(last.output, self.fs.debug_output_chars)
            self.store.update_extras(debug_rounds=rnd)
            out = self._agent("Debugger", f"DEBUG-{rnd}", f"Debug round {rnd}: make the failing tests pass.",
                              text, tuple(owns), "debugging")
            return out.ok

        loop = DebugLoop(initial, self._execute_and_store, run_debugger, self.fs.debug_max_rounds,
                         lambda t, d: self.bus.publish(t, stage="debugging", **d), start,
                         self.cancel.is_set)
        res = loop.run()
        self.recorder.record_debug(res.rounds, res.outcome)
        self.store.update_extras(debug_rounds=res.rounds)
        if res.outcome == "passed":
            return NodeResult(True)
        if res.outcome == "debug_limit":
            self.debug_limit = True
            return NodeResult(False, f"tests still failing after {res.rounds} debug rounds")
        return NodeResult(False, "cancelled" if res.outcome == "cancelled" else "the debugger failed")

    def _debugging_gate(self) -> NodeResult:
        violation = self._audit("debugging")
        if violation:
            return NodeResult(False, violation)
        verdict, notes = self._review("debugging", "Final test output:\n" + (
            self.store.last_test_run.output[-1500:] if self.store.last_test_run else "none"))
        self.store.write_handoff("debugging", f"debug rounds: {self.recorder.debug_rounds}; "
                                 f"tests {'pass' if self.store.last_test_run and self.store.last_test_run.passed else 'fail'}")
        return NodeResult(True)

    # ---- finish ----
    def _finish(self, outcome: str, error: str | None) -> None:
        self._persist_metrics()
        st = self.store
        sched = self._scheduler
        failed = [n.id for n, s in sched.snapshot() if s == Status.FAILED] if sched else []
        skipped = [n.id for n, s in sched.snapshot() if s in (Status.SKIPPED, Status.CANCELLED)] if sched else []
        if error:
            self.warnings.append(error)
        for n, s in (sched.snapshot() if sched else []):
            if s == Status.FAILED and self._executor and n.id in self._executor.results:
                err = self._executor.results[n.id].error
                if err:
                    self.warnings.append(f"{n.id} failed: {err}")
        exit_code = 0 if outcome == "passed" else 1
        ended = _iso_now()
        changes = read_changes(st.dir / "changes")
        extras = st.extras()
        last = st.last_test_run
        summary = self.recorder.finish(
            run_id=st.run_id, idea=self.idea[:200], outcome=outcome, exit_code=exit_code,
            started=datetime.fromtimestamp(self._started_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            ended=ended, wall_seconds=self._wall_seconds(), debug_max_rounds=self.fs.debug_max_rounds,
            failed_tasks=failed, skipped_tasks=skipped, corrections=extras.get("corrections", {}),
            revisions=extras.get("revisions", {}), unresolved_unknowns=[u[0] for u in st.open_unknowns()],
            resumed=self.resumed, scope_violations=self.scope_violations, changes=changes,
            stages=list(self.fs.stages), token_budgets=self._budgets())
        data = summary.to_dict()
        if self._stage_hooks_blocked:
            data["blocked_by_hook"] = dict(self._stage_hooks_blocked)
            for stage, reason in self._stage_hooks_blocked.items():
                self.warnings.append(f"stage {stage} blocked_by_hook: {reason}")
        import json
        st.write_runtime("summary.json", json.dumps(data, indent=2) + "\n")
        st.write_runtime("summary.md", summary.render_md())
        st.update_extras(state=outcome)
        self._write_trace()
        self._project_log(changes)
        report = render_report(data, self.warnings, last.output if last and not last.passed else "", str(st.dir))
        if self.iterate_of and self.cr_id:
            if outcome == "passed":
                iterate.set_cr_status(self.workspace.root, self.cr_id, "applied")
            a = self._affected.describe() if self._affected else {}
            report += (f"\n\nChange request {self.cr_id} ({'applied' if outcome == 'passed' else 'still open'}), base run "
                       f"{self.iterate_of}\n  tasks re-run: {', '.join(a.get('tasks', [])) or 'none'}\n"
                       f"  tasks kept: {', '.join(sorted(self._restored)) or 'none'}\n"
                       f"  version: {self._next_version()}\n")
        self.result = RunResult(outcome, exit_code, st.run_id, str(st.dir), data, report, list(self.warnings))
        self.bus.publish("metrics", totals=self.recorder.totals())
        self.bus.publish("run_finished", state=outcome, outcome=outcome, exit_code=exit_code,
                         summary_path=str(st.dir / "summary.json"))

    def _budgets(self) -> dict:
        per_role = {r: s.get("token_budget") for r, s in self.fs.roles.items() if s.get("token_budget")}
        return {"run": self.fs.token_budget, "per_role": per_role} if (per_role or self.fs.token_budget) else {}

    def _project_log(self, changes: list[dict]) -> None:
        try:
            log = ChangeLog(self.workspace)
            log.begin_task(f"factory: {self.idea[:60]}")
            last: dict[str, str] = {}
            for c in changes:
                last[c["path"]] = c["reason"]
                log.record(c["action"], c["path"], c["reason"])
            log.end_task(None, "done")
        except Exception:  # noqa: BLE001
            pass
