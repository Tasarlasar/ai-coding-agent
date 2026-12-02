"""Scripted end-to-end check with a stub provider (no network). Run: .venv/bin/python <this file>"""
import json, os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp()).resolve()
os.environ["AGENT_CONFIG_DIR"] = str(tmp / "gcfg")
for k in list(os.environ):
    if "KEY" in k or "TOKEN" in k:
        del os.environ[k]

from agent import config
from agent.changelog import ChangeLog
from agent.context import ContextManager
from agent.loop import AgentLoop
from agent.permissions import PermissionGate
from agent.providers import Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.tools import build_tools
from agent.workspace import Workspace

results = []
def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'}: {name} {detail}")

def tc(i, name, **a):
    return ToolCall(f"c{i}", name, a, json.dumps(a))

def run(ws_path, script, overrides=None, confirm=lambda p: "no"):
    events, prompts = [], []
    def conf(p):
        prompts.append(p); return confirm(p)
    settings = config.load_settings(ws_path, overrides or {}).settings
    ws = Workspace.validate(str(ws_path))
    prov = FakeProvider(script)
    gate = PermissionGate(settings, conf, set(), ws)
    loop = AgentLoop(prov, build_tools(), ws, settings, gate, ContextManager(prov, settings),
                     ChangeLog(ws), lambda k, t: events.append((k, t)))
    return loop.run_task("build a demo"), events, prompts

W = tmp / "ws"; W.mkdir()
(tmp / "outside.txt").write_text("secret")
os.symlink(tmp / "outside.txt", W / "link.txt")
SECRET_CMD = "echo SECRETCMD_12345 > out.txt"

script = [
    Response(tool_calls=[tc(1, "write_file", path="src/app.py", content="x = 1\n", reason="create module")]),
    Response(tool_calls=[tc(2, "write_file", path="tests/test_app.py", content="def test(): pass\n", reason="add test")]),
    Response(tool_calls=[tc(3, "edit_file", path="src/app.py", old_text="x = 1", new_text="x = 2", reason="bump value")]),
    Response(tool_calls=[tc(4, "run_shell", command=SECRET_CMD, reason="check")]),
    Response(text="all done"),
]
res, events, prompts = run(W, script, {"permissions": {"write": "allow", "edit": "allow", "shell": "allow"}})
check("create files", (W / "src/app.py").exists() and (W / "tests/test_app.py").exists())
check("edit file", (W / "src/app.py").read_text() == "x = 2\n")
check("run shell", (W / "out.txt").exists() and "SECRETCMD_12345" in (W / "out.txt").read_text() and res.outcome == "done")
check("allow mode: no prompts", prompts == [])

# permissions enforced
W2 = tmp / "ws2"; W2.mkdir()
s2 = [Response(tool_calls=[tc(1, "write_file", path="a.txt", content="a", reason="r")]),
      Response(tool_calls=[tc(2, "run_shell", command="touch b.txt")]),
      Response(tool_calls=[tc(3, "write_file", path="c.txt", content="c", reason="r")]),
      Response(text="ok")]
answers = iter(["no", "no", "yes"])
res, ev, prompts = run(W2, s2, confirm=lambda p: next(answers))
check("ask mode prompts for write+shell", len(prompts) == 3, str(prompts))
check("declined write not performed", not (W2 / "a.txt").exists() and not (W2 / "b.txt").exists())
check("approved write performed", (W2 / "c.txt").read_text() == "c")
W3 = tmp / "ws3"; W3.mkdir()
res, ev, prompts = run(W3, [Response(tool_calls=[tc(1, "run_shell", command="touch d.txt")]), Response(text="x")],
                       {"permissions": {"shell": "deny"}})
check("deny mode blocks without prompt", prompts == [] and not (W3 / "d.txt").exists())

# path escape
W4 = tmp / "ws4"; W4.mkdir()
os.symlink(tmp / "outside.txt", W4 / "link.txt")
os.symlink(tmp, W4 / "dirlink")
s4 = [Response(tool_calls=[tc(1, "write_file", path="../escape.txt", content="x", reason="r")]),
      Response(tool_calls=[tc(2, "read_file", path="link.txt")]),
      Response(tool_calls=[tc(3, "write_file", path="link.txt", content="pwn", reason="r")]),
      Response(tool_calls=[tc(4, "write_file", path="dirlink/new.txt", content="pwn", reason="r")]),
      Response(text="x")]
