# Ciro

Ciro is a local coding agent for working in a real repository. Ask it to trace a bug, edit the implementation and check the result. Run it in the terminal or open its browser IDE to inspect tool calls and review individual changes.

**[Project record and engineering roadmap](docs/CIRO.md)** · [User guide](docs/USER_GUIDE.md) · [Benchmarks](docs/TESTING.md) · [Release notes](CHANGELOG.md)

## Get started

Use Python 3.10 or newer and [Ollama](https://ollama.com/). These examples use a POSIX shell. Run them from the repository root with Ollama running locally.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
ollama pull qwen3:4b-instruct
ciro factory "Trace how a tool gets permission to edit a file. Cite the code." --workspace . --mode interactive
```

For an interactive terminal session run `ciro --workspace .`. For the IDE run `ciro ide --workspace .`. The original `agent` command and `python -m agent` also work. Select a trusted workspace. File tools check workspace boundaries. Approved commands and configured hooks run with your OS privileges.

## How Ciro works

- **One model, several roles.** The primary agent can solve a task directly or delegate to an explorer, coder or reviewer. Roles have separate conversations and share a model call budget.
- **Context selected for the task.** Optional local Neo4j search combines identifiers, full-text search, hashed vectors and Python references. Exact symbols get implementation excerpts. Descriptions get up to three alternatives. [Enable search](docs/USER_GUIDE.md#4-enable-local-graph-retrieval).
- **Execution feedback.** Supply a trusted test command with `--check-command`. Ciro can inspect failures, repair the edit and run the check again. A changed file alone does not establish correctness.
- **Local by default.** The main target is Qwen3 4B Instruct Q4 on an 8 GB M1 MacBook Air. See the [memory settings](docs/USER_GUIDE.md#1-install-and-check-that-it-works) for the local server. An explicit alternate provider can send context outside your machine.

## What the measurements show

On 30 descriptions of Django definitions, the current search returned the right definition in its first three excerpts 18 times. Exact-name queries scored 30/30. On an earlier, separate Aider Polyglot Python run, the agent solved 2 of 34 exercises on its first submission. These are different tasks. The retrieval results do not establish a coding improvement.

See [Testing Ciro](docs/TESTING.md) for the commands, limitations and offline checks. The [earlier staged factory](https://github.com/Tasarlasar/ai-coding-agent/tree/archive/pre-agentic-factory-20261214) remains available for historical comparison.

[MIT license](LICENSE)
