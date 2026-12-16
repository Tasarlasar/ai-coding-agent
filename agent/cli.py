"""Command line interface. The only module that talks to the user."""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import uuid
from collections.abc import Callable

from agent import config
from agent.changelog import ChangeLog
from agent.config import CATEGORIES, MODES, UNSET, ConfigError, LoadedSettings
from agent.context import ContextManager
from agent.hooks import HookRunner, load_hooks
from agent.hooks.events import build_payload
from agent.loop import AgentLoop
from agent.mcp import MCPRegistry, load_mcp_configs
from agent.permissions import PermissionGate
from agent.providers.ollama import MODEL, THINKING_MODEL
from agent.skills import SkillRegistry
from agent.textutil import NO_INPUT_HINT, clean_input
from agent.tools import build_tools
from agent.workspace import Workspace, WorkspaceError

HELP = "Commands: /config, /workspace, /mcp, /skills, /help, /exit. #<skill> pins a skill; any other line is a task."


def _emit(kind: str, text: str) -> None:
    if kind in ("assistant", "info", "tool"):
        print(text)
    elif kind == "result":
        print(f"   {text}")
    else:
        print(f"[{kind}] {text}")


def _confirm(prompt: str) -> str:
    try:
        answer = input(f"{prompt} [y/n/a]: ").strip().lower()
    except EOFError:
        return "no"
    return {"y": "yes", "yes": "yes", "a": "always", "always": "always"}.get(answer, "no")


def select_workspace(flag: str | None, input_fn: Callable[[str], str], state: dict,
                     out: Callable[[str], None] = print) -> Workspace | None:
    """Return a validated Workspace, or None when input ends (EOF)."""
    if flag:
        try:
            return Workspace.validate(flag)
        except WorkspaceError as exc:
            out(f"--workspace: {exc}")
    remembered = state.get("last_workspace")
    if remembered:
        try:
            Workspace.validate(remembered)
        except WorkspaceError:
            remembered = None
    while True:
        prompt = (f"Workspace directory [Enter] to use {remembered} or type a new path: "
                  if remembered else "Workspace directory (required): ")
        try:
            answer = input_fn(prompt).strip()
        except EOFError:
            return None
        if not answer and remembered:
            answer = remembered
        try:
            return Workspace.validate(answer)
        except WorkspaceError as exc:
            out(str(exc))


def _choose_workspace(flag: str | None) -> Workspace | None:
    ws = select_workspace(flag, input, config.load_state())
    if ws is not None:
        try:
            config.save_last_workspace(str(ws.root))
        except OSError as exc:
            print(f"could not remember workspace: {exc}")
    return ws


def _ask(prompt: str) -> str | None:
    try:
        return input(prompt).strip()
    except EOFError:
        return None


class Session:
    """State that lives for one CLI run."""

    def __init__(self, args: argparse.Namespace, workspace: Workspace):
        self.args = args
        self.workspace = workspace
        self.session_allow: set[str] = set()
        self.honor_loosening: dict[str, bool] = {}
        self.mcp: MCPRegistry | None = None  # once per session, built in main()
        self.skills: SkillRegistry | None = None  # once per session, built in main()
        self.hooks: HookRunner | None = None  # once per session, built in main()
        self.session_id = uuid.uuid4().hex[:12]

    def build_registries(self, settings) -> None:
        """(Re)build the once-per-session registries for the current workspace."""
        self.close_registries()
        self.mcp = MCPRegistry(load_mcp_configs(self.workspace.root), self.workspace,
                               settings, confirm=_confirm)
        self.skills = SkillRegistry(self.workspace.root,
                                     body_max_chars=getattr(settings, "skill_body_max_chars", 4000))
        self.hooks = HookRunner(load_hooks(self.workspace.root), self.workspace,
                                self.session_id)
        self.hooks.fire("session_start", build_payload(
            self.session_id, "session_start", workspace=str(self.workspace.root)))

    def close_registries(self) -> None:
        """Tear the session registries down (workspace change, shutdown)."""
        if self.mcp is not None:
            self.mcp.close()
            self.mcp = None
        if self.hooks is not None:
            self.hooks.close()
            self.hooks = None

    def overrides(self) -> dict:
        """Return the command line flags that override saved settings."""
        return {k: v for k, v in (("model", self.args.model), ("api_base", self.args.api_base),
                                  ("max_steps", self.args.max_steps)) if v is not None}

    def load(self) -> LoadedSettings:
        """Load settings, asking once per workspace whether to honor loosened permissions."""
        loaded = config.load_settings(self.workspace.root, self.overrides())
        key = str(self.workspace.root)
        loose = config.loosened_categories(loaded)
        if loose and key not in self.honor_loosening:
            names = ", ".join(f"{c}={loaded.settings.permissions[c]}" for c in loose)
            answer = _ask(f"Workspace config loosens permissions ({names}). Honor it for this session? [y/N] ")
            self.honor_loosening[key] = (answer or "").lower() in ("y", "yes")
        if loose and not self.honor_loosening.get(key, False):
            merged = {**self.overrides(), **config.overrides_without_loosening(loaded)}
            loaded = config.load_settings(self.workspace.root, merged)
        return loaded

    def print_warnings(self, loaded: LoadedSettings) -> None:
        """Print config and credential warnings."""
        for w in loaded.warnings:
            print(f"warning: {w}")
        cw = config.credentials_warning()
        if cw:
            print(f"warning: {cw}")

    def change_workspace(self, workspace: Workspace) -> None:
        """Switch to another workspace and reset the session-wide 'always' grants."""
        self.workspace = workspace
        self.session_allow = set()
        self.build_registries(self.load().settings)


