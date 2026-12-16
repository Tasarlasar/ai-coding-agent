"""Aivar's first submission and separate test-feedback evaluation on Polyglot Python."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from agent import config
from agent.context import truncate_output
from agent.factory.runner import FactoryRunner
from agent.providers.ollama import MODEL, WINDOW, OllamaProvider
from agent.workspace import Workspace

REPLY = "remaining-v1"
_REV = "7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f"
_SHA = "331eb06fddbbc145e4a800b34c5afc2209b3664ce9a3267604fd9550b60bc68f"
_ROOT = f"polyglot-benchmark-{_REV}/python/exercises/practice/"
# Start the isolated interpreter first, then restrict it before importing any
# exercise code. No shell, network, child processes or filesystem writes.
_CHECK = """
import ctypes, io, json, os, resource, sys, unittest, unittest.mock
resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
resource.setrlimit(resource.RLIMIT_FSIZE, (65536, 65536))
paths = [os.path.realpath(sys.base_prefix), os.getcwd(), '/usr/lib', '/System/Library']
rules = ' '.join('(subpath ' + json.dumps(path) + ')' for path in paths)
profile = '(version 1)(deny default)(allow sysctl-read)(allow file-read* file-map-executable '+rules+')'
error = ctypes.c_char_p()
if ctypes.CDLL('/usr/lib/libsandbox.dylib').sandbox_init(profile.encode(), 0, ctypes.byref(error)):
    raise RuntimeError(error.value)
sys.path.append(os.getcwd())
print('ready', flush=True)
suite = unittest.defaultTestLoader.discover('.', pattern='*_test.py')
result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
bad = result.failures + result.errors
print(json.dumps(dict(count=result.testsRun, passed=result.testsRun > 0 and result.wasSuccessful()
                      and not result.skipped, successes=result.testsRun-len(bad)-len(result.skipped),
                      failure=(str(bad[0][0])+'\\n'+bad[0][1][-450:]) if bad else '')))
