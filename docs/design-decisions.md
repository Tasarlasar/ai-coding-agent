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
Decision: verify with real execution against the stub provider rather than mocks of the factory itself. A black-box script ran the CLI factory in a temp workspace and checked stage order, overlap and dependencies from the timestamps in `status.md`, the concurrency cap at 1, 2 and 3 from event counts, exactly 5 debug rounds (and an early stop after 2), checkpoint pause and resume, per-role models, and role path scopes. The IDE was started on a random port and probed over HTTP and WebSocket, then driven in headless Chromium by `scripts/ui_check.py`. Cost: stub agents follow a script, so these runs prove the orchestration, validation and security rules, not the quality of a real model's output. A live-model run was not performed.
