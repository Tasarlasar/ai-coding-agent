# Design Decisions and Tradeoffs

Each section lists the choice made, the alternatives, and why.

## 1. Language: Python

| | Python | TypeScript |
|---|---|---|
| SDKs | Official SDKs from every major provider, most examples | Official, fewer tutorials |
| Setup | `python -m agent` | Node, `tsconfig`, build or `tsx` step |
| Types | Optional hints | Strong, helpful for tool schemas |
| Terminal UI | `rich`, `prompt_toolkit` | `ink` |

**Choice: Python.** The learning goal is the agent loop, so the language should add little friction. TypeScript would fit better if matching Claude Code's stack or building an editor extension.

## 2. Model access: bring your own key, any model

Alternatives: lock to one provider, use a unified library (LiteLLM), or write one adapter per provider.

| | Single provider | LiteLLM (unified) | Own adapters |
|---|---|---|---|
| Code size | Smallest | Small | Largest |
| Model coverage | One | 100+ models, local too | Only what you write |
| Tool-call normalization | None needed | Done for you | You maintain it |
| Dependency risk | Low | Medium (large dependency) | Low |

**Choice: our own thin `Provider` interface (`complete(messages, tools) -> response`) with LiteLLM as the first backend.** Any model works from day one, and the interface keeps the agent core independent of LiteLLM, so it can be replaced. The cost is one extra layer of abstraction. Keys come from environment variables or a local config file with restricted permissions, never from the repository.

## 3. Interface: CLI

| | CLI | Web UI | Editor extension |
|---|---|---|---|
| Effort | Lowest | High (frontend work) | Highest |
| Filesystem and shell access | Native | Needs a backend | Via the editor API |

**Choice: CLI.** It matches Claude Code and Kiro's agent flow. The core stays separate from the interface so a UI can be added later. The CLI uses plain `input()` prompts; no `rich` or `prompt_toolkit` dependency was added.

## 4. Agent loop: hand-written, native tool calling

- **Hand-written vs framework (LangChain etc.):** the loop is small, and frameworks hide what this project is meant to teach and add churn. Cost: some plumbing is ours.
- **Native tool calling vs text parsing:** structured calls validated against JSON schemas are reliable. Text parsing is brittle and only helps models without tool support.

**Choice: hand-written loop with native tool calling.** Models without tool support are out of scope initially.

## 5. Tools: small, general set

Read, write, edit, list directory, grep/search, run shell command. More tools make selection harder and cost prompt tokens.

**Edit method: exact search-and-replace over whole-file rewrite.** Rewrites waste tokens and can silently drop code. Cost: the edit fails if the match is not unique, so the tool returns a clear error the model can recover from.

## 6. Mandatory workspace directory

The user must select a directory before the agent runs. All file tools resolve paths against it and reject anything that escapes it (including through symlinks).

- Pro: clear environment, bounded blast radius, per-directory config and logs.
- Con: one extra step at startup. Shell commands can still reach outside the directory, so the shell tool is gated by permissions and starts with the workspace as its working directory. It is not a true sandbox.

## 7. Permissions: allow / ask / deny, global or per-directory

Each operation category (read, write, edit, shell, network if added) has one of three modes. Settings live in two places:

| Scope | Location | Use |
|---|---|---|
| Global | user config dir | Default behavior everywhere |
| Workspace | `<workspace>/.agent/config.json` | Overrides global for that directory |

Workspace settings override global. A config menu in the CLI edits both.

Alternatives considered: ask every time (safe, tedious), trust everything (fast, risky). Per-operation modes with scoped overrides let users be strict in unfamiliar projects and relaxed in their own. Cost: more config code and a precedence rule to understand.

## 8. Context management

Sending the full history on every call is simple but costs more and hits context limits on long tasks.

**Choice, layered:**
1. Truncate large tool outputs (head and tail plus a note) at the time they are returned.
2. Replace old, bulky tool results with short stubs once they are no longer needed.
3. When history nears the model's limit, summarize older turns into a compact task-state note.
4. Keep each task's state separate, so a new task starts with a clean context plus a short project summary.

Cost: summarization can lose detail, so the summary keeps file paths, decisions, and open items, and the full record stays in the change log on disk.

## 9. Change log: token-efficient, with reasoning

The log is written to disk by the agent runtime and is not part of the model context unless needed.

- One compact line-oriented entry per change: timestamp, action, path, and a one-sentence reason. Diffs are not stored in the log.
- A short end-of-task summary lists what changed and why.
- The model supplies the reason as a short field on write/edit calls, so no extra model call is needed for logging.

Alternative: ask the model to write a narrative afterward. That costs extra tokens and can drift from what actually happened. Cost of the chosen approach: reasons are brief, and the log does not replace git history.

## 10. Kiro-style agent flow

