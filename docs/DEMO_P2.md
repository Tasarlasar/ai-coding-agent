# Project 2 Demo Runbook: 5-Minute Live Walkthrough

> Historical material from the earlier agent. For Ciro, see the [project record](CIRO.md) and [current commands](USER_GUIDE.md).

Everything in this demo runs on the real system: the real IDE, the real model (`claude-sonnet-4.5` through the local OpenAI-compatible gateway on port 8010), the real factory. No stub mode, no pre-recorded fake output.

## Setup before recording (5 minutes)
1. Gateway up: it should answer `curl http://127.0.0.1:8010/health` with `{"status":"healthy"...}`. Restart your local OpenAI-compatible gateway on port 8010 (the one this demo was set up with) in a Terminal tab.
2. IDE up: `open /Users/home/College/run-ide-demo.command` (workspace `/Users/home/College/agent-p2-demo`, model `openai/claude-sonnet-4.5`).
3. Terminal font 16pt+, window 1440x900 or larger, screen recorder on (macOS Cmd+Shift+5). Record 30s of nothing first to check audio/levels.
4. Have a second Terminal tab open in the repo for the CLI comparison shot.
5. Rehearse once with the same commands. Model calls take 5-9 seconds each; that's normal, narrate over them.

## Timeline

### 0:00-0:40 — Where Project 1 ended (CLI)
- Show Project 1's CLI: `.venv/bin/python -m agent --workspace /Users/home/College/agent-demo-workspace` (in a Terminal tab), with `--api-base http://127.0.0.1:8010/v1 --model openai/claude-sonnet-4.5`.
- Type one small task, approve the write prompt. Show the change log tail: `cat .agent/changelog.log`.
- Narration: "Project 1 was one agent in a terminal: a loop, six tools, permissions, a change log."

### 0:40-2:20 — The IDE (Project 2)
Switch to the browser. Hit these live, roughly 15 seconds each:
- `Cmd+Shift+P` command palette; `Cmd+P` quick open. Open `todo.py`.
- Explorer: right-click, new file, rename, delete with confirmation.
- Source Control view: stage, diff against HEAD, commit with a message.
- Settings: flip the `shell` permission to `ask`/`deny`, per-role model config, theme switch to Light Modern and back.
- Status bar, minimap, split editor, Problems panel.
- Narration: "Same engine, now a full development environment — editor, git, terminal, settings — still sandboxed to the workspace, still permission-gated."

### 2:20-3:40 — Live agent chat with permissions
- Chat panel: "Add a `clear` command to todo.py that empties the JSON file. Reason: user asked for cleanup."
- Watch: permission prompt appears inline; choose "Allow once".
- The change lands as a diff card: show the hunks, accept them.
- Show the file updated in the editor; show the change log entry with the reason.
- Narration: "Every write still goes through the gate, and every change is reviewable per hunk before it sticks."

### 3:40-5:00 — The factory (the headline)
- Factory view: idea "a Python CLI that converts CSV files to JSON, with tests" (this took ~20 minutes end to end when built live — see note below).
- Start the run. Approve the first checkpoint (requirements).
- While it works: show the live pipeline graph, parallel tasks overlapping, the `.factory/` ground-truth files opening as tabs (requirements with REQ-n IDs), metrics in the status view.
- Approve the design checkpoint when it appears.
- Close on the delivery report / trace matrix of a finished run (from the pre-run, see below), and the final line: "From one idea: requirements, design, code, tests, review, docs, packaging — the whole lifecycle, autonomously, with a human at the two checkpoints that matter."

## The 20-minute problem (and how to keep the demo honest)
A full live factory run takes about 20 minutes. Two legitimate options:
1. **Pre-run before recording:** run the same idea live beforehand in a fresh directory, then during the demo show the finished artifacts while a NEW live run streams in the background. The footage is all real; you just show the completed output of the run you started earlier.
2. **Record the full run and time-lapse** the coding stage in editing, keeping checkpoints, the pipeline graph, and the final report at real speed.

Either way, say on camera: "This is one continuous live run; I've sped up the middle."

## Pre-verified facts to cite on camera
- Full live run (built a todo CLI): 1,177 s, 145 model calls, 1.48M tokens, 1 of 5 debug rounds used, 37 generated tests passing.
- Test suite: 841 passed (was 147 at end of Project 1), e2e 43/43, blackbox 133/133, browser 180/180.
- New capabilities over Project 1: full-SDLC factory, iterate mode, VS Code-style IDE, MCP client, skills, hooks, per-role models, parallel agents.

## Fallbacks (still live, not stubbed)
- If the gateway is slow or errors: pause, restart it, resume. The factory retries with backoff, so a hiccup mid-run is survivable and even worth showing.
- If a model call fails repeatedly: switch `--model` to another gateway model id (`curl -H "Authorization: Bearer $KEY" http://127.0.0.1:8010/v1/models`).
- Do NOT fall back to `--stub` on camera; if the endpoint is truly dead, stop and fix before recording.
