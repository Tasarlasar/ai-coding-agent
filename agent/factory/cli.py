"""`python -m agent factory "<idea>" --workspace DIR`: progress display, checkpoint prompts, final report."""
from __future__ import annotations

import argparse
import os
import queue
import sys
import time
from typing import Callable

from agent import config
from agent.config import ConfigError
from agent.factory.stacks import STACK_CHOICES, apply_stack
from agent.factory.config import (command_problem, DEFAULT_PREFIXES, load_factory_settings,
                                  resolve_api_key, resolve_role_model)
from agent.factory import iterate
from agent.factory.roles import ROLES
from agent.factory.runner import FactoryRunner
from agent.mcp import MCPRegistry, load_mcp_configs
from agent.factory.store import valid_run_id

MAX_IDEA = 4000
STUB_GRANT = {"write", "edit", "shell"}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent factory", description="Run the agentic software factory")
    p.add_argument("idea", nargs="?", help="what to build (1-4000 characters); after `iterate`, the change request")
    p.add_argument("--run", metavar="RUN_ID", help="iterate: base run (default: the latest finished run)")
    p.add_argument("--force-base", action="store_true", help="iterate: allow a base run that did not finish")
    p.add_argument("--workspace", help="workspace directory the agents may work in")
    p.add_argument("--model", help="default model for every role")
    p.add_argument("--api-base", help="OpenAI-compatible endpoint, e.g. http://localhost:8000/v1")
    p.add_argument("--max-steps", type=int, help="per-agent model call limit override")
    p.add_argument("--concurrency", type=int, help="parallel agents (1-8, default 3)")
    p.add_argument("--debug-rounds", type=int, help="debug rounds (1-20, default 5)")
    p.add_argument("--stub", action="store_true", help="offline demo with scripted agents (no model, no key)")
    p.add_argument("--yes-checkpoints", action="store_true", help="approve every checkpoint automatically")
    p.add_argument("--resume", metavar="RUN_ID", help="continue an earlier run")
    p.add_argument("--git-commits", action="store_true", help="commit each finished task in the workspace repository")
    p.add_argument("--stack", choices=STACK_CHOICES, default="auto",
                   help="target stack; auto lets the Architect choose and record it in design.md")
    p.add_argument("--test-command", help="command that runs the tests, e.g. 'pytest -q'")
    p.add_argument("--grant", help="comma list of write,edit,shell to allow for this run without asking")
    p.add_argument("--no-color", action="store_true", help="accepted for compatibility; output is plain text")
    return p


def _line(ev) -> str | None:
    """One progress line for an event, or None for events that are not shown."""
    d, t = ev.data, ev.type
    stamp = ev.ts[11:19]
    if t == "stage_started":
        return f"[{stamp}] stage {ev.stage} started"
    if t == "agent_started":
        return f"[{stamp}] {ev.role} started {ev.task_id}" + (f" (run {d['run']})" if d.get("run", 1) > 1 else "")
    if t == "agent_finished":
        return f"[{stamp}] {ev.task_id} {'done' if d.get('ok') else 'failed (' + str(d.get('outcome')) + ')'}"
    if t == "validation" and not d.get("ok"):
        return f"[{stamp}] validation {ev.stage}: {len(d['problems'])} problem(s), asking for a correction"
    if t == "review":
        return f"[{stamp}] review {ev.stage}: {d['verdict']}"
    if t == "debug_round" and not d.get("retested"):
        return f"[{stamp}] debug round {d['round']}/{d['max']}"
    if t == "test_run":
        return f"[{stamp}] tests {'passed' if d['passed'] else 'failed'}"
    if t == "backoff":
        return f"[{stamp}] rate limited, retry {d['attempt']} in {d['delay_s']}s"
    if t == "scope_violation":
        return f"[{stamp}] scope violation: {d.get('path')} ({d.get('via')})"
    if t in ("warning", "error"):
        return f"[{stamp}] {t}: {d.get('message')}"
    if t == "node_status" and d.get("status") == "failed":
        return f"[{stamp}] {d['node_id']} FAILED: {d.get('reason')}"
    return None


def _checkpoint_prompt(runner, ev, input_fn, out) -> None:
    d = ev.data
    out(f"\nCheckpoint {d['checkpoint_id']}: {d['summary']}")
    out("  artifacts: " + ", ".join(f".factory/runs/{ev.run_id}/{a}" for a in d["artifacts"]))
    while True:
        try:
            answer = input_fn("  [a]pprove / [r]eject <note> / [x] abort: ").strip()
        except EOFError:
            out("  no input available; aborting the run")
            answer = "x"
        word, _, note = answer.partition(" ")
        action = {"a": "approve", "approve": "approve", "r": "reject", "reject": "reject",
                  "x": "abort", "abort": "abort"}.get(word.lower())
        if action is None:
            out("  enter a, r <note> or x")
            continue
        try:
            runner.checkpoints.resolve(d["checkpoint_id"], action, note)
            return
        except ValueError as exc:
            out(f"  {exc}")
        except KeyError:
            return