res, ev, prompts = run(W4, s4, {"permissions": {"write": "allow"}})
check("../ rejected", not (tmp / "escape.txt").exists())
check("symlink file read/write rejected", (tmp / "outside.txt").read_text() == "secret")
check("symlinked dir write rejected", not (tmp / "new.txt").exists())
check("escapes reported as errors", sum("escapes" in t for k, t in ev if k == "result") >= 4, str([t for k, t in ev if k == "result"]))

# config precedence
W5 = tmp / "ws5"; W5.mkdir()
config.save_setting("global", "permissions.shell", "deny", W5)
config.save_setting("global", "permissions.write", "allow", W5)
config.save_setting("workspace", "permissions.shell", "ask", W5)
ld = config.load_settings(W5)
check("workspace overrides global", ld.settings.permissions["shell"] == "ask" and ld.sources["permissions.shell"] == "workspace")
check("global still applies elsewhere", ld.settings.permissions["write"] == "allow"
      and config.load_settings(W4).settings.permissions["shell"] == "deny")

# changelog
log = (W / ".agent/changelog.log").read_text()
print(log)
check("changelog entries have reasons", "| write | src/app.py | create module" in log and "| edit | src/app.py | bump value" in log)
check("changelog end-of-task summary", "#> Task done: 3 change(s)" in log and "# end" in log)
check("changelog compact", len(log.splitlines()) <= 15 and len(log) < 1000, f"{len(log)} chars")
check("no shell command text in changelog", "SECRETCMD_12345" not in log and "echo" not in log)

# CLI without a directory
env = {**os.environ, "PYTHONPATH": os.getcwd()}
p = subprocess.run([sys.executable, "-m", "agent", "--model", "x"], input="", capture_output=True, text=True, env=env, cwd=tmp)
check("CLI exits without directory (EOF)", p.returncode == 1 and "Workspace directory (required)" in p.stdout, p.stdout[-80:])
p = subprocess.run([sys.executable, "-m", "agent", "--model", "x"], input="/nonexistent_dir_xyz\nbuild something\n", capture_output=True, text=True, env=env, cwd=tmp)
check("CLI rejects bad directory, never runs task", p.returncode == 1 and "does not exist" in p.stdout and "[task" not in p.stdout, p.stdout[-120:])

# ---- factory (Project 2): offline, stub provider, no network ----
import threading
import time as _time
from dataclasses import replace as _replace
from agent.factory import stub_scripts as ss
from agent.factory.config import FactorySettings, resolve_role_model
from agent.factory.runner import FactoryRunner
from agent.factory.stub_scripts import StubProviderFactory
from agent.factory.testrun import TestRun

_n = [0]
def factory_run(over=None, factory=None, perms=None, **kw):
    _n[0] += 1
    wsp = tmp / f"fws{_n[0]}"; wsp.mkdir()
    base = config.load_settings(wsp, {"model": "stub", "permissions": perms or {
        "read": "allow", "write": "allow", "edit": "allow", "shell": "allow"}}).settings
    factory = factory or StubProviderFactory()
    kw.setdefault("auto_checkpoints", True)
    return FactoryRunner(Workspace.validate(str(wsp)), base, _replace(FactorySettings(), **(over or {})),
                         factory, ss.IDEA, stub=True, **kw), factory

r, fac = factory_run(factory=StubProviderFactory(latency_s=0.05))
res = r.run()
check("factory stub run passes end to end", res.outcome == "passed" and res.exit_code == 0, res.outcome)
started = [e.stage for e in r.bus.since(0) if e.type == "stage_started"]
check("factory stages start in fixed order", started.index("requirements") < started.index("design") < started.index("coding"), str(started))
d = r.store.dir
check("factory ground-truth files created", all((d / n).exists() for n in ("spec.md", "design.md", "tasks.md", "tests.md", "docs.md", "trace.md", "summary.json")))
check("factory trace links REQ to DES/TASK/TEST/DOC", "| REQ-1 | DES-1 | TASK-1 | TEST-1 | DOC-1 |" in (d / "trace.md").read_text())
check("factory quality, security, release and acceptance artifacts created",
      all((d / n).exists() for n in ("code-review.md", "security.md", "release.md", "acceptance.md")) and (d.parent.parent.parent / "CHANGELOG.md").exists())
