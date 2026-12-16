# IDE design (Project 2)

> Historical material from the earlier agent. For Ciro, see the [project record](CIRO.md) and [current commands](USER_GUIDE.md).
## Decision
A local web app: `python -m agent ide --workspace DIR` starts an aiohttp server on `127.0.0.1` and opens the browser. Python code (agent loop, factory, permission gate, config, change log) runs in the same process. WebSocket carries live events and commands; REST carries files, git and settings.
| Option | For | Against | Verdict |
|---|---|---|---|
| Local web app | Reuses the Python code, one command, testable with HTTP/WS clients, offline with vendored assets | Browser tab, needs token/Origin/CSP care, PTY is POSIX only | chosen |
| Electron / Tauri | native window | extra toolchain, Python sidecar and IPC, packaging | rejected |
| VS Code extension | best editor | needs VS Code, not self-contained, hard to test | rejected |
| TUI | stays in terminal | no editor, graph or diff UI | rejected |
## Layout and features
The window follows VS Code: title bar, activity bar (Explorer, Search, Source Control, Run and Factory, Agent Chat, Activity; Settings gear at the bottom), side bar, editor area with groups, bottom panel (Terminal, Problems, Output, Changes, Factory) and a status bar. Sashes resize the side bar, panel and editor groups, and sizes are saved per workspace. Agent Chat sits in the right side bar and is toggled from the title bar or `Ctrl/Cmd+L`.
| Area | What it does |
|---|---|
| Explorer | file-type icons, inline new file or folder, F2 rename, drag and drop move, delete confirmation, keyboard navigation, expand state saved, 2 s polling through `GET /api/fs/changed` |
| Editor | one Monaco instance per group (up to 6), models shared per path, preview (italic) and pinned tabs, dirty dot, drag to reorder, breadcrumbs, status bar items (position, indentation, EOL, language) |
| Quick input | one overlay: file quick open, `>` commands, `:` line, `@` symbols, `#` text search. Fuzzy matcher with highlight. Command registry with recent list. Chords such as `Ctrl/Cmd+K Z` |
| Search | find in files over `GET /api/search` |
| Source Control | real git through `agent/ide/git.py`: status, diff against HEAD or index, stage, unstage, commit, discard (confirmed client and server side). No network operations |
| Problems | Monaco language services (json, css, html, typescript) and `POST /api/check/python` (ast only) |
| Chat | collapsed "Worked for N steps" group, tool cards, inline permission cards, per-hunk and whole-file Accept/Reject, `#` file chips, model picker, Stop |
| Factory | idea box, stack, concurrency and debug-round controls, Start, Stop, Resume, Iterate, live pipeline graph, stage tree, checkpoint banner, debug-round pill, metrics, artifacts as read-only tabs with ID links |
| Settings | VS Code style editor with search, User and Workspace tabs, per-role models and token budgets, modified markers, Reset Setting, read-only masked JSON |
| Themes | Dark Modern and Light Modern as CSS tokens, synchronised with Monaco and xterm.js |
## Modules (`agent/ide/`)
`security.py` (Host/Origin/auth middlewares, throttling), `app.py` (server and lifecycle), `api.py` (routes, service container), `files.py`, `git.py`, `search.py`, `hunks.py` (pure diff logic), `changes.py` (before/after records for writes), `watcher.py`, `hub.py` (WebSocket), `chat.py` and `chatctx.py` (chat session, permission broker, `#` context), `factory_bridge.py` (hosts `FactoryRunner`), `settings_api.py`, `activity.py`, `runs.py`, `terminal.py`.
Frontend (`static/`): plain ES modules, no build step. `js/lib/` and `js/services/` hold pure logic (tabs, fuzzy matching, keys, settings model, chat logic, commands, file watching) that the node tests exercise without a DOM. `js/shell/` is the frame (layout, activity bar, panel, status bar, quick input, menus, toasts, themes, persistence). `js/views/` and `js/panels/` hold the side bar views and bottom panels. Older flat modules (`editor.js`, `explorer.js`, `chat.js`, `factory.js`, `settings.js`, `terminal.js`) remain at the top level. `vendor/` holds Monaco 0.52.2, xterm.js 5.5.0 and addon-fit 0.10.0 (see `static/vendor/VERSIONS.md` and `scripts/vendor_assets.py`).
## HTTP API
All routes need the cookie. Errors are `{"error": code, "message": line}`.
- Workspace and files: `GET /api/workspace`, `GET /api/tree?path&hidden`, `GET|PUT /api/file`, `POST /api/fs/create|rename`, `DELETE /api/fs?path`, `GET /api/fs/changed`, `GET /api/files/list`, `GET /api/search`.
- Git and checks: `GET /api/git/status|branch|diff`, `POST /api/git/stage|unstage|commit|discard`, `POST /api/check/python`.
- Agent changes: `GET /api/changes[/id]`, `POST /api/changes/id/hunks`, `POST /api/changes/accept_all`.
- Settings and models: `GET|PUT|DELETE /api/settings`, `GET /api/settings/raw`, `POST /api/settings/api_key|honor_loosening`, `GET /api/models`, `GET /api/usage`.
- Factory and activity: `GET /api/factory/runs[/id[/artifact?name]]`, `GET /api/activity?role&run&limit`.
## WebSocket
`/ws` frames: server `{v, kind: event|snapshot|ack|error}`; client `{id, type, data}` with types `hello, chat.send, chat.stop, chat.reset, permission.answer, factory.start, factory.resume, factory.stop, checkpoint.resolve, fs.watch, ping`. `factory.start` accepts `stack`, `iterate_of` and `change_request`, validated on the server. Events reuse the factory `FactoryEvent` shape (`chat-<n>` run ids for chat, `ide` for permission, file and terminal events). Each connection has a 2000-event queue; overflow closes with 1013 and the client resyncs with a snapshot. `/ws/terminal` carries PTY input and output (`i`, `r`, `o`, `x`).
## Behavior notes
- Permissions: the gate's `confirm` blocks the agent thread until the browser answers allow once / always / deny, a timeout (120 s) or a disconnect denies.
- One chat task or factory run at a time (`busy` otherwise).
- Hunk review applies to chat and factory writes. It is after the fact: the file is already written, and Reject restores the previous content on disk. The review-mode selector is real: `supervised` keeps a change pending until you accept it, `auto` accepts silently. Records live in memory (200 records) and are lost on restart.
- Finished runs are shown from `status.md` and `summary.json`, so the graph survives a restart. For a live run after a reconnect the graph comes from the last `graph_updated` event.
- Startup takes several seconds on a cold machine (LiteLLM import) before the link is printed.
## Verification status
Unit and integration tests: `tests/test_ide_*.py` (server on a random port, no network, no live model) and 74 node tests for the pure frontend modules. Browser: `scripts/ui_check.py` drives headless Chromium through Playwright and makes 180 checks (editor tokens, palette, quick open, tabs and groups, explorer operations, theme toggle, terminal output, chat with permission dialog, hunk accept and reject, factory run with checkpoints, graph, settings scope and clearing, SCM, Problems, activity, no CSP violations, only 127.0.0.1 requests) and rewrites the screenshots in `docs/images/`. Not verified: Firefox, Safari, Windows (the terminal needs a POSIX PTY), a live model driving the IDE (the one live factory run used the CLI), and the vendored language services beyond what ui_check exercises. See `docs/TESTING.md`.