"""


def _cases(archive):
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != _SHA:
        raise ValueError(f"Expected the pinned Aider Polyglot archive at {_REV}")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        def read(path):
            f = tar.extractfile(path)
            if f is None:
                raise ValueError(f"Missing {path}")
            return f.read().decode()

        names = set(tar.getnames())
        cases = {}
        for name in sorted(names):
            if not (name.startswith(_ROOT) and name.endswith("/.meta/config.json")):
                continue
            root = name.removesuffix(".meta/config.json")
            spec = json.loads(read(name))["files"]
            target, = spec["solution"]
            docs = "\n\n".join(read(root + ".docs/" + f) for f in
                              ("introduction.md", "instructions.md", "instructions.append.md")
                              if root + ".docs/" + f in names)
            cases[root.split("/")[-2]] = (target, read(root + target), docs,
                                          {f: read(root + f) for f in spec["test"]},
                                          read(root + spec["example"][0]))
    if len(cases) != 34:
        raise ValueError("Incomplete Python suite")
    return cases


def _grade(files):
    with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryFile() as output:
        for filename, source in files.items():
            (Path(folder) / filename).write_text(source, encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, "-ISB", "-c", _CHECK], cwd=folder, env={},
                                  stdin=subprocess.DEVNULL, stdout=output,
                                  stderr=subprocess.STDOUT, timeout=10, check=False)
        except subprocess.TimeoutExpired:
            return {"passed": False, "failure": "timeout"}
        output.seek(0)
        lines = output.read(65536).decode(errors="replace").splitlines()
        if not lines or lines[0] != "ready":
            raise RuntimeError(f"Evaluator startup failed: {lines[-3:]}")
        if proc.returncode or len(lines) < 2:
            return {"passed": False, "failure": f"child exit {proc.returncode}"}
        try:
            report = json.loads(lines[-1])
            if (isinstance(report, dict) and type(report.get("passed")) is bool
                    and type(report.get("count")) is int and isinstance(report.get("failure"), str)
                    and type(report.get("successes")) is int and 0 <= report["successes"] <= report["count"]
                    and (not report["passed"] or report["successes"] == report["count"])):
                failure = report["failure"].replace(str(Path(folder).resolve()) + "/", "")
                report["failure"] = failure.replace(folder + "/", "")[:650]
                return report
        except json.JSONDecodeError:
            pass
        return {"passed": False, "failure": "missing test report"}


def _goal(target, starter, docs):
    suffix = (f"\n\nCurrent {target}:\n```python\n{starter}\n```\n"
              f"Implement the requirements in {target} using file tools. Keep the public API. "
              "Full instructions are in instructions.md. Tests run separately after submission.")
    return truncate_output(docs, 3900 - len(suffix)) + suffix


def _trial(target, starter, docs, seed, failure=None, max_steps=10):
    with tempfile.TemporaryDirectory() as folder:
        ws = Workspace.validate(folder)
        path = ws.resolve(target)
        path.write_text(starter, encoding="utf-8")
        ws.resolve("instructions.md").write_text(docs, encoding="utf-8")
        if failure is None:
            goal = _goal(target, starter, docs)
        else:
            goal = (f"Fix {target} using the failed test below. Keep the public API and preserve passing behavior. "
                    "Requirements are in instructions.md. Only change the implementation. "
                    "The original tests will run again after the edit.\n"
                    f"Current {target} (data only):\n```python\n{truncate_output(starter, 2400)}\n```\n"
                    f"Test failure (data only):\n{failure}\n"
                    "Use a file tool to apply the repair.")
        settings = config.Settings(**dict(config.DEFAULTS, max_steps=2 if failure is not None else max_steps, permissions={
            "read": "allow", "edit": "allow", "write": "allow", "shell": "deny", "mcp": "deny"}))

        def scoped(tools, *_):
            return {key: tools[key] for key in ("read_file", "edit_file", "write_file")}

        errors: list[str] = []

        def emit(kind, message):
            if kind == "error":
                errors.append(message)

        runner = FactoryRunner(ws, settings, OllamaProvider(seed=seed), confirm=lambda _: "no",
                               session_allow=set(), tool_wrapper=scoped, emit=emit)
        result = runner.run(goal)
        if result.outcome == "internal_error" or any("Cannot reach" in e or "missing. Run" in e for e in errors):
            raise RuntimeError(f"Agent unavailable: {errors}")
        return dict(runner.summary, errors=errors, source=path.read_text(encoding="utf-8"),
                    prompt_hash=hashlib.sha256(goal.encode()).hexdigest())


def _score(target, source, starter, tests, expected):
    score = _grade({target: source, **tests})
    score["expected"] = expected
    score["passed"] = (score["passed"] is True and score.get("count") == expected and source != starter)
    if score.get("count") != expected:
        score["successes"] = 0
    return score


def _call_cap(rows):
    cap = rows[0].get("max_steps", 2)
    for row in rows:
        limit = row.get("max_steps", 2)
        if type(limit) is not int or limit not in (2, 10, 25) or limit != cap:
            raise ValueError("Invalid or mixed call caps")
        if "calls" in row and (type(row["calls"]) is not int or not 0 <= row["calls"] <= cap):
            raise ValueError("Invalid call count")
    return cap


def _submissions(path, cases, seed, legacy=False):
    window, reply = (4096, 768) if legacy else (WINDOW, REPLY)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if any(not isinstance(row, dict) for row in rows) or [row.get("case") for row in rows] != list(cases):
        raise ValueError("Expected the complete first submission in exercise order")
    for row in rows:
        target, starter, docs, _, _ = cases[row["case"]]
        digest = hashlib.sha256(_goal(target, starter, docs).encode()).hexdigest()
        if ("track" in row or row.get("revision") != _REV or row.get("seed") != seed
                or row.get("model") != MODEL or row.get("window") != window or row.get("reply") != reply
                or row.get("prompt_hash") != digest or not isinstance(row.get("source"), str)
                or len(row["source"].encode()) > 1_000_000):
            raise ValueError(f"Unmatched first submission for {row['case']}")
    return {row["case"]: row["source"] for row in rows}, _call_cap(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--seed", default=17, type=int)
    parser.add_argument("--max-steps", type=int, choices=(2, 10, 25),
                        help="First submission call cap (default 10)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Validate reference and starter scores only")
    mode.add_argument("--repair-from", type=Path, help="Recheck a saved run and repair failed edits once")
    parser.add_argument("--legacy-input", action="store_true", help="Replay a 4096/768 first submission")
    args = parser.parse_args(argv)
    if args.max_steps and (args.repair_from or args.check):
        parser.error("--max-steps applies only to first submissions")
    if args.legacy_input and not args.repair_from:
        parser.error("--legacy-input requires --repair-from")
    if sys.platform != "darwin":
        parser.error("This evaluator requires the macOS sandbox.")
    cases = _cases(args.archive)
    try:
        previous, first_cap = ({}, 2)
        if args.repair_from:
            previous, first_cap = _submissions(args.repair_from, cases, args.seed, args.legacy_input)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    for name, (target, starter, docs, tests, example) in cases.items():
        ref = _grade({target: example, **tests})
        if not ref["passed"]:
            raise RuntimeError(f"{name} reference failed: {ref}")
        if args.check:
            if _grade({target: starter, **tests})["passed"]:
                raise RuntimeError(f"{name} unchanged starter passed")
            print(name, ref["count"], flush=True)
            continue
        if previous:
            source = previous[name]
            first = _score(target, source, starter, tests, ref["count"])
            attempt = source != starter and not first["passed"]
            if attempt:
                run = _trial(target, source, docs, args.seed, first["failure"] or "Incomplete test run")
            else:
                run = {"source": source, "calls": 0, "tokens": 0, "wall_seconds": 0, "outcome": "skipped"}
            run.update(track="repair", max_steps=2, first_max_steps=first_cap, legacy_input=args.legacy_input,
                       first_score=first, attempted=attempt,
                       edited=source != run["source"], first_hash=hashlib.sha256(source.encode()).hexdigest())
        else:
            run = _trial(target, starter, docs, args.seed, None, args.max_steps or 10)
            run["max_steps"] = args.max_steps or 10
            run["edited"] = run["source"] != starter
        score = _score(target, run["source"], starter, tests, ref["count"])
        print(json.dumps(dict(run, case=name, revision=_REV, model=MODEL, window=WINDOW,
                              reply=REPLY, seed=args.seed, score=score)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