def _provider_problem(settings, api_key: str | None) -> str | None:
    if not settings.model or settings.model == MODEL:
        return None
    from agent.providers.litellm_provider import LiteLLMProvider
    return LiteLLMProvider.preflight(settings.model, api_key, settings.api_base)


def _skill_index(session: Session) -> str:
    """The always-included index plus the bodies of skills pinned this session."""
    reg = session.skills
    if reg is None:
        return ""
    parts = [reg.index_snippet()]
    for skill in reg.pinned():
        parts.append(f"## Skill: {skill.name}\n\n{reg.body(skill)}")
    return "\n\n".join(p for p in parts if p)


def _run_task(session: Session, request: str) -> None:
    settings = session.load().settings
    if not session.args.model or not settings.model or settings.model == MODEL:
        from agent.factory.runner import FactoryRunner
        try:
            runner = FactoryRunner(session.workspace, settings, mode="interactive", confirm=_confirm,
                                   session_allow=session.session_allow, hook_runner=session.hooks, emit=_emit)
            result = runner.run(request)
            print(f"Local session: {result.outcome} ({result.steps} calls)")
        except (OSError, WorkspaceError, ValueError) as exc:
            _emit("error", str(exc))
        return
    api_key = config.resolve_api_key(os.environ)
    problem = _provider_problem(settings, api_key)
    if problem:
        print(problem)
        return
    from agent.providers.litellm_provider import LiteLLMProvider
    provider = LiteLLMProvider(settings.model, api_key, settings.api_base)
    gate = PermissionGate(settings, _confirm, session.session_allow, session.workspace)
    context = ContextManager(provider, settings, lambda msg: _emit("warning", msg))
    tools = {**build_tools(), **(session.mcp.all_tools() if session.mcp else {})}
    loop = AgentLoop(provider, tools, session.workspace, settings, gate, context,
                    ChangeLog(session.workspace), _emit,
                    skill_registry=session.skills, skill_index=_skill_index(session),
                    hook_runner=session.hooks)
    try:
        loop.run_task(request)
    except KeyboardInterrupt:
        print("\ninterrupted")


def _menu_rows(loaded: LoadedSettings) -> list[str]:
    rows = []
    for i, cat in enumerate(CATEGORIES, 1):
        mode = loaded.settings.permissions[cat]
        rows.append(f" {i}. {cat:<6} {mode:<6} [{loaded.sources[f'permissions.{cat}']}]")
    n = len(CATEGORIES)
    rows.append(f" {n + 1}. model  {loaded.settings.model or '(not set)'}  [{loaded.sources['model']}]")
    rows.append(f" {n + 2}. set API key")
    rows.append(" q. back")
    return rows


def config_menu(session: Session) -> None:
    """Interactive /config menu for permissions, model and API key."""
    ws = session.workspace.root
    while True:
        loaded = config.load_settings(ws, session.overrides())
        print(f"Config (workspace: {ws})")
        print("\n".join(_menu_rows(loaded)))
        choice = _ask("select: ")
        if choice is None or choice.lower() in ("q", ""):
            return
        try:
            n = int(choice)
        except ValueError:
            print("enter a number or q")
            continue
        try:
            if 1 <= n <= len(CATEGORIES):
                _edit_permission(loaded, CATEGORIES[n - 1], ws)
            elif n == len(CATEGORIES) + 1:
                value = _ask("model name (global setting, blank to cancel): ")
                if value:
                    config.save_setting("global", "model", value, ws)
            elif n == len(CATEGORIES) + 2:
                key = getpass.getpass("API key (input hidden, blank to cancel): ").strip()
                if key:
                    config.save_api_key(key)
                    print("API key saved")
                    cw = config.credentials_warning()
                    if cw:
                        print(f"warning: {cw}")
            else:
                print("no such row")
        except (OSError, ConfigError) as exc:
            print(f"could not save: {exc}")
        except EOFError:
            return


