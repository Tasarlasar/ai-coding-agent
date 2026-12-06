# Build Your Own AI Coding Agent

A personal AI coding agent for the terminal, written in Python, with an agentic software factory and a local web IDE built on it. It runs the basic agentic loop (model call, tool call, observe, repeat) and adds the pieces that make it usable on real projects: a mandatory workspace directory, per-operation permissions, per-task context management and a compact change log. It works with any model that LiteLLM supports, using your own API key, and with OpenAI-compatible endpoints through `--api-base`.

The design is inspired by Claude Code, GitHub Copilot and Cursor Agent, and follows a Kiro-style task flow: understand, inspect, plan, execute, verify, report.

## Project reports and videos

| | Report | Explainer video |
|---|---|---|
| **Project 1** — terminal agent | [REPORT_P1.md](REPORT_P1.md) | [Watch](https://youtu.be/fjXLvg5oUKE) |
| **Project 2** — factory, IDE, MCP, skills, hooks | [REPORT_P2.md](REPORT_P2.md) | [Watch](https://youtu.be/u_iLZP8EgKU) |

## Features

- **Bring your own key, any model.** LiteLLM is the first backend, behind a small `Provider` interface. Local and OpenAI-compatible servers work through `--api-base`.
- **Mandatory workspace.** You choose a directory before any task runs. File tools cannot leave it, including through symlinks.
- **Six tools.** `read_file`, `write_file`, `edit_file` (exact, unique search and replace), `list_dir`, `search` (regex) and `run_shell`.
- **Permissions.** Each category (`read`, `write`, `edit`, `shell`) is `allow`, `ask` or `deny`, set globally or for one directory, from an in-CLI `/config` menu.
- **Per-task context management.** Each task starts with a fresh history plus a short project summary. Large tool outputs are truncated, old bulky results are replaced by stubs, and the history is summarized when it nears the token budget.
- **Token-efficient change log.** The runtime writes one line per successful write or edit (path and a one-sentence reason) to `<workspace>/.agent/changelog.log`, with no extra model call, and prints a summary of at most 15 lines after each task.
- **Software factory (Project 2).** Ten SDLC stages, nine role agents plus a Reviewer, Markdown ground truth, parallel execution, per-role models, checkpoints, a 5-round debug loop and an iterate mode. See below.
- **MCP tool servers (msh).** Local MCP servers (stdio or streamable-HTTP) become first-class tools under the `mcp` permission category: namespaced `mcp_<server>_<tool>` tools, one-time first-enable confirmation, scrubbed results, rate limits, per-server "always". See `docs/mcp-guide.md`.
- **Skills (msh).** Local instruction packs with a token-capped always-included index, lazy `use_skill` loading, session pinning and five builtins. See `docs/skills-guide.md`.
- **Hooks (msh).** Local automation on nine events (pre/post tool use, factory stages, permission decisions, errors): fail-closed pre guards (exit 2 blocks), prompt snippets injected into the conversation, IDE badges. See `docs/hooks-guide.md`.
- **Web IDE (Project 2).** A VS Code style local IDE with editor, terminal, git, agent chat and the factory dashboard. See below.
- **Offline tests.** A scripted `FakeProvider` lets the whole loop be tested without network access.

## Architecture

```mermaid
flowchart LR
    U[User] --> CLI[cli.py<br/>prompts, /config, /workspace]
    CLI --> CFG[config.py<br/>global + workspace settings]
    CLI --> LOOP[loop.py<br/>AgentLoop]
    LOOP --> CTX[context.py<br/>truncate, stub, summarize]
    LOOP --> PROV[providers/<br/>Provider interface]
    PROV --> LLM[(LiteLLM:<br/>any model or api-base)]
    LOOP --> GATE[permissions.py<br/>allow / ask / deny]
    GATE --> TOOLS[tools.py<br/>read, write, edit, list, search, shell]
    TOOLS --> WS[workspace.py<br/>path confinement]
    LOOP --> LOG[changelog.py<br/>.agent/changelog.log]
```

One task runs as follows. The loop sends the history and tool schemas to the provider. For each tool call in the reply, it validates the arguments, asks the permission gate, runs the tool inside the workspace and appends the result to the history. When the model replies without tool calls, or the step limit is reached, the task ends and the change summary is printed. `agent/` depends on the `Provider` interface only; `litellm_provider.py` is the single module that imports LiteLLM.

See `docs/design-decisions.md` for the alternatives considered and why each choice was made, and `docs/security.md` for the limits of the safeguards.

## Factory (Project 2)
`python -m agent factory "<idea>" --workspace DIR` runs a team of role agents over a fixed pipeline of ten stages: requirements, design, coding, testing, debugging, documentation, quality, security, release and acceptance. Roles: Analyst, Architect, Developer, Tester, Debugger, Writer, SecurityAuditor, DevOps, Integrator, and a Reviewer that gates each stage. The agents communicate only through Markdown files in `<workspace>/.factory/runs/<run-id>/` (a spec with stable IDs `REQ-n`, `DES-n`, `TASK-n`, `TEST-n`, `DOC-n`, validated mechanically), which keeps each agent's context small and reduces hallucination. Independent tasks run in parallel (default 3 at once), the Tester and Writer work while the Developers code, and a human checkpoint follows requirements and design by default. The debug loop stops after 5 rounds. Besides the code and tests, a run leaves a README and docs, a `CHANGELOG.md`, `VERSION`, `RELEASE_NOTES.md`, a `Makefile`, CI config, `scripts/run.sh`, and `DELIVERY_REPORT.md` with a requirement-to-test trace matrix, quality findings and a security scan. Four stacks are supported (`python-cli`, `python-api`, `static-web`, `node`; `--stack auto` lets the Architect choose). See `docs/factory-design.md`.

Offline demo (no model, no key; needs pytest in the same environment):
```
.venv/bin/python -m agent factory "text statistics tool" --workspace "$(mktemp -d)" --stub --yes-checkpoints
```
Against any OpenAI-compatible endpoint (a local server or a hosted API):
```
export AGENT_API_KEY=...
.venv/bin/python -m agent factory "a todo command line tool" --workspace ~/projects/demo \
    --api-base http://localhost:8000/v1 --model openai/<model-id> --stack python-cli
```
Useful flags: `--stack {auto,python-cli,python-api,static-web,node}`, `--concurrency N` (1 to 8), `--debug-rounds N` (1 to 20), `--yes-checkpoints`, `--resume RUN_ID`, `--git-commits`, `--test-command CMD`, `--grant write,edit,shell`, `--max-steps N`. Per-role models go in the global config (`factory.roles`). Add `.factory/` to the `.gitignore` of your project. Each run writes `summary.json` and `summary.md` with time, tokens, calls, debug rounds and the test pass rate.

### Iterate mode (change an existing project)
```
.venv/bin/python -m agent factory iterate "add a --top option to the report" --workspace DIR [--run RUN_ID] [--stub]
```
Records `CR-n` in `.factory/changerequests.md`, updates the Markdown ground truth incrementally (existing IDs are kept), re-runs only the affected tasks, tests and docs, adds a section to `CHANGELOG.md` and bumps the minor version. It stops with a clear message if the workspace has no finished factory run. The IDE has an Iterate button for the same thing.

A five-minute live demo runbook (CLI, IDE, chat, and a live factory run) is in `docs/DEMO_P2.md`.

## IDE (Project 2)
`python -m agent ide --workspace DIR` starts a local web IDE and opens it in your browser (add `--stub` for an offline demo with scripted agents, `--no-browser` to only print the link; the first start takes several seconds because LiteLLM is imported). The look and keyboard model follow VS Code:
- Activity bar with Explorer, Search, Source Control (real git: status, diff, stage, commit, discard), Run and Factory, MCP Servers, Skills, Agent Chat and Settings; resizable side bar and bottom panel; status bar.
- Explorer with file icons, inline create and rename (F2), drag and drop, delete confirmation and external-change polling.
- Monaco editor with preview and pinned tabs, split editor groups, breadcrumbs, minimap, find and replace, and problem markers (JSON, CSS, HTML, JS/TS from Monaco, Python syntax from the server).
- Quick open (`Ctrl/Cmd+P`) and command palette (`Ctrl/Cmd+Shift+P`) with fuzzy matching, `:` go to line, `@` symbols, `#` search in files. Dark Modern and Light Modern themes. Zen mode.
- Integrated terminal (xterm.js on a PTY, macOS and Linux), Problems, Output, Changes and Factory panels.
- Agent Chat: collapsed step groups, tool cards, inline permission cards (Allow once, Always, Deny), per-hunk Accept/Reject of agent writes, `#file` context chips, model picker.
- Factory view: idea box, stack, concurrency and debug-round controls, live pipeline graph, stage tree, checkpoint approval, metrics, Iterate, resume.
- MCP Servers panel: per-server state badges, first-enable Confirm, Retry, enable toggle, live `mcp_status_changed` updates. Skills panel: source badges, pin toggle, read-only body viewer. The Activity view renders hook invocations with allow/block/error badges and `GET /api/hooks` lists the configuration.
- A Settings editor (user and workspace scope) that replaces `/config`, and an Activity viewer of every agent write.

Security: the server binds `127.0.0.1` only (no option to change it), requires a random per-launch token (exchanged for an `HttpOnly` `SameSite=Strict` cookie), checks `Host` and `Origin`, sends a Content-Security-Policy, limits request sizes, routes every file path through the symlink-safe workspace check, and never sends API keys to the browser. The terminal and agent shell follow the `shell` permission. Node is not needed to run the IDE; the Monaco and xterm.js assets are vendored at pinned versions (see Vendored assets below). See `docs/ide-design.md`, `docs/USER_GUIDE.md` and `docs/security.md`.

![Editor](docs/images/ide-editor.png)
![Factory](docs/images/ide-factory.png)

### Vendored assets
The IDE ships Monaco editor 0.52.2 (core, all basic-language grammars, and the json, css, html and typescript language services), xterm.js 5.5.0 and @xterm/addon-fit 0.10.0, all MIT, about 12 MB, under `agent/ide/static/vendor/`. `scripts/vendor_assets.py` pins the versions and regenerates `VERSIONS.md` with tarball checksums. Only maintainers need Node and npm, and only to refresh them.

### Factory and IDE configuration
Factory settings live under a `factory` key in the global `config.json`: `concurrency` (default 3), `debug_max_rounds` (default 5), `checkpoints` (default after requirements and design), `stages`, `token_budget`, `min_call_interval_s`, `backoff` and `roles`. Each role can set `model`, `api_base`, `api_key_env` (the name of an environment variable, never the key itself), `max_steps` and `token_budget`; unset roles use the global model.
```json
{"factory": {"concurrency": 3, "debug_max_rounds": 5,
  "roles": {"Developer": {"model": "openai/model-a", "api_base": "http://localhost:8000/v1", "api_key_env": "DEV_KEY"},
            "Tester": {"model": "openai/model-b"}}}}
```
A workspace `.agent/factory.json` can only tune concurrency, correction and revision limits, debug rounds, turn checkpoints on, and role step and token limits. It cannot change models, endpoints, stages, the test command or switch checkpoints off, so a cloned repository cannot redirect keys or loosen scopes. The IDE settings page edits the same files (global or workspace scope) and shows keys as set or unset only.

### Factory and IDE security
- Role path scopes are enforced in code: Analyst and Architect write only inside `.factory/`, the Tester only `tests/` (and its index), the Writer only `docs/` and the README, Developers only the files their task owns. Out-of-scope writes are refused before the permission prompt, and a shell command that changes files outside the scope fails the stage.
- Tasks that own the same file never run together, and concurrent git commits share one lock.
- The IDE binds `127.0.0.1`, needs the per-launch token, checks `Host`/`Origin`, sends a CSP, and uses the same path safety and permission gate as the CLI. Wrong-token guesses are throttled without locking out the valid launch link. The CSP keeps `style-src 'unsafe-inline'` because Monaco and xterm.js need it. Details: `docs/security.md`.
## Install

Requires Python 3.10 or newer (verified on 3.12 and 3.14; see Testing).

```
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

`.[dev]` adds pytest. Use `.` if you only want to run the agent.

## Quick start

```
export AGENT_API_KEY=...            # or a provider variable such as OPENAI_API_KEY
.venv/bin/python -m agent --model gpt-4o
```

The CLI asks for a workspace directory (required; the last one is offered again). Then type a task:

```
Workspace directory (required): ~/projects/demo
> create a small Python package with an add function and a test
```

Each line you type is one task. The agent prints its steps as it works. Tool calls show as `-> edit_file src/app.py` followed by a one-line result. When a category is set to `ask`, you are prompted `[y/n/a]` (yes, no, always for this session).

## Usage

Flags apply to the current run only:

| Flag | Meaning |
|---|---|
| `--workspace PATH` | Workspace directory (otherwise you are asked) |
| `--model NAME` | Model name, for example `gpt-4o` |
| `--max-steps N` | Maximum model calls per task (default 25) |
| `--api-base URL` | Custom API base URL, for local or OpenAI-compatible servers |

Commands inside the CLI: `/config` (permissions, model, API key), `/workspace` (switch directory), `/help`, `/exit`. Ctrl-C during a task interrupts it and returns to the prompt.

`run_shell` uses the workspace as its working directory, has a 60 s timeout and does not pass environment variables whose names look secret. Output is not token-streamed.

### Using any model

LiteLLM picks the provider from the model name, so any model it supports works with your own key:

```
export AGENT_API_KEY=...
.venv/bin/python -m agent --model gpt-4o
.venv/bin/python -m agent --model anthropic/claude-sonnet-4-5
```

For an OpenAI-compatible endpoint, such as a local model server or any gateway that speaks the OpenAI chat API, set `--api-base` and prefix the model name with `openai/` so LiteLLM uses the OpenAI protocol:

```
export AGENT_API_KEY=<key the endpoint expects>
.venv/bin/python -m agent --api-base http://localhost:8000/v1 --model openai/<model-id>
```

The endpoint's `/v1/models` route normally lists valid model IDs. When `--api-base` is set, the missing-credentials check is skipped, since some local servers need no key. The model and `api_base` can also be saved from `/config` or `config.json` (global only).

## Configuration and permissions

Type `/config` to view and edit each operation category as `allow`, `ask` or `deny`, and to choose where the change is saved: globally, or for the current workspace only.

| Scope | File | Notes |
|---|---|---|
| Global | `~/.config/agent-cli/config.json` (or `$XDG_CONFIG_HOME`, `%APPDATA%`, `$AGENT_CONFIG_DIR`) | Default everywhere |
| Workspace | `<workspace>/.agent/config.json` | Overrides global for that directory only |

Workspace settings win over global, per key. Defaults: `read` allow, `write`, `edit` and `shell` ask. The menu shows where each value comes from (`default`, `global`, `workspace`). Answering `always` at a prompt allows that category for the rest of the session only.

Other settings (`max_steps`, `shell_timeout_s`, `output_limit_chars`, `context_budget_tokens`) can be set in `config.json`. `model` and `api_base` are global only, so a cloned repository cannot redirect your API key. If a workspace config loosens a permission compared with your global mode, the CLI asks once per session before honoring it.

The API key comes from `AGENT_API_KEY`, else `credentials.json` in the global directory (mode 0600), else a provider variable such as `OPENAI_API_KEY`. A corrupt config file is ignored with a warning and never overwritten.

## Change log

Each task appends to `<workspace>/.agent/changelog.log`. The runtime writes it, and it is not sent to the model unless the model reads it.

```
# task 2026-01-15T10:32:00 | Add a CLI entry point
2026-01-15T10:32:05 | write | src/app.py | Create entry point with main()
2026-01-15T10:33:10 | edit | src/app.py | Fix off-by-one in loop
#> Task done: 2 change(s)
#>   src/app.py: Fix off-by-one in loop
#> verify: 1 shell run(s), last exit 0
# end 2026-01-15T10:32:00 done | 2 changes
```

Only successful writes and edits get a line. Reads and shell commands are never logged, and shell command text never reaches the file. The terminal summary also lists the shell commands that ran and their exit codes. The next task starts with fresh context plus a short project summary built from this log.

## Project layout

```
agent/
  cli.py            CLI: workspace prompt, /config menu, task prompt loop
  loop.py           AgentLoop: model call, tool calls, results, repeat
  tools.py          Tool schemas and implementations
  permissions.py    PermissionGate: allow / ask / deny per category
  config.py         Global and workspace settings, credentials, remembered state
  context.py        Truncation, stubbing and summarization of history
  changelog.py      Compact runtime-written change log
  workspace.py      Workspace selection and path confinement
  prompts.py        System and summarization prompts
  secrets.py        Secret-name detection and scrubbing
  providers/
    __init__.py     Provider interface, Response, ToolCall, ProviderError
    litellm_provider.py  LiteLLM backend (the only litellm import)
    fake.py         Scripted provider for offline tests
  factory/          Factory: roles, validator, scheduler, runner, stacks, delivery checks, iterate, CLI, stub scripts
  ide/              Web IDE: aiohttp server, git, terminal, chat and factory bridge, static/ frontend
tests/              pytest suite (offline) and tests/js node tests
scripts/            e2e_check.py, blackbox_factory.py, ui_check.py, vendor_assets.py
docs/               design, security, user guide, testing, report and submission material
```

## Testing
```
.venv/bin/python -m pytest -q                                   # 841 passed, 1 skipped (about 150 s)
.venv/bin/python scripts/e2e_check.py                           # 43/43 checks
.venv/bin/python scripts/e2e_msh_check.py                       # 19/19 checks (mcp + skills + hooks)
IDE_JS=agent/ide/static/js node --test tests/js/*.test.mjs      # 74 passed (needs Node)
.venv/bin/python scripts/blackbox_factory.py                    # 133/133 checks, four stacks + msh (about 24 s)
.venv/bin/python scripts/ui_check.py                            # 180 PASS, 0 FAIL (about 70 s; needs Playwright)
```
The first, second and fourth run offline and need no API key. The skipped test needs a non-loopback network address. CI runs pytest, e2e and the node tests on Python 3.12 and 3.14, the versions verified. Python 3.10 is the declared minimum and was only syntax-checked, and 3.11 and 3.13 were not run. `ui_check.py` drives the IDE in headless Chromium through Playwright (installed under `/tmp`, not a project dependency), rewrites the screenshots in `docs/images/` and is an opt-in manual CI job. The numbers above were measured on 2026-12-01 on macOS with Python 3.14.8 and Node 26. See `docs/TESTING.md` for what each suite covers and what is not verified.

Manual smoke checks that need a terminal (and, for the last item, a real model):

1. Start with no workspace (`--workspace` omitted, none remembered): a task is refused until a valid directory is entered, and a missing path or a file is rejected with a message.
2. Restart: the last directory is offered with `[Enter]`, and a new path can be typed instead.
3. `/config`: each category shows its mode and source. Set `shell` to `deny` at workspace scope and check `<workspace>/.agent/config.json`. Another workspace still shows the global value.
4. With a real model, ask for "create a small Python package with a function and a test". It should create the package and a `tests/` directory, run the tests and print a change summary.

## Limitations

- `run_shell` is not a sandbox. It runs with your user's rights and can reach outside the workspace. Keep `shell` on `ask` or `deny` in directories you do not trust. See `docs/security.md`.
- Models without native tool calling are not supported.
- Output is not streamed; a reply appears once the model call finishes.
- Context summarization can lose detail. The change log on disk keeps the record of changes.
- Token counts are estimated at about four characters per token unless the provider reports usage.
- Tested mostly with scripted providers. One live factory run passed (Python CLI stack, `openai/claude-sonnet-4.5` through an OpenAI-compatible gateway, 1,177 s, 1.48 M tokens, 1 of 5 debug rounds used). No other model, stack or iterate run was tried live, and results depend on the model's tool-calling quality.
- The IDE was exercised only in headless Chromium on macOS. Firefox, Safari and Windows are untested, and the integrated terminal needs a POSIX PTY, so it does not work on Windows.
- Hunk review of agent writes happens after the write: reject restores the file, it does not stop the write. This applies to chat and factory writes alike.
- Factory role scopes for `run_shell` are detective (a hash audit at the end of a stage), not preventive.
- Generated projects install no dependencies automatically; test, lint and run commands are limited to an allow-list.

## Roadmap

- Streaming output.
- A network permission category.
- A sandboxed shell tool.
- Optional richer terminal UI.

## See also

- `REPORT_P1.md`: Project 1 technical report (terminal agent)
- `REPORT_P2.md`: Project 2 technical report (factory, IDE, MCP, skills, hooks)
- `docs/design-decisions.md`: choices and tradeoffs
- `docs/security.md`: safeguards and their limits
- `docs/factory-design.md`: the agentic software factory
- `docs/ide-design.md`: the web IDE
- `docs/mcp-guide.md`: MCP tool servers
- `docs/skills-guide.md`: skills
- `docs/hooks-guide.md`: hooks
- `docs/USER_GUIDE.md`: task-oriented walkthrough with screenshots
- `docs/TESTING.md`: what is tested and how, with measured counts
- `docs/REPORT.md`, `docs/VIDEO_GUIDE.md`, `docs/SLIDES.md`, `docs/SUBMISSION.md`: submission material (technical report, video walkthrough guide, slides, checklist)

## License

MIT. See `LICENSE`.