The agent works through a task as a visible sequence: understand the request, inspect the workspace, make a short plan, execute steps with tools, verify (run commands or tests), then report with the change summary. A task is the unit for context, logging, and summaries. Cost: a small planning overhead per task, offset by fewer wandering tool calls.

## 11. Build order

Thin vertical slices, each committed: loop with one tool, remaining tools, workspace selection and path safety, permissions and config menu, context management, change log, then extras. Streaming output and sub-agents were considered and are not built (see the README roadmap). Alternative of designing everything first risks unneeded abstraction and delays a working system.
## 12. Project 2: agents talk through Markdown files
Decision: agents share state only through validated Markdown files with stable IDs, not through chat history. Alternatives: a shared conversation (every agent pays for everyone's tokens and can drift) and a database or JSON (harder for a human to review at a checkpoint). Cost: a small parser and validator to maintain, and agents must follow a strict format. Gain: each agent sees only a slice, errors are caught mechanically, and the files double as documentation and a resume point. See `docs/factory-design.md`.
## 13. Project 2: fixed stages, dynamic overlap
Decision: the stage order is configuration, and a dependency graph lets ready tasks run together up to a cap of 3. Alternative: let an orchestrator agent choose the next step, which is flexible but hard to test and can loop. Tasks that own the same file are serialized, and an invalid task graph is rejected before it can deadlock. Threads were chosen over asyncio because the loop, LiteLLM and the shell tool are synchronous.
## 14. Project 2: bounded debugging and human checkpoints
Decision: the test, debug, retest loop stops after 5 rounds (configurable), and checkpoints after requirements and design are on by default. Alternative: loop until the tests pass, which can burn tokens indefinitely. Cost: a hard problem may stop unsolved, and the report then shows the failing output.

## 15. Project 2: a local web app for the IDE
Decision: `python -m agent ide` runs an aiohttp server on 127.0.0.1 and a browser UI with vendored Monaco and xterm.js, using WebSocket for live events. Alternatives: Electron or Tauri (extra toolchain and packaging), a VS Code extension (needs VS Code, harder to test), a terminal UI (no editor, graph or diff). Cost: the UI lives in a browser tab, and security needs care (token, Origin and Host checks, CSP). The frontend is plain ES modules with no build step, so only maintainers need Node, once, to refresh vendored files.
## 16. Project 2: how the factory and IDE were verified
Decision: verify with real execution against the stub provider rather than mocks of the factory itself. A black-box script ran the CLI factory in a temp workspace and checked stage order, overlap and dependencies from the timestamps in `status.md`, the concurrency cap at 1, 2 and 3 from event counts, exactly 5 debug rounds (and an early stop after 2), checkpoint pause and resume, per-role models, and role path scopes. The IDE was started on a random port and probed over HTTP and WebSocket, then driven in headless Chromium by `scripts/ui_check.py`. Cost: stub agents follow a script, so these runs prove the orchestration, validation and security rules, not the quality of a real model's output. A live-model run was not performed at that point; see section 22.
## 17. Project 2: ten stages, with release and acceptance
Decision: extend the six classic stages with quality, security, release and acceptance so a run ends with a releasable project (changelog, version, run script, CI, delivery report) instead of code and tests only. Alternative: stop after documentation and leave packaging to the user. Cost: more calls per run (the live run made 145) and more roles. Gain: the full lifecycle is covered and each step leaves a file that the next one reads. `CLASSIC_STAGES` stays available, and a user may drop stages but not reorder them past their prerequisites.
## 18. Project 2: checks that do not use a model
Decision: the security scan, lint run, trace matrix, version and changelog checks are plain code (`delivery.py`, `iterate.py`), and models only review their output. Alternative: let a model do the whole review. Models can claim a clean scan without running one, and a script is cheap and repeatable. Cost: the scan is a set of regexes and has false positives and misses.
## 19. Project 2: stack profiles instead of free-form commands
Decision: four stacks (`python-cli`, `python-api`, `static-web`, `node`) with a fixed layout and an allow-list of commands, announced to the Architect in its prompt. Alternative: let the model pick any build system. The allow-list keeps model-written commands from reaching the shell with arbitrary text. Cost: other stacks (Go, Java, and so on) are not supported.
## 20. Project 2: iterate mode edits the ground truth, not the code directly
Decision: a change request updates the Markdown files incrementally, hashes entries to find the affected ones, and re-runs only those tasks, tests and docs. The runtime itself writes the version bump and changelog section. Alternative: re-run the whole factory (simple, but it costs the full run and may change code that was fine) or give one agent the request (cheap, but it skips the trace and tests). Cost: more code for diffing entries, and the Analyst must keep IDs stable, which the validator enforces.
## 21. Project 2: IDE choices
- **VS Code look, plain ES modules.** The shell copies the VS Code layout and keybindings so the tool feels familiar, and there is no bundler, so there is nothing to build before running. Pure logic lives in modules with no DOM, and Node's built-in test runner covers it.
- **Vendored Monaco and xterm.js.** Offline use and no CDN, at a cost of 12 MB in the repository and a manual refresh step.
- **CSP keeps `style-src 'unsafe-inline'`.** Strict variants were tested and break Monaco and xterm.js, which inject styles at runtime. Scripts stay locked to `'self'`.
- **Throttle ordering.** The valid token is exchanged before the failure counter is consulted, so a local process cannot lock the user out by guessing.
- **Polling for file changes** (2 s) instead of OS watchers: portable and simple, at the price of a short delay.
- **Hunk review after the write.** The agent writes first and the user rejects afterwards, which restores the file. Blocking each write until approval would stall parallel factory agents.
## 22. Project 2: how far the verification goes
Decision: say plainly what was run. Offline suites (pytest, node tests, the end-to-end and black-box scripts, a headless Chromium check) run in seconds to minutes and are repeatable. One live factory run (Python CLI stack, one model) passed after a prompt fix found by the first, failed run. That is one data point, not a benchmark. Firefox, Safari, Windows, other models, other stacks and live iterate runs are untested. See `docs/TESTING.md`.

## 23. msh: MCP client — official SDK behind a seam, not DIY JSON-RPC
Decision: depend on the official `mcp` SDK (>=2.3.0,<3) and hide it behind one seam (`MCPClient._open_transport`), so a DIY backend could replace it later without touching callers. Alternatives: hand-written JSON-RPC over stdio (no new dependency, but re-implements initialization, the session lifecycle and streamable-HTTP) or full DIY including HTTP (more surface to get wrong). The public client interface never exposes SDK types (`list_tools` returns normalized `MCPToolInfo`), and the supervisor-task asyncio bridge keeps the sync agent core away from anyio task-affinity rules: one thread, one loop, one task owning the transport context manager and the session, operations via a queue and futures. Total teardown (`_teardown`) is the single destruction path used by both `connect()` and `disconnect()`, so a reconnect never leaks a loop or a subprocess. Cost: a thread per server and one nontrivial bridge to test (no-zombie, drop-and-reconnect, exactly-one-thread assertions exist for exactly that reason).

## 24. msh: MCP discovery eager, tools namespaced
Decision: every enabled, confirmed server connects at registry construction (synchronously in the CLI, on a background thread in the IDE so startup never blocks on server health), and tool discovery happens then; only reconnection after a drop is lazy. `enabled: false` is the only way to skip a server. Alternatives: connect on first tool call (a model must guess tool names it has never seen; a dead server surfaces mid-task) or per-task registries (respawning stdio subprocesses per prompt). Tools are renamed `mcp_<server>_<tool>` with sanitized parts and numeric collision suffixes, so they cannot collide with builtins, and `tool_allow`/`tool_deny` filter RAW server names at conversion while `RoleSpec.mcp_tools` uses the namespaced spelling — one deliberate double spelling, locked by a regression test. A `permission_category` field is rejected outright: category is hardcoded `mcp` so no workspace config can remap an untrusted server onto an allow-by-default category.

## 25. msh: skills — lazy bodies, always-included index
Decision: a ~200-token index of every skill rides in the system prompt, and bodies (300-600 tokens each) load on demand through the `use_skill` tool; explicit pinning (`--skill`, `#name`, the IDE pin button) or a role's `skills` list puts a body up front. Alternatives: everything up front (every task pays for every skill) or nothing but names (the model never learns the skill exists in time). Trust is only the three local sources, a denylist validator runs at load and fail-safes, and bodies are capped at `skill_body_max_chars`. Token counting reuses the existing chars/4 estimate, documented as approximate.

## 26. msh: hooks — closed pre, open post, bounded budget
Decision: `pre_tool_use` and `pre_factory_stage` fail closed (exit 2 blocks with the stderr reason; any other exit or a timeout blocks; `{"decision":"ask"}` can force a human prompt but never auto-allow), while every observational event fails open. A 15 s shared *start* deadline stops late hooks of one `pre_*` fire from launching; a hook already running is bounded only by its own `timeout_s` (up to 300 s), and a hook skipped because the deadline passed is treated as allow — the documented trade of worst-case guard latency for availability, which means a lower-priority blocking guard can be bypassed when higher-priority hooks eat the budget; `timeout_s` plus high priority is the fail-closed path for critical guards. Alternatives: everything fail-closed (a slow observer hook could wedge every tool call) or everything fail-open (a broken guard would not guard). Hook and MCP config files are written only by Python helpers, agent tools refuse `.agent/` paths, and a `_writing_config` flag makes `fire()` a no-op during a write, so no hook ever observes its own config being written.