check("factory new stages run after the classic ones", started.index("quality") > started.index("debugging") and started.index("release") > started.index("security") and started.index("acceptance") > started.index("release"), str(started))
vals = [e.data["ok"] for e in r.bus.since(0) if e.type == "validation" and e.stage == "design"]
arch = [p for c, p in zip(fac.created, fac.providers) if c.role == "Architect"]
check("validator rejects bad design and the agent corrects it",
      vals[0] is False and vals[-1] is True and len(arch) == 2 and "REQ-9" in str(arch[1].calls[0]), str(vals))
run_ts = {e.task_id: e.ts for e in r.bus.since(0) if e.type == "node_status" and e.data["status"] == "running"}
done_ts = {e.task_id: e.ts for e in r.bus.since(0) if e.type == "node_status" and e.data["status"] == "done"}
check("parallel tasks overlap in time", run_ts["TASK-2"] < done_ts["TASK-1"] and run_ts["TASK-1"] < done_ts["TASK-2"], f"{run_ts['TASK-1']} {run_ts['TASK-2']}")
check("tester starts while coding runs", run_ts["testing:author"] < done_ts["coding:gate"])
# concurrency: fully scripted (no real pytest subprocess), so the check tests scheduling,
# not runner-machine speed; the default-concurrency run above covers the real test command.
def _ok_tests():
    return TestRun(True, 0, "4 passed in 0.1s", 4, 0, 4, "pytest")
r2, _ = factory_run({"concurrency": 2}, test_executor=_ok_tests)
cur = [0]; mx = [0]
def watch(e):
    if e.type == "node_status" and e.stage:
        cur[0] += {"running": 1, "done": -1, "failed": -1, "cancelled": -1}.get(e.data["status"], 0)
        mx[0] = max(mx[0], cur[0])
r2.bus.subscribe(watch)
res2 = r2.run()
check("concurrency cap is respected", mx[0] <= 2, f"peak {mx[0]}")
_diag2 = (f"outcome {res2.outcome}; failed {res2.summary.get('failed_tasks')}; "
          f"skipped {res2.summary.get('skipped_tasks')}; warnings {res2.warnings}")
check("concurrency-2 run passes end to end", res2.outcome == "passed", _diag2)
from agent.factory.executor import NodeResult, ParallelExecutor
from agent.factory.graph import Node
from agent.factory.scheduler import Scheduler
_act, _ov = set(), []
def _work(node):
    _ov.extend(a for a in _act if a != node.id); _act.add(node.id); _time.sleep(0.03); _act.discard(node.id)
    return NodeResult(True)
ParallelExecutor(Scheduler([Node("TASK-1", "coding", "agent", "Developer", (), frozenset({"a.py"}), 2001),
                            Node("TASK-2", "coding", "agent", "Developer", (), frozenset({"a.py"}), 2002)], 3),
                 _work, threading.Event()).run()
check("same-file tasks are serialized", _ov == [])
FAIL = TestRun(False, 1, "FAILED tests/test_counter.py::t\n1 failed in 0.1s", 1, 1, 0, "pytest")
OK = TestRun(True, 0, "1 passed in 0.1s", 1, 0, 1, "pytest")
def seq(results):
    it, calls = iter(results), []
    return (lambda: calls.append(1) or next(it)), calls
ex, calls = seq([FAIL] * 20)
r3, f3 = factory_run(test_executor=ex)
res3 = r3.run()
check("debug loop stops at exactly 5 rounds (6 test runs)",
      res3.outcome == "debug_limit" and res3.summary["debug"]["rounds"] == 5 and len(calls) == 6
      and len([c for c in f3.created if c.role == "Debugger"]) == 5, f"{res3.outcome} {len(calls)}")
