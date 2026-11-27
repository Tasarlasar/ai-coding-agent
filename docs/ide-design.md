# IDE design (Project 2)

## Decision
A local web app: `python -m agent ide --workspace DIR` starts an aiohttp server on `127.0.0.1` and opens the browser. Python code (agent loop, factory, permission gate, config, change log) runs in the same process. WebSocket carries live events and commands; REST carries files and settings.

| Option | For | Against | Verdict |
|---|---|---|---|
| Local web app | Reuses the Python code, one command, testable with HTTP/WS clients, offline with vendored assets | Browser tab, needs token/Origin/CSP care, PTY is POSIX only | chosen |
| Electron / Tauri | native window | extra toolchain, Python sidecar and IPC, packaging | rejected |
| VS Code extension | best editor | needs VS Code, not self-contained, hard to test | rejected |
| TUI | stays in terminal | no editor, graph or diff UI | rejected |

## Modules (`agent/ide/`)
`security.py` (Host/Origin/auth middlewares, token bucket), `app.py` (server and lifecycle), `api.py` (routes, service container), `files.py`, `hunks.py` (pure diff logic), `changes.py` (before/after records for chat writes), `watcher.py`, `hub.py` (WebSocket), `chat.py` (chat session, permission broker), `factory_bridge.py` (hosts `FactoryRunner`), `settings_api.py`, `activity.py`, `runs.py`, `terminal.py`. Frontend: `static/` with plain ES modules, `vendor/` for Monaco 0.52.2, xterm 5.5.0 and addon-fit 0.10.0 (see `static/vendor/VERSIONS.md`).

## HTTP API
All routes need the cookie. Errors are `{"error": code, "message": line}`.
`GET /api/workspace`, `GET /api/tree?path&hidden`, `GET|PUT /api/file`, `POST /api/fs/create|rename`, `DELETE /api/fs?path`, `GET /api/changes[/id]`, `POST /api/changes/id/hunks`, `GET|PUT /api/settings`, `POST /api/settings/api_key|honor_loosening`, `GET /api/factory/runs[/id[/artifact?name]]`, `GET /api/activity?role&run&limit`, `GET /api/usage`.

## WebSocket
`/ws` frames: server `{v, kind: event|snapshot|ack|error}`; client `{id, type, data}` with types `hello, chat.send, chat.stop, permission.answer, factory.start, factory.resume, factory.stop, checkpoint.resolve, fs.watch, ping`. Events reuse the factory `FactoryEvent` shape (`chat-<n>` run ids for chat, `ide` for permission, file and terminal events). Each connection has a 2000-event queue; overflow closes with 1013 and the client resyncs with a snapshot. `/ws/terminal` carries PTY input and output (`i`, `r`, `o`, `x`).

## Behavior notes
- Permissions: the gate's `confirm` blocks the agent thread until the browser answers allow once / always / deny, a timeout (120 s) or a disconnect denies.
- One chat task or factory run at a time (`busy` otherwise).
- Hunk review applies to chat writes. Factory writes are logged in the activity viewer; the factory runner has no write hook for hunk capture (a possible extension).
- Finished runs are shown from `status.md` and `summary.json`, so the graph survives a restart.

## Verification status
Unit and integration tests: `tests/test_ide_*.py` (server on a random port, no network, no live model). Browser: `scripts/ui_check.py` drives headless Chromium through Playwright and checks editor tokens, palette and quick open, theme toggle, terminal output, chat with permission dialog, hunk reject, factory run with checkpoints, pipeline graph, settings scope, activity table, no CSP violations and only 127.0.0.1 requests. Screenshots are in `docs/images/`. Not verified: other browsers (Firefox, Safari), Windows (no terminal), a live model endpoint.
