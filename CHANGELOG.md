# Ciro release history

## [0.2.0](https://github.com/Tasarlasar/ai-coding-agent/compare/75aef23...v0.2.0) · 16 December 2026

- Replaced the staged factory with a local, model-directed loop. Interactive and autonomous modes can delegate focused tasks to a coder, reviewer or explorer.
- Added a local Ollama adapter, dynamic generation limits, context compaction, citation checks and feedback from a user-selected test command.
- Added opt-in Neo4j search with incremental updates, Python symbol indexing, rank fusion, reference expansion and source digest checks.
- Updated the browser IDE, local goal history and review workflow. Added offline checks and separate Django and Aider Polyglot Python evaluation protocols.
- Named the agent **Ciro**. The GitHub URL, Python distribution `agent-cli`, import package `agent` and existing configuration directory stay the same.

### Upgrading

Reinstall the package to get the `ciro` command. The `agent` command still works. The existing index namespace stays in place. Refresh older workspaces once with `ciro factory --index --workspace PATH`. The new `CIRO_THINK`, `CIRO_NEO4J_PASSWORD` and `CIRO_NEO4J_PORT` variables take precedence over their `AIVAR_` equivalents, even when empty.

Use `ciro factory --help` for the current options. The old stage commands and checkpoint workflow are retired. Historical reports and the earlier implementation remain on the [archive branch](https://github.com/Tasarlasar/ai-coding-agent/tree/archive/pre-agentic-factory-20261214). See the [project record](docs/CIRO.md) for remaining work and benchmark caveats.