ex, calls = seq([FAIL, FAIL, OK])
r4, _ = factory_run(test_executor=ex)
res4 = r4.run()
check("debug loop stops early when tests pass", res4.outcome == "passed" and res4.summary["debug"]["rounds"] == 2, str(res4.summary["debug"]))
r5, _ = factory_run(auto_checkpoints=False)
h5 = r5.start()
for _ in range(1000):
    if r5.checkpoints.pending():
        break
    _time.sleep(0.01)
paused = bool(r5.checkpoints.pending()) and not h5.done
r5.checkpoints.resolve(r5.checkpoints.pending()[0].id, "approve")
for _ in range(1000):
    if r5.checkpoints.pending():
        break
    _time.sleep(0.01)
r5.checkpoints.resolve(r5.checkpoints.pending()[0].id, "approve")
check("checkpoints pause and resume the run", paused and h5.wait(60).outcome == "passed")
r6, f6 = factory_run({"roles": {"Developer": {"model": "dev-model"}, "Tester": {"model": "test-model"}}})
r6.run()
seen = {c.role: c.spec.model for c in f6.created}
check("per-role model resolution", seen.get("Developer") == "dev-model" and seen.get("Tester") == "test-model" and seen.get("Analyst") == "stub", str(seen))
r7, f7 = factory_run()
f7.overrides[("Developer", "TASK-2", 1)] = [Response(tool_calls=[tc(1, "write_file", path="tests/evil.py", content="x", reason="oops")]), Response(text="done")]
r7.run()
check("role path scope rejects out-of-scope write", not (r7.workspace.root / "tests/evil.py").exists()
      and any(e.type == "scope_violation" for e in r7.bus.since(0)))

# iterate: a change request on top of a finished build re-runs only the affected tasks
r8, _ = factory_run()
base8 = r8.run()
from agent.factory import iterate as _it
wsp8 = r8.workspace.root
base9 = config.load_settings(wsp8, {"model": "stub", "permissions": {"read": "allow", "write": "allow", "edit": "allow", "shell": "allow"}}).settings
f9 = StubProviderFactory(iterate_cr="CR-1")
r9 = FactoryRunner(r8.workspace, base9, FactorySettings(), f9, "", stub=True, auto_checkpoints=True,
                   iterate_of=r8.store.run_id, change_request=ss.ITERATE_CR_TEXT)
res9 = r9.run()
ran9 = [e.task_id for e in r9.bus.since(0) if e.type == "agent_started"]
check("iterate run passes and re-runs only the affected task", base8.outcome == "passed" and res9.outcome == "passed"
      and "TASK-3" in ran9 and "TASK-1" not in ran9 and "TASK-2" not in ran9, str(ran9))
check("iterate appends the changelog and applies the CR", (wsp8 / "CHANGELOG.md").read_text().index("## [0.2.0]") < (wsp8 / "CHANGELOG.md").read_text().index("## [0.1.0]")
      and _it.read_cr_status(wsp8, "CR-1") == "applied")

# msh presence: the three new subsystems import and expose their key APIs
import agent.mcp as _mcp  # noqa: E402
import agent.skills as _skills  # noqa: E402
import agent.hooks as _hooks  # noqa: E402
check("mcp package exposes client+registry",
      all(hasattr(_mcp, n) for n in ("MCPClient", "MCPRegistry", "MCPServerConfig", "MCPResult")),
      dir(_mcp))
check("skills package exposes registry+tool",
      all(hasattr(_skills, n) for n in ("SkillRegistry", "Skill", "use_skill_tool", "build_index")),
      dir(_skills))
check("hooks package exposes runner+events",
      all(hasattr(_hooks, n) for n in ("HookRunner", "HookConfig", "load_hooks", "HOOK_EVENTS",
                                       "build_payload")),
      dir(_hooks))
from agent import config as _cfg  # noqa: E402
_builtin_dir = ROOT / "agent" / "skills_builtin"
_skill_names = sorted(p.name for p in _builtin_dir.iterdir() if (p / "SKILL.md").is_file())
check("five builtin skills present", _skill_names == ["code-review", "debug-loop-discipline",
                                                      "docs-update", "git-commit-hygiene",
                                                      "write-tests"], str(_skill_names))
check("mcp category is a permission category", "mcp" in _cfg.CATEGORIES, str(_cfg.CATEGORIES))
bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} passed")
sys.exit(1 if bad else 0)
