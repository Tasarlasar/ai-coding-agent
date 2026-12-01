# Testing

All numbers below were measured by running the suites on 2026-11-30 (macOS, Python 3.14.8 in `.venv`, Node 26.0.0, headless Chromium through Playwright). Timings are wall clock on one laptop.

## Summary
| Suite | Command | Result | Time | Needs |
|---|---|---|---|---|
| pytest | `.venv/bin/python -m pytest -q` | 841 passed, 1 skipped (842 collected) | 145 to 155 s | dev install |
| end-to-end script | `.venv/bin/python scripts/e2e_check.py` | 43 of 43 | 24 s | none |
| msh end-to-end script | `.venv/bin/python scripts/e2e_msh_check.py` | 19 of 19 | 5 s | none |
| node tests | `IDE_JS=agent/ide/static/js node --test tests/js/*.test.mjs` | 74 passed, 0 failed | 0.3 s | Node 18+ |
| black-box factory | `.venv/bin/python scripts/blackbox_factory.py` | 132 of 132 (124 for the 4 stacks + 8 msh) | 24 s | Node for the two node stacks |
| browser check | `.venv/bin/python scripts/ui_check.py` | 180 PASS, 0 FAIL | 70 s | Playwright and Chromium under `/tmp/ui-venv` |

None of these needs an API key or network access, except that `ui_check.py` installs Playwright into `/tmp/ui-venv` the first time. `ui_check.py` rewrites the PNGs in `docs/images/`, so check `git status` afterwards. The one skipped pytest test (`tests/test_ide_security.py`) needs a non-loopback network address and skips on a host without one. The node tests are also run once inside pytest (`tests/test_js_unit.py`), and pytest includes the black-box run for each stack (`tests/test_blackbox_factory.py`, 4 tests).

## What is tested and how
### pytest (842 tests)
| Area | Files | Tests | Method |
|---|---|---|---|
| Core agent (loop, tools, permissions, config, context, change log, secrets, workspace, provider) | `test_loop`, `test_tools`, `test_permissions`, `test_config`, `test_context`, `test_changelog`, `test_secrets`, `test_workspace`, `test_provider`, `test_cli`, `test_boundaries`, `test_flow`, `test_hooks_default` | 166 | the scripted `FakeProvider`, temp directories, symlink and traversal cases |
| MCP (config, schema, security, test server, client, registry, permissions, http, integration) | `test_mcp_*` (9 files) | 100 | a real in-repo MCP test server (stdio and loopback streamable-HTTP): supervisor bridge, total teardown (no zombie subprocess, one loop thread), drop-and-reconnect, secret-free child env, received Authorization header, namespacing, allow/deny spellings, rate limits, caps, a fake model calling `mcp_test_add` through the loop |
| Skills (loader, index, validator, packaging, activation) | `test_skills_*` (5 files) | 62 | three-source precedence, fail-safe denylist, 200-token index, `use_skill` through a real loop, wheel content and a throwaway-venv import |
| Hooks (config, runner, loop, ide) | `test_hooks_*`, `test_ide_hooks` (4 files) | 59 | exit 0/1/2/timeout semantics with killpg, `{"decision": "ask"}` force-ask, snippet injection after results, `on_permission_decision` payloads, 15 s budget, reentrancy, secret-stripped env, `/api/hooks`, `hook_invoked` events |
| msh factory/IDE integration | `test_factory_mcp`, `test_factory_skills`, `test_factory_stage_hooks`, `test_ide_mcp`, `test_ide_skills` | 25 | role tool grants, role-agent MCP calls through the gate, `blocked_by_hook` reporting, IDE mcp/skills routes |
| Factory | `test_factory_*` (29 files) and `test_blackbox_factory` | 318 | scripted role agents with barriers (overlap and the concurrency cap without sleeping), a fake clock for backoff, validator cases for bad IDs, cycles and lost requirements, the 5-round debug cap, checkpoints, resume, role scopes, stacks, delivery checks, iterate, error mapping |
| IDE server | `test_ide_*` (13 files) and `test_js_unit` | 126 | a real aiohttp server on a random port with HTTP and WebSocket clients: token and cookie auth, Host and Origin, throttling with a fake clock, file and git operations, hunks, review modes, settings masking, terminal, static asset checks |

### End-to-end scripts (`scripts/e2e_check.py`, 43 checks; `scripts/e2e_msh_check.py`, 19 checks)
Run the CLI and the stub factory as a user would, in temp workspaces, including an iterate run. `e2e_msh_check` drives a real AgentLoop against the in-repo MCP test server with a workspace skill and one blocking plus one prompt hook: the gate prompt, scrubbed output, snippet injection and the permission-decision record.

### Node tests (`tests/js/`, 74 tests)
Pure frontend modules without a DOM: tabs and editor groups, fuzzy matching, key parsing, settings model, chat logic, review logic, explorer logic, graph layout, quick input, shell state. The helper needs `IDE_JS` pointing at `agent/ide/static/js`.