def main(argv: list[str], *, input_fn: Callable[[str], str] = input, out: Callable[[str], None] = print,
         exit_fn: Callable[[int], None] = os._exit, provider_factory=None) -> int:
    """Entry point of the factory command. Returns the process exit code."""
    iterating = argv[:1] == ["iterate"]  # `agent factory iterate "<change request>"`
    try:
        args = _parser().parse_args(argv[1:] if iterating else argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    idea = (args.idea or "").strip()
    if iterating and args.resume is not None:
        out("iterate starts a new run; to continue an interrupted iteration use: agent factory --resume RUN_ID")
        return 2
    if args.resume is None and not idea:
        out("a change request is required: agent factory iterate \"<what to change>\" --workspace DIR" if iterating
            else "an idea is required: agent factory \"<what to build>\" --workspace DIR")
        return 2
    if args.resume is None and not iterating:
        idea = apply_stack(idea, args.stack)
    if len(idea) > MAX_IDEA:
        out(f"the idea is too long ({len(idea)} characters, limit {MAX_IDEA})")
        return 2
    if args.concurrency is not None and not 1 <= args.concurrency <= 8:
        out("--concurrency must be between 1 and 8")
        return 2
    if args.debug_rounds is not None and not 1 <= args.debug_rounds <= 20:
        out("--debug-rounds must be between 1 and 20")
        return 2
    if args.resume is not None and not valid_run_id(args.resume):
        out("invalid run id")
        return 2
    if args.test_command and command_problem(args.test_command, DEFAULT_PREFIXES):
        out(f"--test-command rejected: {command_problem(args.test_command, DEFAULT_PREFIXES)}")
        return 2
    from agent import cli as main_cli
    workspace = main_cli._choose_workspace(args.workspace)
    if workspace is None:
        return 1
    if args.resume and not (workspace.root / ".factory" / "runs" / args.resume).is_dir():
        out("no such run")
        return 2
    base_run = None
    if iterating:
        base_run, problem = iterate.pick_base(workspace.root, args.run, args.force_base)
        if problem:
            out(problem)
            return 2
    overrides = {k: v for k, v in (("model", args.model), ("api_base", args.api_base),
                                   ("max_steps", args.max_steps)) if v is not None}
    if args.stub and "model" not in overrides:
        overrides["model"] = "stub"
    loaded = config.load_settings(workspace.root, overrides)
    for w in loaded.warnings:
        out(f"warning: {w}")
    fs, fwarn = load_factory_settings(workspace.root, {
        "concurrency": args.concurrency, "debug_max_rounds": args.debug_rounds,
        "git_commits": True if args.git_commits else None, "test_command": args.test_command})
    for w in fwarn:
        out(f"warning: {w}")
    base = loaded.settings
    session_allow: set[str] = set()
    if args.stub:
        session_allow |= STUB_GRANT
        factory = provider_factory
        if factory is None:
            from agent.factory.stub_scripts import StubProviderFactory
            factory = StubProviderFactory(iterate_cr=iterate.peek_next_cr(workspace.root) if iterating else None)
    else:
        from agent.factory.agents import litellm_provider_factory
        from agent.providers.litellm_provider import LiteLLMProvider
        factory = provider_factory or litellm_provider_factory
        if provider_factory is None:
            for role in ROLES:
                spec = resolve_role_model(role, fs, base, loaded.sources.get("max_steps") != "default")
                try:
                    key = resolve_api_key(spec, base)
                except ConfigError as exc:
                    out(f"{role}: {exc}")
                    return 1
                problem = (f"{role}: no model set; use --model NAME" if not spec.model
                           else LiteLLMProvider.preflight(spec.model, key, spec.api_base))
                if problem:
                    out(problem)
                    return 1
        if args.grant:
            session_allow |= {g.strip() for g in args.grant.split(",") if g.strip() in STUB_GRANT}
        else:
            try:
                answer = input_fn("Factory agents will write files within their role scopes and run shell "
                                  "commands for tests. Grant write+edit for this run? [y/N] ")
            except EOFError:
                answer = ""
            if answer.strip().lower() in ("y", "yes"):
                session_allow |= {"write", "edit"}

    def confirm(prompt: str) -> str:
        try:
            ans = input_fn(f"{prompt} [y/n/a]: ").strip().lower()
        except EOFError:
            return "no"
        return {"y": "yes", "yes": "yes", "a": "always", "always": "always"}.get(ans, "no")

    try:
        mcp_registry = MCPRegistry(load_mcp_configs(workspace.root), workspace, base,
                                   confirm=lambda p: "no")  # headless: first-enable must happen interactively
        runner = FactoryRunner(workspace, base, fs, factory, "" if iterating else idea, resume=args.resume,
                               iterate_of=base_run, change_request=idea if iterating else "", confirm=confirm,
                               session_allow=session_allow, auto_checkpoints=args.yes_checkpoints,
                               stub=args.stub, max_steps_explicit=loaded.sources.get("max_steps") != "default",
                               config_warnings=[], mcp_registry=mcp_registry)
    except (ValueError, FileNotFoundError) as exc:
        out(str(exc))
        return 2
    events: queue.Queue = queue.Queue()
    runner.bus.subscribe(events.put_nowait)
    out(f"Workspace: {workspace.root}")
    out(f"Run {runner.store.run_id} (artifacts in .factory/runs/{runner.store.run_id}/)")
    handle = runner.start()
    interrupted = False
    while True:
        try:
            try:
                ev = events.get(timeout=0.2)
            except queue.Empty:
                if handle.done and events.empty():
                    break
                continue
            line = _line(ev)
            if line:
                out(line)
            if ev.type == "checkpoint_requested" and not ev.data.get("auto"):
                _checkpoint_prompt(runner, ev, input_fn, out)
        except KeyboardInterrupt:
            if interrupted:
                out("forced exit; run state may be incomplete")
                exit_fn(130)
                return 130
            interrupted = True
            out("cancelling... (Ctrl-C again to force)")
            handle.cancel("interrupted")
    handle.wait()
    result = runner.result
    out("")
    out(result.report)
    mcp_registry.close()  # the headless run owned the registry
    return result.exit_code
