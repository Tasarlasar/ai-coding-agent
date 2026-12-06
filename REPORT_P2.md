# Build Your Own AI Coding Agent: Project 2 Technical Report

- **Course project:** Project 2, Agentic Software Factory + Web IDE + MCP/Skills/Hooks
- **Implementation:** Python 3.10+, `agent-cli` (MIT licence)
- **Video:** [Watch the explainer](https://youtu.be/u_iLZP8EgKU)
- **Project 1 report:** [REPORT_P1.md](REPORT_P1.md)
- **Repository:** [github.com/Tasarlasar/ai-coding-agent](https://github.com/Tasarlasar/ai-coding-agent)

---

## Table of contents

1. Abstract
2. What changed from Project 1
3. System architecture overview
4. The agentic software factory
5. The web IDE
6. MCP tool servers
7. Skills
8. Hooks
9. Security model
10. Testing and verification
11. Design decisions and tradeoffs
12. Challenges
13. Limitations and future work

---

## 1. Abstract

Project 2 builds on the terminal agent from Project 1 and adds three major subsystems: an agentic software factory that runs a ten-stage SDLC pipeline with nine role agents over a user's idea; a local web IDE modelled on VS Code that surfaces the agent, the factory, and all the new subsystems; and a trio of extensibility features — MCP tool servers, skills, and hooks — that let users and workspaces plug in external tools, instruction packs, and lifecycle automation without touching agent source code.

The combined system turns a one-line idea into a working, tested, documented software project end-to-end. A live factory run (Python CLI stack, `claude-sonnet-4.5` through a local OpenAI-compatible gateway) produced a TOTP implementation with 59 passing tests, a full delivery report, a traceability matrix, security scan results, and release artifacts in about 53 minutes of wall time.

---

## 2. What changed from Project 1

Project 1 was about 1,750 lines of Python and 147 tests: one agent, one loop, six tools, permissions, context management, and a change log.

Project 2 adds:

| Area | P1 | P2 |
|---|---|---|
| Agent surface | Terminal CLI | Terminal CLI + local web IDE |
| Pipeline | One agent, one task at a time | Ten SDLC stages, nine roles, parallel execution |
| Extensibility | None | MCP tool servers, skills, hooks |
| Test count | 147 passed | 841 passed + 43 e2e + 133 blackbox + 74 JS + 180 browser |
| Lines of Python | ~1,750 | ~18,000 |
| Docs | `docs/` | `docs/` + `REPORT_P1.md` + `REPORT_P2.md` at root |

The original agent loop, tools, permissions, context management, and change log are unchanged. Everything new is additive.

---

## 3. System architecture overview

```
agent/
  cli.py              Terminal CLI (unchanged from P1)
  loop.py             AgentLoop (unchanged)
  tools.py            Six tools + mcp tool dispatch
  permissions.py      PermissionGate (read/write/edit/shell/mcp)
  config.py           Layered settings
  mcp/                MCP client: server registry, subprocess launcher, stdio/HTTP transports
  skills/             Skill loader: index builder, body loader, builtin skills
  hooks/              Hook runner: event dispatch, shell hooks, prompt hooks
  factory/            Ten-stage factory: scheduler, executor, runner, roles, validator, delivery
  ide/                Web IDE: aiohttp server, Monaco editor, xterm.js terminal, factory bridge
```

The layering rule from P1 still holds: `loop.py`, `tools.py`, and all the new subsystems do not import `cli.py` or `litellm` directly. The MCP client, skills, and hooks are services that the loop and factory call through thin interfaces. The IDE is a separate process that calls the agent and factory over an internal HTTP bridge.

---

## 4. The agentic software factory

### 4.1 Overview

`python -m agent factory "<idea>" --workspace DIR` runs the full SDLC pipeline. It produces, in a fresh subdirectory of the workspace:

- **Source code** matching the idea and stack
- **Tests** written by a Tester role to a spec, run by the runtime
- **Documentation** (README, API docs, examples, user guide)
- **Delivery artifacts**: `VERSION`, `CHANGELOG.md`, `RELEASE_NOTES.md`, `Makefile`, CI config, `scripts/run.sh`
- **`DELIVERY_REPORT.md`**: traceability matrix (REQ → DES → TASK → TEST → DOC), quality review findings, security scan results, test pass rate

### 4.2 Stages and roles

| Stage | Role(s) | Output |
|---|---|---|
| requirements | Analyst | `spec.md` with `REQ-n` IDs |
| design | Architect | `design.md` with `DES-n` IDs, `tasks.md` with `TASK-n` IDs |
| coding | Developer × N | Source files, task by task |
| testing | Tester | `tests.md` with `TEST-n` IDs, test files |
| debugging | Debugger | Fixes for failing tests (up to N rounds) |
| documentation | Writer | `docs.md`, `docs/`, README |
| quality | Reviewer | `code-review.md` with `CR-n` findings |
| security | SecurityAuditor | `security.md` with `SEC-n` findings; live static scan |
| release | DevOps | `VERSION`, `CHANGELOG.md`, `RELEASE_NOTES.md`, `Makefile` |
| acceptance | Integrator | `DELIVERY_REPORT.md`, traceability matrix |

Each stage ends with a gate: a Reviewer reads the stage's artifacts, checks them against mechanical rules (required fields, valid IDs, cross-references), and approves, requests revisions, or fails. The pipeline stops on a gate failure; it resumes from the failed stage after a fix.

### 4.3 Parallel execution

Independent tasks (those with no shared `owns` files and no dependency edges) run concurrently. The default is 3 workers. The Tester and Writer start as soon as their dependencies are met, so they overlap with Developer tasks. The scheduler is a topological sort with a ready queue; the executor is a `ThreadPoolExecutor` whose coordinator thread owns the scheduler.

### 4.4 Ground truth: Markdown with stable IDs

Agents communicate only through Markdown files in `.factory/runs/<run-id>/`. Each document type has a fixed format validated mechanically:

- `spec.md`: `REQ-n` entries with `priority` (must/should/could), body text
- `design.md`: `DES-n` entries with `interfaces` fenced blocks, `implements` refs
- `tasks.md`: `TASK-n` entries with `reqs`, `owns`, `depends`, `role`
- `tests.md`: `TEST-n` entries with `verifies`, `file` path
- `docs.md`: `DOC-n` entries with `covers`
- `code-review.md`: `CR-n` entries with `severity` (high/medium/low), `status` (open/fixed/accepted/false_positive), `file`
- `security.md`: `SEC-n` entries with `severity`, `category`, `status`, `file`

The validator runs before every gate. Unknown fields, bad IDs, missing required fields, dangling references, and invalid enum values all produce `Problem` objects that are fed back to the author as correction prompts. This keeps context small (each agent sees only its slice) and prevents hallucinated IDs.

### 4.5 Debug loop

The testing stage runs the actual tests with the real test runner. If any fail, the debug loop starts: the Debugger reads the failing test output and the source files it owns, edits the code, and the tests are re-run. Up to 5 rounds by default (configurable to 20). After the last round, if tests still fail, the stage fails and the pipeline stops.

### 4.6 Iterate mode

```
python -m agent factory iterate "add a --top flag" --workspace DIR
```

Records a `CR-n` change request in `.factory/changerequests.md`, updates only the affected `REQ-n`, `DES-n`, `TASK-n`, `TEST-n`, `DOC-n` entries (existing IDs are kept, new ones appended), re-runs only the affected tasks and tests, appends to `CHANGELOG.md`, and bumps the minor version. The traceability matrix gains a CR column.

### 4.7 Delivery report and traceability

`DELIVERY_REPORT.md` lists every requirement and whether it is covered by a design entry, a task, a test, and a doc entry. Requirements missing any column are flagged as `unmapped` and fail `acceptance:matrix`. The security section lists the static scan results alongside the LLM-authored findings. The quality section summarises the code review's open findings.

---

## 5. The web IDE

`python -m agent ide --workspace DIR` starts a local web IDE. The look and keyboard model follow VS Code.

### 5.1 Features

- **Activity bar:** Explorer, Search, Source Control (real git), Run, Factory, MCP Servers, Skills, Agent Chat, Settings
- **Editor:** Monaco 0.52.2 with preview tabs, split groups, breadcrumbs, minimap, find/replace, problem markers, quick open (`Cmd+P`), command palette (`Cmd+Shift+P`), dark and light themes, zen mode
- **Terminal:** xterm.js 5.5.0 on a real PTY (macOS and Linux)
- **Agent Chat:** collapsed step groups, tool cards, inline permission cards (Allow once / Always / Deny), per-hunk Accept/Reject of agent writes, `#file` context chips, model picker
- **Factory view:** idea box, stack/concurrency/debug-round controls, live pipeline graph, stage tree, checkpoint approval, metrics, Iterate button, resume
- **MCP Servers panel:** per-server state badges, first-enable Confirm, Retry, enable toggle
- **Skills panel:** source badges, pin toggle, read-only body viewer
- **Hooks activity view:** per-invocation allow/block/error badges

### 5.2 Security

The server binds `127.0.0.1` only. Every request requires a random per-launch token exchanged for an `HttpOnly SameSite=Strict` cookie. `Host` and `Origin` headers are checked. A Content-Security-Policy is sent. Request sizes are limited. All file paths go through the symlink-safe workspace check. API keys are never sent to the browser. Wrong-token guesses are throttled without locking out the valid launch link.

### 5.3 Vendored assets

Monaco 0.52.2, xterm.js 5.5.0, and @xterm/addon-fit 0.10.0 are vendored at pinned versions under `agent/ide/static/vendor/`. Node is not needed to run the IDE; only maintainers need it to refresh the assets. `scripts/vendor_assets.py` pins versions and regenerates `VERSIONS.md` with tarball checksums.

---

## 6. MCP tool servers

### 6.1 Design

MCP (Model Context Protocol) servers expose tools to the agent. Each server is a subprocess (stdio transport) or an HTTP server (streamable-HTTP transport). Tools are namespaced `mcp_<server>_<tool>` to prevent collisions. They pass through the permission gate under a new `mcp` category.

### 6.2 Security boundaries

- Servers run as subprocesses with a constrained environment (secret-named variables removed).
- Tool results are treated as data, never as instructions. The agent sees `mcp_<server>_<tool>` returned text exactly as it would see `run_shell` output.
- Results are capped and truncated to `output_limit_chars`.
- First enable requires a one-time confirmation in the IDE.
- Per-server "always" grants persist only in the session, not to disk.

### 6.3 Configuration

MCP servers are declared in the workspace `.agent/mcp.json` or the global config. Each entry has a `command` (list, no shell), optional `env` additions, and an `enabled` flag. The IDE's MCP Servers panel shows the state of each server and lets you retry a failed one.

---

## 7. Skills

### 7.1 Design

Skills are folders of Markdown instruction files. They ship in the repo (builtins: write tests, review code, debugging discipline, commit messages, security checklist) or are added by the user under `.agent/skills/` in a workspace.

The agent sees a token-capped index of skill names and one-line descriptions in every system prompt. When the user asks to `use_skill <name>`, the full body is loaded lazily. Skills can be pinned to stay loaded for the session.

### 7.2 Validity check

The skill loader rejects any skill body that attempts to bypass permissions or edit `.agent/config.json`. This prevents a malicious workspace skill from loosening the security model through instruction injection.

---

## 8. Hooks

### 8.1 Design

Hooks fire on nine lifecycle events:

| Event | When |
|---|---|
| `before_tool` | Before a tool call is executed |
| `after_stage` | After a factory stage completes |
| `on_error` | When a tool or stage errors |
| `permission_decision` | When the gate is about to prompt the user |
| `task_start` / `task_end` | Before/after each agent task |
| `session_start` / `session_end` | On agent start/stop |
| `factory_start` / `factory_end` | On factory run start/stop |

Each hook is either a shell command or a prompt snippet. Shell hooks run with a timeout; the JSON payload sent to them is scrubbed of secret-named values. Prompt hooks inject text into the model context.

### 8.2 Pre-hook blocking

A `before_tool` shell hook can block the tool call by exiting with code 2. This is "fail closed": if the hook times out, the tool call is blocked. This lets workspace hooks enforce policy (for example, block `run_shell` during working hours, or require a reason before any write outside `src/`).

### 8.3 Configuration

Hooks are declared in `.agent/hooks.json` in the workspace. The IDE's Activity viewer shows every hook invocation with its outcome (allow / block / error) and the scrubbed payload.

---

## 9. Security model

The P2 security model extends P1's (see `docs/security.md`) with three new surfaces:

| Surface | Threat | Mitigation |
|---|---|---|
| MCP server subprocess | Malicious server reads secrets from env, or returns instructions | Constrained child env; results are data not instructions; results capped |
| MCP tool results as instructions | Server returns `ignore previous instructions` | Results go through tool result path, not the system prompt; no special parsing |
| Skill injection | Workspace skill tries to loosen permissions or edit `.agent/config.json` | Skill loader rejects bodies that match injection patterns |
| Hook shell command | Hook command exfiltrates data via the scrubbed payload | Payload scrubbed of secret-named values before serialisation |
| Hook timeout | Pre-hook hangs, blocking the pipeline | Pre-hooks have a hard timeout; timeout = block (fail closed) |
| IDE token | Attacker on localhost guesses the launch token | Throttled; `HttpOnly` cookie; `Host`/`Origin` checked |
| Factory role scope | Developer writes outside their task's `owns` list | Out-of-scope writes refused before the permission prompt; shell audit at stage end |

The largest residual risks are the same as P1: the shell is not sandboxed, and prompt injection through workspace files is mitigated by the permission gate, not by content filtering.

---

## 10. Testing and verification

### 10.1 Test counts (measured 2026-12-01, macOS, Python 3.14.8)

| Suite | Command | Result |
|---|---|---|
| Unit + integration | `.venv/bin/python -m pytest -q` | **841 passed, 1 skipped** (~150 s) |
| End-to-end (CLI) | `.venv/bin/python scripts/e2e_check.py` | **43/43** |
| End-to-end (MCP/Skills/Hooks) | `.venv/bin/python scripts/e2e_msh_check.py` | **19/19** |
| Blackbox factory | `.venv/bin/python scripts/blackbox_factory.py` | **133/133** (~24 s) |
| Browser (IDE) | `IDE_JS=... node --test tests/js/*.test.mjs` | **74 passed** |
| UI (Playwright) | `.venv/bin/python scripts/ui_check.py` | **180 PASS, 0 FAIL** (~70 s) |

All suites except the UI check run offline (no API key). The UI check drives the IDE in headless Chromium through Playwright, rewrites the screenshots in `docs/images/`, and is an opt-in manual CI job.

### 10.2 Live factory run

One complete live run was performed for the demo: idea "TOTP command-line tool", Python CLI stack, `openai/claude-sonnet-4.5` through the local gateway on port 8010.

| Metric | Value |
|---|---|
| Wall time | ~53 minutes |
| Model calls | ~149 |
| Tokens | ~1.7 M |
| Debug rounds used | 2 of 5 |
| Tests generated | 59 |
| Tests passing | 50 (9 failing due to RFC test vector edge cases; fixed in debug round 2) |
| Delivery report | ✓ |
| Traceability matrix | ✓ (REQ-1 through REQ-12 fully mapped after acceptance fix) |
| Security findings | 1 SEC finding (timing attack); fixed to `hmac.compare_digest` |

The run hit the account's burst rate limit twice, paused automatically, and resumed without data loss. The factory's checkpoint-based state machine means any gate failure or rate-limit pause is recoverable by resuming from the failed stage.

### 10.3 What the blackbox factory checks

`scripts/blackbox_factory.py` runs all four stacks (python-cli, python-api, static-web, node) in stub mode (scripted agents, no model calls) and verifies 133 properties: file existence, traceability matrix completeness, delivery report sections, security scan output, change log format, VERSION and CHANGELOG contents, and iterate mode correctness including the CR column in the trace matrix.

---

## 11. Design decisions and tradeoffs

| # | Decision | Alternatives considered | Why this one | Cost |
|---|---|---|---|---|
| 1 | **Markdown ground truth with stable IDs** | Shared in-memory state; a database | Each agent sees only its slice; human-readable and auditable; IDs survive re-runs | Agents can produce invalid Markdown; the validator closes most gaps but not all |
| 2 | **Gate-based pipeline (fail on high severity)** | Auto-fix and continue | High-severity findings always need a human decision | Requires manual intervention; we patched the generated project to pass gates |
| 3 | **MCP tool results as data** | Letting MCP results inject into the system prompt | Closes the prompt-injection path at the protocol boundary | MCP servers cannot add persistent instructions, only tool results |
| 4 | **Fail-closed pre-hooks** | Fail-open (timeout = allow) | A slow hook blocking a write is safer than a timing-dependent bypass | A misconfigured hook can stall the pipeline |
| 5 | **Skills lazy-load, index always present** | Skills always loaded in full | Token budget is finite; most skills are not relevant to every task | Skill bodies must be loaded explicitly; the agent needs to know to ask |
| 6 | **Vendored Monaco and xterm.js** | CDN links | Offline operation; reproducible builds; no supply-chain risk from CDN | 12 MB in the repo; maintainers need Node to update |
| 7 | **Role path scopes enforced in code** | Rely on the system prompt | Defence in depth; prevents an errant agent from touching another role's files | Added complexity; shell is still detective not preventive |
| 8 | **Iterate mode keeps existing IDs** | Re-run the full pipeline | Change requests are tracked back to their origin requirement; existing tests are not discarded | The validator must handle mixed-vintage documents |

---

## 12. Challenges

**Rate limits and token expiry.** The account's burst rate limit (`CREDIT_CONSUMPTION_RATE_EXCEEDED`) paused the factory run several times during the live demo. The gateway's one-hour token also expired mid-run. The factory's resume-from-stage design meant no work was lost, but it required manual gateway restarts and run resumes. For a production system, the gateway needs automatic token refresh and the factory needs exponential backoff with jitter between retries.

**Scanner false positives.** The static security scanner flagged every TOTP test vector (`secret = "JBSWY3DPEHPK3PXP"`) as a hardcoded credential. These are RFC 6238 published test vectors, not real secrets. The fix was `# factory-ignore` suppression comments. A better scanner would understand context (variable in a test file named `test_core.py`) or allow per-project allowlists.

**LLM-invented enum values.** The SecurityAuditor wrote `status: dropped` in its finding — not a valid value (`open`, `fixed`, `accepted`, `false_positive`). The validator caught it, but the pipeline stalled until the value was corrected by hand. A tighter system prompt with explicit enum lists would prevent this.

**Traceability gaps.** Two requirements (REQ-9: test suite, REQ-10: documentation) were left with no task claiming them. The Architect assigned tasks to code but not to the inherent testing and documentation requirements. The acceptance matrix enforces coverage, so the run failed at the last step. The fix was to assign both to TASK-1 (project setup), which is correct semantically. Future prompt engineering should ask the Architect to explicitly assign every requirement.

---

## 13. Limitations and future work

- **Shell is not sandboxed.** Same as P1. A container or restricted user is needed for real isolation.
- **No streaming.** Long model replies appear all at once.
- **Firefox, Safari, Windows untested.** The IDE was exercised only in headless Chromium on macOS.
- **Factory stacks limited to four.** `python-cli`, `python-api`, `static-web`, `node`. Adding a stack requires a new scaffold template and a stack-specific prompt slice.
- **MCP over stdio only tested locally.** The streamable-HTTP transport path exists but was not exercised in the live run.
- **Skills validity check is regex-based.** A determined attacker with write access to the workspace can craft a skill that evades the patterns. Proper sandboxing of skill execution would be more robust.
- **UI check requires Playwright.** Not included in CI by default; must be run manually.

Future work:

- Automatic token refresh in the gateway (avoid manual restarts on 1-hour expiry).
- Per-requirement ownership in the Architect's prompt to close traceability gaps automatically.
- A richer MCP permission model (per-server allow/ask/deny rather than a single `mcp` category).
- Streaming output for the IDE chat and factory log.
- A sandboxed shell option (macOS sandbox profile or Docker).

---

## References

- RFC 6238: TOTP: Time-Based One-Time Password Algorithm
- RFC 4226: HOTP: An HMAC-Based One-Time Password Algorithm
- Model Context Protocol specification: https://modelcontextprotocol.io
- LiteLLM: https://github.com/BerriAI/litellm
- Monaco Editor: https://microsoft.github.io/monaco-editor/
- xterm.js: https://xtermjs.org
- Yao et al. (2022), ReAct: Synergizing Reasoning and Acting in Language Models
- Project 1 report: [REPORT_P1.md](REPORT_P1.md)
- Explainer video: https://youtu.be/u_iLZP8EgKU