### Black-box factory (`scripts/blackbox_factory.py`, 132 checks: 124 for the stacks + 8 for the msh subsystems)
For each of `python-cli`, `python-api`, `static-web` and `node` it runs the stub factory in a temp directory and then checks the generated project from the outside: its own tests pass (count above zero), lint, `scripts/run.sh` serving a real HTTP request where the stack has a server, the delivery artifacts, the trace matrix, parallel overlap from timestamps, an out-of-scope write being refused, an iterate run that re-runs only the affected task and bumps `0.1.0` to `0.2.0`, and a run that cannot be fixed stopping after exactly 5 debug rounds with 6 test runs. The `run_msh` pass covers the msh subsystems: hooks firing during a real passing run, a blocking `pre_factory_stage` hook failing closed and reported as `blocked_by_hook`, and the skills wiring. Use `--stack NAME` to run one stack. Node stacks are skipped with a note if Node is missing.

### Browser check (`scripts/ui_check.py`, 180 checks)
Starts the IDE with scripted agents on a random port and drives it in headless Chromium: editor tokens, tabs and groups, explorer create, rename, move and delete, quick open and palette, search, SCM, Problems, themes, terminal output, chat with a permission card, hunk accept and reject, factory run with checkpoints and the graph, Settings including clearing a per-role field, activity, no CSP violations or page errors, and only 127.0.0.1 requests. It saves the screenshots used in `docs/USER_GUIDE.md`, and each one was inspected by eye (notes were kept during the finish work).

## Live run
One run against a real model was done. Gateway: an OpenAI-compatible endpoint on localhost, model `openai/claude-sonnet-4.5`, stack `python-cli`, concurrency 2, 14 steps per agent, checkpoints auto-approved. Idea: a small Python todo CLI (add, list, done, remove, JSON storage, unit tests).
| | Run 1 | Run 2 |
|---|---|---|
| Outcome | failed at design gate | passed |
| Wall time | 226 s | 1,177 s (19.6 min) |
| Model calls | 17 | 145 |
| Tokens | 158,773 | 1,476,058 |
| Debug rounds | not reached | 1 of 5 |
| Generated tests | not reached | 37 passed (`pytest -q` re-run by hand) |
Run 1 failed because the Architect planned test-writing tasks that own `tests/`, which the validator rejects, and two corrections did not remove them. The Architect prompt and the validator message were changed (a regression test was added), and run 2 passed all ten stages and produced the release files and `DELIVERY_REPORT.md`. In run 2 the Reviewer used 66 of 145 calls and about 42 percent of tokens, and two Developer tasks needed three attempts each. Screenshots of the live run were not taken. The images in `docs/images/` come from the scripted agents.

## Python versions
| Python | Fresh venv install | pytest | e2e_check |
|---|---|---|---|
| 3.14.8 | ok | 609 passed, 1 skipped | 38 of 38 |
| 3.12 | ok | 609 passed, 1 skipped | 38 of 38 |
| 3.10, 3.11, 3.13 | not run | not run | not run |
The declared minimum is 3.10. Only a syntax check was done for it: every `.py` file under `agent/`, `scripts/` and `tests/` parses with `ast.parse(feature_version=(3, 10))`. The system Python 3.9 is below the minimum. A first 3.12 run timed out in `test_ide_terminal` while the 3.14 suite was running at the same time, and passed when rerun alone, so that test is sensitive to machine load.

CI (`.github/workflows/ci.yml`) runs pytest, `e2e_check.py` and the node tests on 3.12 and 3.14. A separate job runs `ui_check.py` and starts only by manual dispatch with the `browser` input. The workflow file was parsed but has not been seen running on GitHub from this work.

## Not verified
- Browsers other than Chromium (Firefox, Safari) and operating systems other than macOS (Windows, Linux). The IDE terminal cannot work on Windows (no PTY).
- Python 3.10, 3.11 and 3.13 at run time.
- Models other than `openai/claude-sonnet-4.5`, and the other three stacks, iterate mode and checkpoints with a person in the loop, against a live model.
- The IDE chat and factory view driven by a live model (the live run used the CLI).
- The quality of generated software beyond its own tests: the security scan is a regex heuristic, `ruff` and `mypy` were not installed here so lint steps that need them were skipped.
- Long runs, large workspaces and many parallel runs. Only one run or chat task runs at a time in the IDE.

## Running everything
```
.venv/bin/python -m pytest -q
.venv/bin/python scripts/e2e_check.py
IDE_JS=agent/ide/static/js node --test tests/js/*.test.mjs
.venv/bin/python scripts/blackbox_factory.py
.venv/bin/python scripts/ui_check.py
```
Do not run the suites at the same time on a slow machine. The pytest run and `ui_check.py` both start servers, and the terminal test is timing sensitive.
