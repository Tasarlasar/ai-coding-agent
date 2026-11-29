# Security notes

This is a local, single-user tool. The limits below are known and accepted.

- **The shell tool is not a sandbox.** `run_shell` runs a command with your user's rights. The working directory is the workspace, but the command can read or write anywhere you can. Use `ask` (the default) or `deny` for the `shell` category in directories you do not trust.
- **Environment filtering is by name only.** The child process does not receive variables whose names look secret (`*_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `AGENT_API_KEY`, and similar). A key stored under an unusual name still reaches the child. Names such as `SSH_KEY` are stripped too, which can break commands that need them.
- **The `.agent/` guard only prevents accidents.** `write_file` and `edit_file` refuse paths under `<workspace>/.agent/` (case-insensitive on macOS and Windows). A shell command can still change that directory.
- **Path checks are check-then-use.** File tools resolve symlinks and reject paths outside the workspace before any I/O. A symlink swapped between the check and the use is not defended against.
- **Scrubbing is exact-match.** Provider errors shown to you never include the provider's message text. Scrubbing removes known key values, but a provider that echoes only a masked fragment of a key (for example `sk-abc***`) is not matched.
- **Workspace config is untrusted.** A cloned repository can contain `.agent/config.json`. It cannot set `model`, `api_base` or `api_key` (these are global only, so your key cannot be redirected to another host). It can loosen permissions, so the CLI asks once per workspace per session before honoring a looser setting than your global one. The answer is not stored.
- **Credentials** are stored in `credentials.json` in the global config directory with mode 0600. The CLI warns if the mode is wider. `AGENT_API_KEY` or a provider variable such as `OPENAI_API_KEY` avoid the file.
- **Change log.** The log holds relative paths and short reasons for write and edit calls. Shell command text is never written to it.
## Factory (Project 2)
- **Role scopes are enforced for file tools only.** `write_file` and `edit_file` are checked against the role's path scope in code, and a user `deny` still wins. `run_shell` cannot be scoped. Instead, the runner hashes the workspace at the start and end of each stage window and fails the stage when a file changed outside every active role's scope. This is detective: the write has already happened, it cannot attribute the write to one parallel agent, and files created by the test command (build output, caches) only produce a warning.
- **Ground-truth files are protected by ownership and a hash audit.** Each run artifact has one owner role, writes are atomic, and the runtime records the hash of every file it writes. A shell command that edits `spec.md` is detected at the end of the stage, so another agent may have read the altered text before then. `changes/*.log` and `.agent/` are not covered.
- **Reads are not scoped.** The slice of ground truth limits what an agent is given, not what it may read.
- **Workspace factory config is untrusted.** `.agent/factory.json` cannot set models, endpoints, key variable names, stages, test commands or scopes, and cannot turn a checkpoint off. Per-role `api_key_env` holds a variable name only, and the global key is never sent to a role whose `api_base` differs.
- **The test command comes from a model.** It must match an allow-list of prefixes (`pytest`, `python -m pytest`, `python -m unittest`, `npm test`) and contain no shell metacharacters, otherwise the default is used. It still runs through `run_shell` and the permission gate.
- **Cancellation is cooperative.** A model call that is already running finishes first (up to the 120 s LiteLLM timeout). A second Ctrl-C exits at once and may leave a run half written, which `--resume` can continue.
- **No secrets in artifacts.** Event text, reports and `.factory/` files are scrubbed with the same exact-match rules as Project 1.


## IDE (Project 2)
- The server binds 127.0.0.1 only. Every request needs the session cookie obtained with a random launch token (256 bits, constant-time compare, reusable for 30 s from the first peer, then spent). Repeated failures return 429.
- `Host` must be `127.0.0.1:<port>` or `localhost:<port>` (DNS rebinding). Non-GET requests and WebSocket upgrades need a matching `Origin`; `Sec-Fetch-Site: cross-site` is refused.
- CSP: scripts only from the same origin, no `unsafe-eval`, no inline scripts; `style-src` allows inline styles because Monaco and xterm.js inject them. Agent and artifact text is rendered with `textContent` or an escaping Markdown renderer.
- File API paths use `Workspace.resolve`; `.agent/` and `.factory/` are read-only from the explorer. Deleting a symlink never deletes its target.
- API keys are write-only: `GET /api/settings` returns only whether a key exists. Workspace scope cannot save `model`, `api_base` or keys.
- The terminal is an interactive shell. It only opens after the user asks and follows the `shell` permission, but commands typed in it are outside the agent's tool sandbox. Its environment has secret-looking variables removed.
- Limits: the permission broker denies on timeout (120 s) or when the browser disconnects. Change records for hunk review live in memory (200 records) and are lost on restart. Factory writes are not captured as hunks (only chat writes); they appear in the activity viewer.

## CSP `style-src 'unsafe-inline'` evaluation
Removing `'unsafe-inline'` was tested with `scripts/ui_check.py` in headless Chromium. Both `style-src 'self'` and the split policy `style-src-elem 'self' 'unsafe-inline'; style-src-attr 'none'` caused "Applying inline style violates ... Content Security Policy" errors from the vendored Monaco and xterm.js, which inject `<style>` elements and style attributes at runtime and do not accept a nonce. The policy therefore keeps `'unsafe-inline'` for styles. The project's own code uses CSSOM (`el.style.cssText` in `dom.js`), so it does not need it. The remaining risk is CSS injection only: `script-src 'self'` has no `unsafe-inline` or `unsafe-eval`, and `default-src 'none'` stays.
