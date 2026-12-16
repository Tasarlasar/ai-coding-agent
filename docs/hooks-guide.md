# Ciro Hooks Guide

Hooks are your automation points: local commands or prompt snippets that
run when the agent acts. They are fail-safe by design — a broken guard
stops the action, a broken observer never does.

## Configuring

Two files merge: `~/.config/agent-cli/hooks.json` (global) then
`<workspace>/.agent/hooks.json` (workspace); the combined list is
stable-sorted by `priority` (ties: global first). Bad entries are skipped
with warnings.

```jsonc
{
  "version": 1,
  "hooks": [
    {"id": "block-shell", "event": "pre_tool_use", "match": "^run_shell$",
     "action": "shell", "command": ["/path/to/guard.sh"],
     "timeout_s": 10, "env": {"MY_VAR": "${MY_VAR}"}, "priority": 0},
    {"id": "style", "event": "post_tool_use", "action": "prompt",
     "snippet": "Prefer explicit imports.", "priority": 1}
  ]
}
```

- `match` is a regex on the tool name (or the factory stage name); empty
  matches everything. For events without a name (`session_start`,
  `task_start`, `task_end`, `on_permission_decision`, `on_error`) it is
  ignored.
- `action: "shell"` runs `command` (list, no shell, `command[0]` must be
  resolvable) with the JSON payload on stdin. `action: "prompt"` injects
  `snippet` as a user message; a `command` alongside it has its stdout
  prepended.
- The payload carries the session id, event, tool/stage, 200-character
  scrubbed argument and result previews, and the workspace path.

## Events and failure policy

| Event | Fires | Policy |
|---|---|---|
| `pre_tool_use` | before the permission gate | fail-closed |
| `pre_factory_stage` | before each factory stage | fail-closed |
| `post_tool_use` | after a tool ran | fail-open |
| `post_factory_stage` | after each factory stage | fail-open |
| `session_start` | CLI/IDE session setup | fail-open |
| `task_start` / `task_end` | around every task | fail-open |
| `on_permission_decision` | right after the gate decides | fail-open |
| `on_error` | provider or internal errors | fail-open |

A `pre_*` shell hook exits:

- `0` with `{"decision": "ask"}` on stdout → the user is prompted even
  under allow mode (`force_ask`);
- `0` otherwise → allow;
- `2` → the action is blocked; stderr (≤200 chars) is returned to the
  model as `ERROR: blocked by hook '<id>': ...`;
- any other exit, or a timeout → fail-closed block. A blocked factory
  stage is reported as `blocked_by_hook` in the run summary.

Post hooks queue their stdout (or snippet) as a `[hook]` user message
injected right after the tool result, capped at 2000 characters.

## Guarantees

- Hook subprocesses run `shell=False` in a new session; the group is
  SIGKILLed on timeout. Secrets are stripped from their environment.
- No hook fires while a config writer runs (the `_writing_config` flag).
- The 15 s budget of one `pre_*` fire is a *start* deadline: hooks that
  would start after it are skipped with a warning, but a hook that is
  already running keeps its own `timeout_s` (validated up to 300 s) —
  one slow hook can hold the gate for minutes. Keep `timeout_s` low on
  critical guards.
- **Budget-skip is allow in a fail-closed path.** When a guard is
  skipped because the 15 s deadline passed, the action proceeds as if
  the hook had allowed it. A lower-priority blocking guard can
  therefore be silently bypassed when higher-priority hooks consume
  the budget. If that matters for your setup, give the critical guard
  the highest priority (hooks run in priority order) and a low
  `timeout_s`.
- Hooks are reentrancy-guarded (depth 1).

## Observing

The IDE publishes a `hook_invoked` WebSocket event per hook
(`{event, hook_id, target, decision, duration_ms}`) rendered in the
Activity view with allow/block/error badges; `GET /api/hooks` lists the
configuration. The CLI fires `session_start` once after workspace
selection.
