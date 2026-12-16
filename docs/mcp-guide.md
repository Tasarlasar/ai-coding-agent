# Ciro MCP Guide

This guide covers [explicit provider chat](USER_GUIDE.md#2-ask-the-cli-agent-to-do-a-task). The default local goal runner does not load these tools.

The agent speaks the Model Context Protocol (MCP): external tool servers
become first-class tools under the `mcp` permission category. Everything is
local — servers are launched by you, results are treated as untrusted data.

## Configuring a server

MCP servers live in the `mcp_servers` block of the global
(`~/.config/agent-cli/config.json`) or workspace
(`<workspace>/.agent/config.json`) config file. Workspace entries override
global ones by name, entirely.

```jsonc
{
  "mcp_servers": {
    "fetch": {
      "transport": "stdio",
      "command": ["npx", "-y", "@modelcontextprotocol/server-fetch"],
      "env": {"NODE_ENV": "${NODE_ENV}"},
      "connect_timeout_s": 30,
      "call_timeout_s": 30,
      "max_calls_per_minute": 60,
      "tool_allow": [],
      "tool_deny": []
    },
    "weather": {
      "transport": "http",
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {"Authorization": "${WEATHER_TOKEN}"},
      "enabled": true
    }
  }
}
```

Rules the loader enforces (bad entries are skipped with a warning):

- `command` is the FULL argument list, no shell. `command[0]` must be
  absolute or on `PATH`, or the server is disabled.
- Every other string value must be a `${VAR}` reference or a literal of at
  most 31 characters; `url` is validated as an http(s) URL instead.
- Long credential-like tokens in `command`/`cwd` are rejected.
- `tool_allow`/`tool_deny` hold RAW server-side tool names (`add`), while
  roles and prompts see the namespaced spelling (`mcp_test_add`).
- A `permission_category` key is rejected: every MCP tool is always
  category `mcp`.
- At most `mcp_max_servers` (default 20, validator 1-100) servers load.

## Security model

- **First-enable confirmation.** A stdio server you have not confirmed
  before asks once before its first launch (`MCP server 'fetch' will launch
  subprocess: npx ... Allow?`). Confirmations are stored in
  `<workspace>/.agent/state.json`. Headless factory runs never prompt:
  confirm once interactively (CLI or IDE panel) or pre-seed the state file.
- **Child environment.** The subprocess gets the SDK's sanitized default
  environment (PATH, HOME, ...) plus your `env` entries, minus any
  variable whose name looks like a secret (`AGENT_API_KEY` never leaks).
- **Result pipeline.** Only text parts of a result are extracted, then
  injection patterns are replaced with `[scrubbed]`, secrets are masked,
  and output is truncated to `output_limit_chars`.
- **Permissions.** `permissions.mcp` defaults to `ask`: every call
  prompts with `server: first-argument`. Answering *always* silences only
  that server (`mcp:<server>` session key). Factory headless runs
  deny-and-log unless you set `permissions.mcp: "allow"` explicitly.
- **Rate limits and caps.** `max_calls_per_minute` (0 = unlimited) per
  server; 50 tools per server and 100 MCP tools overall.

## Tool naming

A tool `add` on server `test` becomes `mcp_test_add` (both parts
sanitized; collisions get `_2`, `_3`, ... suffixes). Roles receive only
the names enumerated in their `mcp_tools` spec.

## Trying it locally

The repository ships a test server (`tests/mcp_test_server.py`, never
installed) with `add`, `echo`, `read_sandbox`, `bad_output`, `env_keys`,
`fail`, `slow` and `last_auth`:

```jsonc
{
  "mcp_servers": {
    "test": {
      "transport": "stdio",
      "command": [".venv/bin/python", "tests/mcp_test_server.py", "--mode", "stdio"],
      "env": {"SANDBOX_DIR": "${SBX_DIR}"}
    }
  }
}
```

Set `SBX_DIR` in your environment, start the CLI, confirm once, then ask
the agent to "call mcp_test_add with 40 and 2". `/mcp` in the REPL (or the
MCP Servers panel in the IDE) shows each server's transport, state, tool
count and last error; the panel also offers Confirm (first enable) and
Retry (reconnect) buttons and an enable toggle that writes the config.

## Architecture notes

- One `MCPClient` per server: a dedicated event loop on a daemon thread,
  a single supervisor task owning the transport context manager and the
  session, and a queue of operations bridged to synchronous callers.
  Disconnect always reaps the subprocess; a dropped connection reconnects
  once (2 s backoff, fresh discovery) before failing soft with
  "not reachable; try again".
- Streamable-HTTP is a second transport behind the same seam; headers ride
  on a pre-configured httpx client (`Authorization` from `${VAR}`).
- The official `mcp` SDK (>=2.3.0,<3) is the only new dependency.
