"""Stack templates and the machine-readable run commands block of design.md. Pure."""
from __future__ import annotations
import shlex
from agent.factory.config import DEFAULT_PREFIXES, command_problem
from agent.factory.formats import Document, fenced_blocks

STACKS = ("python-cli", "python-api", "static-web", "node")
STACK_CHOICES = ("auto",) + STACKS
COMMAND_KEYS = ("stack", "install_command", "build_command", "test_command", "run_command",
                "smoke_command", "lint_command")
REQUIRED_COMMAND_KEYS = ("stack", "test_command")
EXTRA_PREFIXES = (("node", "--test"), ("node", "--check"), ("npm", "run"), ("npm", "install"),
                  ("python", "-m", "pip", "install"), ("python", "-m", "http.server"),
                  ("python", "-m", "build"), ("python", "-m", "ruff", "check"), ("ruff", "check"),
                  ("mypy",), ("python", "-m", "mypy"))
STACK_PROFILES = {
    "python-cli": {
        "layout": ["pyproject.toml", "<pkg>/__init__.py", "<pkg>/__main__.py", "<pkg>/cli.py",
                   "tests/unit/", "tests/integration/"],
        "commands": {"stack": "python-cli", "install_command": "python -m pip install -e .",
                     "test_command": "python -m pytest -q", "run_command": "python -m <pkg> --help",
                     "lint_command": "ruff check ."},
        "manifest": "pyproject.toml"},
    "python-api": {
        "layout": ["pyproject.toml", "<pkg>/__init__.py", "<pkg>/app.py", "<pkg>/__main__.py",
                   "tests/unit/", "tests/integration/"],
        "commands": {"stack": "python-api", "install_command": "python -m pip install -e .",
                     "test_command": "python -m pytest -q", "run_command": "python -m <pkg>",
                     "lint_command": "ruff check ."},
        "manifest": "pyproject.toml"},
    "static-web": {
        "layout": ["index.html", "src/app.js", "src/style.css", "package.json", "tests/app.test.js"],
        "commands": {"stack": "static-web", "test_command": "node --test",
                     "run_command": "python -m http.server 8000", "lint_command": "node --check src/app.js"},
        "manifest": "package.json"},
    "node": {
        "layout": ["package.json", "src/index.js", "tests/index.test.js"],
        "commands": {"stack": "node", "install_command": "npm install", "test_command": "node --test",
                     "run_command": "node src/index.js", "lint_command": "node --check src/index.js"},
        "manifest": "package.json"},
}
NODE_STACKS = ("static-web", "node")


def allowed_prefixes(base: tuple = DEFAULT_PREFIXES) -> tuple:
    """Command prefixes accepted for design commands: the test prefixes plus the stack tooling."""
    return tuple(base) + EXTRA_PREFIXES


def stack_line(stack: str) -> str:
    """The sentence appended to the idea when the user picks a stack."""
    return f"Target stack: {stack}. Design, code and test for this stack."


def apply_stack(idea: str, stack: str | None) -> str:
    """Append the target stack to the idea; 'auto' or empty leaves the Architect to choose."""
    if not stack or stack == "auto":
        return idea
    if stack not in STACKS:
        raise ValueError("stack must be one of " + ", ".join(STACK_CHOICES))
    return f"{idea}\n\n{stack_line(stack)}"


def requested_stack(idea: str) -> str | None:
    """Return the stack the user named in the idea, else None."""
    for stack in STACKS:
        if stack_line(stack) in idea:
            return stack
    return None


def architect_advice(stack: str | None = None) -> str:
    """Text for the Architect: the stack templates and the exact commands block to write."""
    names = (stack,) if stack in STACKS else STACKS
    lines = ["Stack templates (choose one" + ("" if stack not in STACKS else f"; the user chose {stack}") + "):"]
    for n in names:
        p = STACK_PROFILES[n]
        lines.append(f"- {n}: files {', '.join(p['layout'])}; manifest {p['manifest']}")
        lines.append("  commands: " + "; ".join(f"{k}: {v}" for k, v in p["commands"].items()))
    lines.append("design.md needs '## Run commands' with one fenced block of 'key: value' lines. Keys: "
                 + ", ".join(COMMAND_KEYS) + ". stack and test_command are required.")
    return "\n".join(lines)


def parse_commands(doc: Document | None) -> tuple[dict, list[str]]:
    """Read the '## Run commands' fenced block of design.md. Returns (commands, problems)."""
    if doc is None:
        return {}, ["design.md is missing"]
    if "Run commands" not in doc.section_names():
        return {}, ["missing section '## Run commands'"]
    start = next(s.line for s in doc.sections if s.name == "Run commands")
    ends = [s.line for s in doc.sections if s.line > start]
    lines = doc.text.splitlines()[start:(ends[0] - 1 if ends else None)]
    blocks = fenced_blocks("\n".join(lines))
    if len(blocks) != 1:
        return {}, ["'## Run commands' needs exactly one fenced block"]
    cmds: dict = {}
    problems: list[str] = []
    for raw in blocks[0][1].splitlines():
        if not raw.strip():
            continue
        key, sep, value = raw.partition(":")
        key, value = key.strip(), value.strip()
        if not sep or key not in COMMAND_KEYS:
            problems.append(f"unknown run command line {raw.strip()[:60]!r}")
        elif key in cmds:
            problems.append(f"duplicate run command key '{key}'")
        else:
            cmds[key] = value
    return cmds, problems


def validate_commands(cmds: dict, expected_stack: str | None = None, prefixes: tuple | None = None) -> list[str]:
    """Return problems with a parsed commands block (stack, required keys, allowed commands)."""
    prefixes = prefixes or allowed_prefixes()
    out = [f"run command '{k}' is required" for k in REQUIRED_COMMAND_KEYS if not cmds.get(k)]
    stack = cmds.get("stack")
    if stack and stack not in STACKS:
        out.append("stack must be one of " + ", ".join(STACKS))
    elif stack and expected_stack and stack != expected_stack:
        out.append(f"stack must be {expected_stack} (the user chose it), not {stack}")
    for key in COMMAND_KEYS[1:]:
        if cmds.get(key):
            use = prefixes
            if key in ("run_command", "smoke_command"):  # project entry points: only the shell rules apply
                first = cmds[key].split()[:1]
                use = (tuple(first),) if first else ()
            why = command_problem(cmds[key], use)
            if why:
                out.append(f"{key} {why}")
    return out


def tool_needed(command: str) -> str | None:
    """Return the executable a node command needs (node or npm), else None."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    return tokens[0] if tokens and tokens[0] in ("node", "npm") else None
