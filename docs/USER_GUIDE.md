# User guide

Task-oriented steps for the CLI agent, the software factory and the IDE. Commands assume you are in the repository root and have created the virtual environment (see the README, Install). Screenshots come from `scripts/ui_check.py`, which drives the IDE in headless Chromium with scripted agents.

## 1. Install and check that it works
```
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m agent --help
```
Python 3.12 and 3.14 are verified. For a real model, set a key: `export AGENT_API_KEY=...` (or a provider variable such as `OPENAI_API_KEY`). The offline demos below need no key.

## 2. Ask the CLI agent to do a task
```
.venv/bin/python -m agent --workspace ~/projects/demo --model gpt-4o
> create a small Python package with an add function and a test
```
You choose a workspace first, and the agent cannot write outside it. When a category is set to `ask`, answer `y`, `n` or `a` (always, this session only). Use `/config` to set `read`, `write`, `edit` and `shell` to `allow`, `ask` or `deny`, `/workspace` to switch directory and `/exit` to quit. After each task the agent prints at most 15 lines of changes, also stored in `<workspace>/.agent/changelog.log`.

For a local or hosted OpenAI-compatible endpoint:
```
.venv/bin/python -m agent --api-base http://localhost:8000/v1 --model openai/<model-id>
```

## 2b. Extend the agent: MCP servers, skills, hooks

**MCP servers** (external tool servers, category `mcp`, default `ask`) are configured in the `mcp_servers` block of `config.json` (global) or `<workspace>/.agent/config.json` (workspace wins). A stdio server is confirmed once before its first launch; `/mcp` in the REPL lists every server's transport, state, tool count and last error. Its tools appear as `mcp_<server>_<tool>` and follow the normal permission prompt (`server: first-argument`); answering *always* silences only that server for the session. See `docs/mcp-guide.md`.

**Skills** are local instruction packs. Five ship built in (`write-tests`, `git-commit-hygiene`, `code-review`, `debug-loop-discipline`, `docs-update`); add your own under `~/.config/agent-cli/skills/` or `<workspace>/.agent/skills/` as `<name>/SKILL.md`. The model loads a body through the `use_skill` tool on demand; pin one up front with `--skill <name>` or `#<name>` in the REPL, and list them with `/skills`.

**Hooks** are local automation in `<workspace>/.agent/hooks.json` (or the global one): a shell command or prompt snippet on events such as `pre_tool_use`, `post_tool_use`, `on_permission_decision` or `pre_factory_stage`. Pre hooks fail closed (exit 2 blocks the action with your stderr text); everything else never breaks a task. See `docs/hooks-guide.md`.

## 3. Build a whole project with the factory
Offline demo first (scripted agents, no key):
```
.venv/bin/python -m agent factory "text statistics tool" --workspace "$(mktemp -d)" --stub --yes-checkpoints
```
With a model, and choosing a stack:
```
.venv/bin/python -m agent factory "a todo command line tool" --workspace ~/projects/todo \
    --api-base http://localhost:8000/v1 --model openai/<model-id> --stack python-cli --grant write,edit,shell
```
Without `--yes-checkpoints` the run pauses after requirements and after design. Read `.factory/runs/<run-id>/spec.md` (or `design.md`), then approve, reject with a note, or abort at the prompt. `--grant` allows the listed permission categories for this run without asking for each file write and command. The run prints each stage, then a report. Look at these results:

| File | What it tells you |
|---|---|
| `DELIVERY_REPORT.md` (project root) | what was built, files, how to run, test result, findings |
| `.factory/runs/<id>/summary.md` | time, calls, tokens per role, debug rounds, test pass rate |
| `.factory/runs/<id>/trace.md` | requirement to design to task to test to doc matrix |
| `.factory/reports/` | quality and security findings of the latest run |
| `CHANGELOG.md`, `VERSION`, `RELEASE_NOTES.md`, `scripts/run.sh`, `Makefile` | release files |

If the tests still fail after 5 debug rounds, the run stops with outcome `debug_limit` and prints the failing output. If a run is interrupted, continue it with `--resume <run-id>`. Add `.factory/` to the project's `.gitignore`.

Choose models per role in the global `config.json` (see the README, Factory and IDE configuration), for example a stronger model for the Architect and a cheaper one for the Writer.

## 4. Change a finished project (iterate mode)
```
.venv/bin/python -m agent factory iterate "add a --top option to the report" --workspace ~/projects/todo
```
The factory records `CR-1` in `.factory/changerequests.md`, updates the specification and design, and re-runs only the affected tasks, tests and docs. It then adds a section to `CHANGELOG.md` and bumps the minor version (0.1.0 becomes 0.2.0). The final lines list the tasks re-run and kept. Use `--run <run-id>` to base the change on a specific earlier run. The command fails with a message if the workspace has no finished factory run.

## 5. Start the IDE
```
.venv/bin/python -m agent ide --workspace ~/projects/todo
```
The browser opens on a link that contains a one-time token. Startup takes a few seconds. If no browser opens, use `--no-browser` and open the printed link yourself. The link is valid only for a short time after launch, so restart the IDE for a new one if it stops working. Add `--stub` for an offline demo with scripted agents. Stop it with Ctrl-C in the terminal.