def mcp_status_lines(reg: MCPRegistry | None) -> list[str]:
    """Human-readable /mcp report: one line per configured server."""
    if reg is None:
        return ["no MCP servers (registry not built)"]
    rows = reg.status()
    if not rows:
        return ["no MCP servers configured"]
    out = []
    for row in rows:
        line = (f"{row['name']:<20} {row['transport']:<8} {row['state']:<15} "
                f"tools: {row['tool_count']}")
        if row.get("last_error"):
            line += f"  last error: {row['last_error']}"
        out.append(line)
    return out


def _edit_permission(loaded: LoadedSettings, cat: str, ws) -> None:
    current = loaded.settings.permissions[cat]
    mode = _ask(f"{cat} mode (allow/ask/deny/unset) [{current}]: ")
    if not mode:
        return
    if mode != "unset" and mode not in MODES:
        print("invalid mode")
        return
    default_scope = "w" if loaded.sources[f"permissions.{cat}"] == "workspace" else "g"
    scope = (_ask(f"scope: [g]lobal or [w]orkspace [{default_scope}]: ") or default_scope).lower()
    if scope not in ("g", "w"):
        print("invalid scope")
        return
    scope_name = "global" if scope == "g" else "workspace"
    config.save_setting(scope_name, f"permissions.{cat}", UNSET if mode == "unset" else mode, ws)
    print(f"saved {cat}={mode} ({scope_name})")


def main(argv: list[str] | None = None) -> int:
    """Entry point: parse flags, select the workspace, then run the prompt loop. Returns an exit code."""
    args_list = sys.argv[1:] if argv is None else list(argv)
    if args_list and args_list[0] == "factory":
        from agent.factory.cli import main as factory_main
        return factory_main(args_list[1:])
    if args_list and args_list[0] == "ide":
        try:
            from agent.ide.launcher import main as ide_main
        except ImportError:
            print("the IDE is not available in this installation")
            return 2
        return ide_main(args_list[1:])
    parser = argparse.ArgumentParser(prog="ciro", description="Ciro, a local AI coding agent")
    parser.add_argument("--workspace", help="workspace directory the agent may work in")
    parser.add_argument("--model", help="explicit provider override (default: local Qwen3 4B Instruct)")
    parser.add_argument("--max-steps", type=int, help="maximum model calls per task (default 25)")
    parser.add_argument("--api-base", help="custom API base URL (local models)")
    parser.add_argument("--skill", action="append", default=None,
                        help="pin a skill by exact name for the session (repeatable)")
    args = parser.parse_args(argv)

    workspace = _choose_workspace(args.workspace)
    if workspace is None:
        return 1
    session = Session(args, workspace)
    print(f"Workspace: {workspace.root}")
    loaded = session.load()
    session.print_warnings(loaded)
    session.build_registries(loaded.settings)
    if args.skill:
        for name in args.skill:
            if session.skills is None or not session.skills.pin(name):
                print(f"error: unknown skill '{name}'")
                session.close_registries()
                return 2
    problem = _provider_problem(loaded.settings, config.resolve_api_key(os.environ)) if args.model else None
    if not args.model:
        local_model = THINKING_MODEL if config._local_env("THINK") == "1" else MODEL
        print(f"Ciro · Local model: {local_model} · interactive")
    if problem:
        print(f"{problem} (tasks are disabled until fixed; /config is available)")
    print(HELP)
    try:
        while True:
            try:
                raw = input("> ")
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            line = clean_input(raw).strip()
            if not line:
                if raw.strip():
                    print(NO_INPUT_HINT)
                continue
            if line == "/exit":
                return 0
            if line == "/help":
                print(HELP)
            elif line == "/skills":
                reg = session.skills
                if reg is None:
                    print("skills not loaded")
                else:
                    print(reg.index_snippet())
                    pinned = ", ".join(s.name for s in reg.pinned())
                    print(f"pinned this session: {pinned or '(none)'}")
            elif line.startswith("#") and session.skills is not None \
                    and session.skills.get(line[1:].strip()) is not None:
                name = line[1:].strip()
                session.skills.pin(name)
                print(f"pinned skill: {name}")
            elif line == "/config":
                try:
                    config_menu(session)
                except KeyboardInterrupt:
                    print()
            elif line == "/mcp":
                print("\n".join(mcp_status_lines(session.mcp)))
            elif line == "/workspace":
                new = _choose_workspace(None)
                if new is None:
                    return 1
                session.change_workspace(new)
                print(f"Workspace: {new.root}")
                session.print_warnings(session.load())
            else:
                _run_task(session, line)
    finally:
        session.close_registries()


if __name__ == "__main__":
    sys.exit(main())
