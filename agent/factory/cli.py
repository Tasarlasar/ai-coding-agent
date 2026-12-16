"""Run a goal locally, or explicitly refresh its Neo4j workspace index."""
from __future__ import annotations

import argparse

from agent.factory.knowledge import KnowledgeGraph
from agent.factory.runner import MODES, FactoryRunner
from agent.factory.stub_scripts import goal_script
from agent.providers.fake import FakeProvider
from agent.workspace import Workspace, WorkspaceError


def main(argv: list[str]) -> int:
    from agent import cli
    parser = argparse.ArgumentParser(prog="ciro factory", description="Run a local Qwen3 coding goal")
    parser.add_argument("goal", nargs="?")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--mode", choices=MODES, default="autonomous")
    parser.add_argument("--max-steps", type=int, default=None, help="shared model call budget (1–200)")
    parser.add_argument("--check-command", help="Run this test command after an edit and after a repair")
    parser.add_argument("--stub", action="store_true", help="offline scripted demo")
    parser.add_argument("--index", action="store_true", help="sync this workspace to local Neo4j")
    parser.set_defaults(model=None, api_base=None)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if args.max_steps is not None and not 1 <= args.max_steps <= 200:
        print("Choose a step budget between 1 and 200.")
        return 2
    if args.check_command is not None and (args.index or args.stub):
        print("Use --check-command with a live goal.")
        return 2
    if (args.index and (args.goal or args.stub)) or (not args.index and not 1 <= len((args.goal or "").strip()) <= 4000):
        print("Provide one goal of 1–4000 characters or use --index alone.")
        return 2
    session = None
    try:
        ws = Workspace.validate(args.workspace)
        session = cli.Session(args, ws)
        settings = session.load().settings
        if args.index:
            read = settings.permissions["read"]
            if read == "deny" or (read == "ask" and cli._confirm("Read workspace source for Neo4j?") == "no"):
                print("Indexing requires workspace read access.")
                return 1
            updated, removed = KnowledgeGraph(ws).sync()
            print(f"Indexed {updated} changed files, removed {removed} stale files.")
            return 0
        session.build_registries(settings)
        provider = FakeProvider(goal_script()) if args.stub else None
        runner = FactoryRunner(ws, settings, provider, mode=args.mode, confirm=cli._confirm,
                               session_allow=session.session_allow, hook_runner=session.hooks, emit=cli._emit,
                               check_command=args.check_command)
        result = runner.run(args.goal.strip())
        if args.check_command:
            print("Requested checks:", ", ".join(runner.check_results) or "none")
            if runner.check_pending:
                print("The latest edit has not been checked.")
        print(f"Run {runner.store.run_id} · {result.outcome} · {result.steps} model calls")
        return 0 if result.outcome in ("changed", "answered") else 1
    except (ValueError, WorkspaceError, OSError) as exc:
        print(f"Cannot run goal: {exc}")
        return 2
    finally:
        if session:
            session.close_registries()
