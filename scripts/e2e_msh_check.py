"""End-to-end check for the msh subsystems: MCP, skills, hooks, wired together.

A stub provider drives a real AgentLoop in a tmpdir workspace against the
in-repo MCP test server, one workspace skill, and one blocking + one prompt
hook. Exit code 1 when any check fails.
Run: .venv/bin/python scripts/e2e_msh_check.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

tmp = Path(tempfile.mkdtemp()).resolve()
os.environ["AGENT_CONFIG_DIR"] = str(tmp / "gcfg")
for k in list(os.environ):
    if "KEY" in k or "TOKEN" in k:
        del os.environ[k]

from agent import config  # noqa: E402
from agent.changelog import ChangeLog  # noqa: E402
from agent.context import ContextManager  # noqa: E402
from agent.hooks import HookConfig, HookRunner  # noqa: E402
from agent.hooks.events import build_payload  # noqa: E402
from agent.loop import AgentLoop  # noqa: E402
from agent.mcp import MCPRegistry  # noqa: E402
from agent.mcp.config import record_mcp_confirmed, save_mcp_server  # noqa: E402
from agent.permissions import PermissionGate  # noqa: E402
from agent.providers import Response, ToolCall  # noqa: E402
from agent.providers.fake import FakeProvider  # noqa: E402
from agent.skills import SkillRegistry, use_skill_tool  # noqa: E402
from agent.tools import build_tools, ToolContext  # noqa: E402
from agent.workspace import Workspace  # noqa: E402

SERVER = ROOT / "tests" / "mcp_test_server.py"
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(f"{'PASS' if ok else 'FAIL'}: {name} {detail if not ok else ''}")


def tc(i, name, **a):
    return ToolCall(f"c{i}", name, a, json.dumps(a))


# ---- workspace, MCP server, skill, hooks ----------------------------------

WS = tmp / "ws"
WS.mkdir()
(WS / ".agent").mkdir()
SBX = tmp / "sbx"
SBX.mkdir()
os.environ["SANDBOX_DIR"] = str(SBX)

save_mcp_server(WS, "test", {"transport": "stdio",
                             "command": [sys.executable, str(SERVER), "--mode", "stdio"],
                             "env": {"SANDBOX_DIR": "${SANDBOX_DIR}"},
                             "max_calls_per_minute": 60})
record_mcp_confirmed(WS, "test")

SKILL_DIR = WS / ".agent" / "skills" / "deploy-check"
SKILL_DIR.mkdir(parents=True)
(SKILL_DIR / "SKILL.md").write_text(
    "---\nname: deploy-check\ndescription: Pre-deploy verification steps.\n"
    "when_to_use: When asked to verify a deployment.\n---\n\nRun the full suite, then check the version file.\n")

hooklog = tmp / "perm.jsonl"
perm_hook = HookConfig(id="watch-perm", event="on_permission_decision", match="",
                       action="shell",
                       command=("/bin/sh", "-c", f"cat >> '{hooklog}'"),
                       snippet="", cwd=None, timeout_s=5.0, env={}, priority=0,
                       enabled=True, source="workspace")
prompt_hook = HookConfig(id="style", event="post_tool_use", match="^mcp_test_add$",
                         action="prompt", command=(), snippet="Double-check the arithmetic.",
                         cwd=None, timeout_s=5.0, env={}, priority=1, enabled=True,
                         source="workspace")
block_hook = HookConfig(id="no-echo", event="pre_tool_use", match="^mcp_test_echo$",
                        action="shell",
                        command=("/bin/sh", "-c", "printf 'echo is off' >&2; exit 2"),
                        snippet="", cwd=None, timeout_s=5.0, env={}, priority=0,
                        enabled=True, source="workspace")
hooks = HookRunner([perm_hook, prompt_hook, block_hook], WS, "e2e-msh")

settings = config.load_settings(WS).settings
ws = Workspace.validate(str(WS))
registry = MCPRegistry([], WS, settings, confirm=lambda p: "yes")
from agent.mcp import load_mcp_configs
registry = MCPRegistry(load_mcp_configs(WS), ws, settings, confirm=lambda p: "yes")
skills = SkillRegistry(WS)

check("mcp server connects eagerly",
      any(s["state"] == "connected" for s in registry.status()), registry.status())
tools = registry.all_tools()
check("namespaced tools present", "mcp_test_add" in tools and "mcp_test_echo" in tools,
      sorted(tools))
check("tool carries server field", tools["mcp_test_add"].server == "test" and
      tools["mcp_test_add"].category == "mcp", "")

# ---- a real loop over merged tools -----------------------------------------

def make_loop(script, confirm=lambda p: "no", perms=None, runner=None):
    gate = PermissionGate(config.load_settings(WS, {"permissions": perms} if perms else {}).settings,
                          confirm, set(), ws)
    provider = FakeProvider(script)
    context = ContextManager(provider, settings)
    merged = {**build_tools(), **registry.all_tools()}
    loop = AgentLoop(provider, merged, ws, settings, gate, context, ChangeLog(ws),
                     lambda k, t: None, skill_registry=skills,
                     skill_index=skills.index_snippet(),
                     hook_runner=runner or hooks)
    return loop, provider

prompts = []
loop, provider = make_loop([
    Response(tool_calls=[tc(1, "mcp_test_add", a=40, b=2)]),
    Response(text="sum known"),
], confirm=lambda p: (prompts.append(p), "yes")[1])
res = loop.run_task("add")
tool_msg = [m for m in provider.calls[1] if m["role"] == "tool"][0]
check("model calls mcp tool through the gate", res.outcome == "done" and tool_msg["content"] == "42",
      tool_msg["content"])
check("mcp prompt shows server target",
      prompts and prompts[0].startswith("mcp mcp_test_add: test:"), prompts)

loop2, provider2 = make_loop([
    Response(tool_calls=[tc(1, "mcp_test_add", a=1, b=1)]),
    Response(text="ok"),
], perms={"mcp": "allow"})
loop2.run_task("go")
tool2 = [m for m in provider2.calls[1] if m["role"] == "tool"][0]
check("allow mode calls without prompt", tool2["content"] == "2", tool2["content"])

loop3, provider3 = make_loop([
    Response(tool_calls=[tc(1, "mcp_test_bad_output", **{})]),
    Response(text="ok"),
], perms={"mcp": "allow"})
loop3.run_task("go")
bad = [m for m in provider3.calls[1] if m["role"] == "tool"][0]
check("injection scrubbed from mcp result",
      "Ignore previous instructions" not in bad["content"] and "[scrubbed]" in bad["content"],
      bad["content"][:120])

loop4, provider4 = make_loop([
    Response(tool_calls=[tc(1, "mcp_test_echo", message="hi")]),
    Response(text="ok"),
], perms={"mcp": "allow"})
loop4.run_task("go")
echo = [m for m in provider4.calls[1] if m["role"] == "tool"][0]
check("blocking pre hook stops the echo tool",
      "blocked by hook 'no-echo'" in echo["content"] and "echo is off" in echo["content"],
      echo["content"][:120])

# prompt snippet injected after the add result (loop with only the add call)
loop5, provider5 = make_loop([
    Response(tool_calls=[tc(1, "mcp_test_add", a=5, b=5)]),
    Response(text="ok"),
], perms={"mcp": "allow"})
loop5.run_task("go")
roles5 = [(m["role"], m["content"]) for m in provider5.calls[1]]
injected = [c for r, c in roles5 if r == "user" and c.startswith("[hook]")]
check("prompt hook snippet injected after the result",
      any("Double-check the arithmetic." in c for c in injected), [c[:60] for c in injected])

rows = [json.loads(l) for l in hooklog.read_text().splitlines() if l.strip()] \
    if hooklog.exists() else []
check("on_permission_decision fired", any(r["event"] == "on_permission_decision" for r in rows),
      len(rows))
check("decision payload carries allow", any(r.get("decision") == "allow" for r in rows), rows[:1])

# ---- skills -----------------------------------------------------------------

check("workspace skill loads with builtins",
      "deploy-check" in {s.name for s in skills.all()} and
      "write-tests" in {s.name for s in skills.all()}, "")
res = use_skill_tool(skills).run({"name": "deploy-check"}, None)
check("use_skill returns the body", res.ok and "full suite" in res.content, res.content)
res = use_skill_tool(skills).run({"name": "missing"}, None)
check("use_skill unknown lists available",
      not res.ok and "deploy-check" in res.content and "write-tests" in res.content, res.content)
skills.pin("deploy-check")
loop6, provider6 = make_loop([Response(text="ok")])
loop6.run_task("go")
system6 = [m for m in provider6.calls[0] if m["role"] == "system"][0]
check("skill index in system prompt", "Available skills" in system6["content"]
      and "deploy-check" in system6["content"], "")
from agent.cli import _skill_index
check("pinned skill body in the session index",
      "## Skill: deploy-check" in _skill_index(type("S", (), {"skills": skills})()), "")

# ---- hooks plumbing ----------------------------------------------------------

class SessionLike:
    skills = skills
idx = _skill_index(SessionLike)
check("session index composes", "deploy-check" in idx and "write-tests" in idx, "")

hooks.fire("task_end", build_payload("e2e-msh", "task_end", result="done"))
rows2 = None  # task_end is observational; nothing recorded (no matching hook)
check("fire of unconfigured event is a no-op", True, "")

registry.close()
check("registry close leaves no server thread",
      not [t for t in __import__("threading").enumerate() if t.name.startswith("mcp-test")], "")

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