### Files and editing
The Explorer (`Ctrl/Cmd+Shift+E`) shows the workspace. Click a file for a preview tab and double-click to keep it open. Right-click for new file, rename (F2), delete and more, or drag a file onto a folder. Save with `Ctrl/Cmd+S`.

![Explorer](images/ide-explorer.png)
![Editor](images/ide-editor.png)

Split the editor with `Ctrl/Cmd+\` and move between groups with `Ctrl/Cmd+1`, `2`, `3`.

![Editor groups](images/ide-editor-groups.png)

### Find things
`Ctrl/Cmd+P` opens files by fuzzy name. `Ctrl/Cmd+Shift+P` opens the command palette. In the same box, type `:` for a line number, `@` for symbols in the file or `#` to search text in all files. `Ctrl/Cmd+Shift+F` opens the search view.

![Command palette](images/ide-palette.png)
![Search](images/ide-search.png)

### Problems
The Problems panel (`Ctrl/Cmd+Shift+M`) lists errors and warnings for JSON, CSS, HTML, JavaScript and TypeScript (from Monaco) and syntax errors in Python files (from the server). Click a row to jump to it.

![Problems](images/ide-problems.png)

### Git
Source Control (`Ctrl/Cmd+Shift+G`) shows changed files. Click one for a diff, use the plus and minus buttons to stage or unstage, type a message and commit. Discard asks for confirmation. The IDE does not push, pull or clone.

![Source control](images/ide-scm.png)

### Terminal
`` Ctrl+` `` opens an integrated terminal in the workspace. It is a real shell with your rights, so it is not limited by the agent's permissions, and it works on macOS and Linux only.

### Ask the agent
Open the chat with `Ctrl/Cmd+L`. Type a task, and use `#` to attach a file or folder. When a tool needs permission, a card appears in the conversation: Allow once, Always (this session) or Deny. Each write shows a diff with Accept and Reject for each hunk or the whole file. Reject puts the previous content back on disk. The Stop button ends a running task. Pick a model from the picker under the input. The Activity view also shows hook invocations (allow/block/error badges) as they fire.

![Agent chat](images/ide-chat.png)

### Run the factory from the IDE
Open Run and Factory from the activity bar (or the command palette, "Show Run and Factory"), type the idea, choose a stack, concurrency and debug rounds, and press Start. The pipeline graph shows each stage and parallel task live. At a checkpoint a banner offers Approve, Reject with a note, or Abort, with links to the artifact to read first. Click a node or artifact to open it as a read-only tab, where IDs such as `REQ-2` link to their entries. When a run has finished, Iterate takes a change request, and Resume appears for interrupted runs. The Activity view lists every agent write with its role and reason.

![Factory](images/ide-factory.png)

### MCP servers and Skills panels
The MCP Servers view (activity bar) lists every configured server with its transport, a state badge (connected, connecting, pending-confirm, error, disabled) and tool count. Confirm approves a stdio server's first launch, Retry reconnects a failed one, and the enable toggle writes the workspace config. The Skills view lists every installed skill with its source (builtin, global, workspace), description and body viewer; Pin loads a skill into every task this session. Both panels update live while the IDE runs.

### Settings and themes
The Settings gear opens a searchable settings editor with User and Workspace tabs. Set the model, endpoint, per-role models, checkpoints and permissions there. API keys are write-only: the page shows only whether a key is set. The Workspace tab cannot change models, endpoints or keys, by design. Switch between Dark Modern and Light Modern from the command palette ("Color Theme").

![Settings](images/ide-settings.png)
![Light theme](images/ide-light.png)

### Keyboard shortcuts
`Ctrl` below is `Cmd` on macOS, except where marked.

| Keys | Action |
|---|---|
| `Ctrl+P`, `Ctrl+Shift+P` | quick open, command palette |
| `Ctrl+S` | save |
| `Ctrl+B`, `Ctrl+J` | toggle side bar, panel |
| `Ctrl+Shift+E/F/G` | Explorer, Search, Source Control |
| `Ctrl+Shift+M` | Problems |
| `Ctrl+L` | focus agent chat |
| `` Ctrl+` `` (the Control key on every platform) | terminal |
| `Ctrl+\`, `Ctrl+1/2/3`, `Ctrl+W` | split, focus group, close tab |
| `Ctrl+F`, `Ctrl+H`, `Ctrl+G` (Control key on every platform) | find, replace, go to line |
| `Ctrl+K Z` | Zen mode |

## 6. Troubleshooting
- **A 401 error or an old link:** the launch link expires shortly after first use. Restart the IDE and open the new link.
- **Nothing happens after the command:** the first start imports LiteLLM and can take around 7 seconds.
- **A run stops with `debug_limit`:** the tests were still failing after 5 rounds. Read `tests-last.md` in the run folder, fix the cause or raise `--debug-rounds` (up to 20).
- **A stage fails with a provider error:** the message includes a resume hint. Fix the key, endpoint or model, then run with `--resume <run-id>`.
- **Node stacks fail immediately:** `static-web` and `node` need Node on the machine.
- **Firefox, Safari or Windows:** not tested.
