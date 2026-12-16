# Ciro user guide

Run commands from the project root. The CLI, IDE chat and goal view share a local Qwen3 agent. A goal can finish directly or delegate focused tasks. No fixed sequence of SDLC stages runs.

The installed command is `ciro`. The examples use the equivalent `python -m agent` so they also work from a checkout. See [upgrading](../CHANGELOG.md#upgrading) for environment aliases and [the project record](CIRO.md) for the current architecture and priorities.

## 1. Install and check that it works
```
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m agent --help
```
Start Ollama on localhost (port 11434). If it is not already running, use a separate terminal.

```sh
OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_NO_CLOUD=1 ollama serve
```

Download the default Q4 model once with `ollama pull qwen3:4b-instruct`. Local inference requires no API key. On the 8 GB M1, the [Ollama cache setting](https://docs.ollama.com/faq) above reduced the 8,192-token cache from 1,152 to 612 MiB. Model weights stay Q4. The cache setting applies to the server process and can change sampled outputs.

For native thinking, install `qwen3:4b` with `ollama pull qwen3:4b` if missing. Launch the CLI or IDE with `CIRO_THINK=1`. For example, run

```sh
CIRO_THINK=1 .venv/bin/python -m agent factory "Explain the parser's fallback behavior." --workspace ~/projects/demo
```

This chooses a different Qwen3 4B checkpoint for every local role. Thinking and the answer share the generation budget. A single turn can take minutes on an M1. Omit the variable to use Instruct. Ciro discards Ollama's separate thinking text and keeps only the answer, tool calls and usage metrics.

## 2. Ask the CLI agent to do a task
```
.venv/bin/python -m agent --workspace ~/projects/demo
> create a small Python package with an add function and a test
```
You choose a workspace first, and file tools stay inside it. Approved shell commands run with your OS privileges. When a category is set to `ask`, answer `y`, `n` or `a` (always, this session only). Use `/config` to set `read`, `write`, `edit` and `shell` to `allow`, `ask` or `deny`, `/workspace` to switch directory and `/exit` to quit. Goal summaries are saved under `.factory/runs/`. Ignore that directory in version control.

Explicitly choosing another chat provider bypasses the local goal runner. The optional provider path supports MCP tools and skills. Only use a trusted endpoint.
```
.venv/bin/python -m agent --api-base http://localhost:8000/v1 --model openai/<model-id>
```

## 2b. Extend the agent: MCP servers, skills, hooks

**MCP servers** (external tool servers, category `mcp`, default `ask`) are configured in the `mcp_servers` block of `config.json` (global) or `<workspace>/.agent/config.json` (workspace wins). A stdio server is confirmed once before its first launch; `/mcp` in the REPL lists every server's transport, state, tool count and last error. Its tools appear as `mcp_<server>_<tool>` and follow the normal permission prompt (`server: first-argument`); answering *always* silences only that server for the session. See `docs/mcp-guide.md`.

**Skills** are local instruction packs. Five ship built in (`write-tests`, `git-commit-hygiene`, `code-review`, `debug-loop-discipline`, `docs-update`); add your own under `~/.config/agent-cli/skills/` or `<workspace>/.agent/skills/` as `<name>/SKILL.md`. The model loads a body through the `use_skill` tool on demand; pin one up front with `--skill <name>` or `#<name>` in the REPL, and list them with `/skills`.

**Hooks** are local automation in `<workspace>/.agent/hooks.json` (or the global one): a shell command or prompt snippet on events such as `pre_tool_use`, `post_tool_use`, `on_permission_decision`. Pre hooks fail closed (exit 2 blocks the action with your stderr text); everything else never breaks a task. See `docs/hooks-guide.md`.

## 3. Run a goal

```sh
.venv/bin/python -m agent factory "Locate the parser and explain how it handles empty input" --workspace ~/projects/demo --mode interactive
.venv/bin/python -m agent factory "Fix the empty-input bug and run the existing parser tests" --workspace ~/projects/demo --mode autonomous
```

Interactive mode encourages clarification. Autonomous mode lets the agent work independently. It can spend one retry within the existing budget on a failed command, an unchecked edit or a source answer with missing evidence. Both respect permission prompts. Each request starts fresh. Include necessary context in the goal. The `--stub` option uses scripted responses and can write demo files, so use a disposable workspace.

### Give the agent a test command

For a small starter file, you can include the current source and the expected behavior in the request. Ciro can use that context directly. For partial files, tell it which lines are missing. It can read the rest before editing.

Python file writes give the model a short warning about syntax errors and functions left with only `pass` or `...`. Targeted edits give this feedback when read access is set to `allow`. These checks parse source without executing it. They are advisory and the file can still contain errors after a successful write. Exact replacements reject ambiguous matches and preserve uniform Windows line endings.

For a live CLI goal, specify a repeatable check from your project. For example, in a workspace that uses pytest, run

```sh
.venv/bin/python -m agent factory "Fix the parser. Keep the tests unchanged." --workspace ~/projects/demo --check-command "python3 -m pytest -q tests/test_parser.py"
```

The runner executes the check after a successful batch of file edits and sends the output to Qwen. A repair triggers another check. These runs use the existing shell permissions, hooks and timeout. Use a trusted command that is safe to repeat. It runs in the workspace with your OS privileges. A denial or timeout stops automatic checks for the goal.

The runner schedules up to two checks. An exact match run by the model counts toward this limit. Further edits require a fresh check before the runner can report a verified change. The `check_results` list in the run summary records the requested command's outcomes in order. `check_pending` flags a later edit that still needs checking. A successful unrelated command cannot clear a failing requested check. Only edits observed through the file tools trigger automatic checks.

### Call and context limits

The primary agent can invoke an explorer or reviewer with read access, or a coder with normal file and shell permissions. Each receives an isolated objective. They share one provider and a budget of 25 calls (override with `--max-steps`). Delegates have at most six calls and cannot delegate.

Ciro omits tools denied by workspace settings from the model prompt. The permission gate still checks unsolicited calls. Read-only agents get shorter instructions focused on evidence, and a read-only primary offers explorer and reviewer roles. When context fills up, Ciro prioritizes the latest specialist report over incidental directory listings, after the latest exchange, check, edit and source.

Autonomous agents can finish early. If a read, identical overwrite or failed action repeats a recent batch with identical results, the agent gets a chance to change approach. Another repeat immediately afterwards ends that agent as `unresolved`. Each specialist tracks its own last four batches. New edits, successful shell commands and delegations reset this history. Interactive sessions leave this decision to you.

Local calls use up to 8,192 tokens. Lower `context_budget_tokens` to reduce memory pressure. The model can generate up to the remaining estimated space after instructions, tool definitions, history and a safety margin. Compaction normally reserves one third of usable space for Instruct or half for native thinking. A long goal can borrow from that reserve. Short prompts leave more room for generation.

Ciro keeps the goal, removes identical reads between changes and prioritizes the latest result, shell check, edit and source when space runs low. Long tool outputs may be excerpted. Use narrow line ranges to recover missing details. Each local run records per-call `budgets` in the summary with the requested window and reply limit. When Ollama returns usage, it also records prompt and generation counts and whether a thinking field was present. A length stop discards incomplete tool calls.

Check `.factory/runs/<id>/summary.json` for the trace, answer, files changed through file tools, and last shell exit. A result of `answered` means no observed file writes. A result of `changed` means an observed edit followed by a successful command. Neither certifies that the command tested the goal. Both return CLI exit code 0. A change without a subsequent command is `unverified`. Inspect unresolved actions and failures before retrying. Shell writes are outside the file review log.

For source questions ask for citations in `path:line` or `path:start-end` form. The runner checks recognized references against numbered lines shown by successful knowledge, search or read tools, including evidence from completed delegates. Paths listed as related are only leads. A tool edit invalidates previous evidence for that file. A shell command can invalidate the whole set. If requested citations are missing or unsupported, the summary records `unverified` and an `evidence_issue`. The checks also flag some unseen function and test names. They cannot determine whether every statement is correct. Verify consequential answers against the referenced code.

## 4. Enable local graph retrieval

Use a dedicated local [Neo4j Community](https://neo4j.com/deployment-center/) instance. Tested with 5.26.35 and the [Query API](https://neo4j.com/docs/query-api/current/query/). Bind to loopback, keep authentication enabled and set the initial password for the neo4j user. On an 8 GB machine, start with a small dedicated database and monitor memory pressure. The disposable test instance used 128 MB initial heap, 320 MB maximum heap and a 32 MB page cache. Total JVM and index memory will be higher.

In zsh, set the password without saving it in shell history. Launch the agent from the same shell.

```sh
read -rs 'CIRO_NEO4J_PASSWORD?Local Neo4j password: '
export CIRO_NEO4J_PASSWORD
export CIRO_NEO4J_PORT=7474
.venv/bin/python -m agent factory --index --workspace ~/projects/demo
```

Run the index command once per workspace after upgrading, then repeat after edits. It creates a file constraint and workspace-specific vector and full-text indexes. The first refresh rebuilds entries from older index versions. Later refreshes compare file digests, replace changed entries, remove stale entries and update affected Python import links. An unchanged refresh leaves the links in place. A newly added module also picks up imports from unchanged files.

Neo4j stores paths, symbol names, digests, line numbers, imports and 512-dimensional hashed token vectors. It also stores normalized words from Python names, paths, docstrings, members and identifiers. These terms can include sensitive words. Only index trusted source directories. Filename filters cannot reliably exclude every secret. Python definitions and absolute imports are indexed alongside chunks for JS, TS, JSX, TSX, Rust, Go, Java and C/C++ source. Hidden paths, common output and dependency folders, symlinks and files above 256 KB are skipped.

Use a description such as `chain filters and evaluate database rows lazily` to explore an unfamiliar workspace. Ciro combines full-text ranking with existing name and hashed-vector results. It considers distinct words, enclosing definitions and incoming imports. No extra model runs. If the full-text index is unavailable, the existing search still works. Up to three candidates share the excerpt budget. Follow the strongest one with an exact symbol or a targeted `read_file` call.

For Python descriptions, Ciro keeps the strongest direct match first. It looks for imported names used by the leading results and can follow one explicit package re-export. It checks references against the local index and current files, then reranks the alternatives. Test files carry extra weight. These static references are clues and can miss dynamic imports or confuse shadowed names. This uses the existing full-text index with no extra setup. Exact identifiers bypass this step.

When the password is set, `knowledge` can return numbered excerpts within 2,800 characters at 4,096 tokens or up to 5,600 at 8,192 tokens. It tries to include the Python function and one directly called local or imported helper. Follow partial excerpts with `read_file`. Dynamic dispatch and indirect imports can require manual inspection. Changed file hashes invalidate hits until refreshed.

With reads set to `allow`, a source question or edit request with a recognizable code reference can trigger an initial lookup before the first model call. It goes through the ordinary permission and hook checks. The summary reports these automatic lookups in `context_lookups`. The model chooses subsequent tools and can still search or read source when the graph is unavailable. Unset the password to disable graph retrieval. See [the Django benchmark](TESTING.md#repeat-the-large-repository-benchmark) for a reproducible comparison.

For questions requesting citations, the initial lookup keeps the candidates for descriptions. An exact symbol gets the top match and its helper when available. For a complete implementation named in the question, the harness removes unrelated path hints. It keeps them for partial results and calls across files. If space permits, the harness repeats the question alongside observed line ranges, with guidance for following calls or checking outcomes. This costs no extra model call. When space runs low, older searches and directory listings give way to source evidence. The citation checker also recognizes references such as `lines 8–12 in example.py`.

For a Python module function, spare space can show real calls from the same module and up to six direct importers. Ciro prefers assertions and annotated assignments. These are static examples. Aliases can resolve, but ambiguous names, indirect calls and dynamic dispatch may be missed. The graph never runs examples.

Use `Class.method` to distinguish Python overrides from a parent implementation. Complete Python excerpts may include a note about the lines covered by an exception handler. If a module function has a handler and no helper resolves, the graph can show a short `test_<function>` example from a file that imports and calls it. This is a source excerpt. Lookup never runs the test. Check actual behavior separately when it matters.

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

### Run a local goal from the IDE
Open Run and Factory. Enter a goal, choose the execution mode and select Start goal. Change review is independent of autonomy. The trace lists observations and delegation as they happen. Pause takes effect before the next model call. Stop cancels pending actions, but an in-flight inference may finish first. The sidebar lists prior runs.

### MCP servers and Skills panels
The MCP Servers view (activity bar) lists every configured server with its transport, a state badge (connected, connecting, pending-confirm, error, disabled) and tool count. Confirm approves a stdio server's first launch, Retry reconnects a failed one, and the enable toggle writes the workspace config. The Skills view lists every installed skill with its source (builtin, global, workspace), description and body viewer; Pin loads a skill for the explicit provider chat path. Both panels update live while the IDE runs.

### Settings and themes
The Settings gear opens a searchable settings editor with User and Workspace tabs. Set chat overrides, limits and permissions there. API keys are write-only: the page shows only whether a key is set. The Workspace tab cannot change models, endpoints or keys, by design. Switch between Dark Modern and Light Modern from the command palette ("Color Theme").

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
- **Local inference fails** — Check `ollama list` for `qwen3:4b-instruct` and start Ollama on the default local port.
- **The shared budget runs out** — Inspect the trace and give the next goal a narrower scope.
