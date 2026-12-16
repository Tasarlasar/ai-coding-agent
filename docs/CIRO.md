# Ciro project record

**Release baseline · v0.2.0 · 16 December 2026**

This is the maintained record of product decisions, evidence and outstanding work. Update the relevant row when behavior changes, link its test and record any new measurement in [Testing Ciro](TESTING.md). The code and reproducible results take precedence over proposals. The older reports, slides, diagrams and demo scripts describe earlier designs.

## Decisions

Ciro is a practical local coding agent first. The longer-term goal is a research platform where changes to the harness can be compared with fixed model weights. Keep the live demo usable on an 8 GB M1 MacBook Air. A Windows machine with 16 GB RAM and 4 GB VRAM is a secondary benchmark target. Automatic hardware profiling remains open.

Use Qwen3 4B Instruct Q4 through Ollama, with a single loaded model serving multiple roles. A heavier Q8 trial increased memory pressure and still missed a date-handling distinction. The optional 8-bit **KV cache** setting is independent of weight precision. Native thinking uses a different checkpoint. Additional tiny models for classification, context gathering or embeddings remain experiments until their benefit justifies the memory and latency.

The agent chooses what to do next from the goal and observations. Interactive and autonomous modes share permission checks. Any future planner, evaluator, spec or skill should help with a particular task without imposing mandatory SDLC stages. The [archived implementation](https://github.com/Tasarlasar/ai-coding-agent/tree/archive/pre-agentic-factory-20261214) preserves the old workflow.

## What runs today

| Area | Shipped behavior | Evidence |
| --- | --- | --- |
| Orchestration | Direct answers or isolated explorer, coder and reviewer conversations. Shared call limit, role-specific permissions, repetitive-call detection, one autonomous reconsideration. | [Runner](../agent/factory/runner.py) · [tests](../tests/test_factory_agentic.py) |
| Inference | Local Q4, optional thinking, up to 8,192 tokens, generation from remaining space, per-call usage and rejection of incomplete tool calls. | [Ollama adapter](../agent/providers/ollama.py) · [tests](../tests/test_local_knowledge.py) |
| Context | Seeded lookup for recognizable questions, numbered excerpts, callers and test examples, duplicate removal, priority for checks and edits, citation range validation. | [Memory](../agent/factory/memory.py) · [tests](../tests/test_factory_agentic.py) |
| Search | Explicit incremental Neo4j sync per workspace, Python definitions and import links, chunks for other languages, hashed vectors, full-text search, reciprocal rank fusion and bounded reference expansion. Changed digests invalidate results. | [Graph](../agent/factory/knowledge.py) · [Django protocol](TESTING.md#repeat-the-large-repository-benchmark) |
| Editing | Supplied starter source counts as inspection. Localized edits, full-file writes, Python warnings, missing-edit detection, optional checks after edits and repairs. | [Tools](../agent/tools.py) · [loop](../agent/loop.py) · [tests](../tests/test_tools.py) |
| Interfaces | CLI, browser IDE, activity, change review and local run summaries. Hooks operate in local runs. Optional provider chat includes MCP and five built-in skills. | [User guide](USER_GUIDE.md) · [IDE bridge](../agent/ide/factory_bridge.py) |

## Evidence and limits

- **Coding.** In the original two-call Python exercise run, 8/34 files changed and 60/584 tests passed. Replaying eight failed edits with feedback raised this to 62, then 64 with a larger window and changed cache. No full exercise passed in those repair trials. A separate two-call first-submission run with starter source available changed 32 files and passed 238/584 tests, solving Affine Cipher and List Ops. The timeout counted as a failure. Window, cache and instructions also changed. These are historical local runs, separate from the current ten-call benchmark default and from the multilingual leaderboard.
- **Search.** On 2,860 Django files the original 15 descriptions moved from 0 to 5 to 8 top-three definition hits. Another 15 moved from 8 to 10 after reranking. Across both sets, the final pool contained 30/30 targets, top three contained 18/30 and first place stayed at 8/30. Exact names scored 30/30 in the top three. Median description latency increased from 85–114 to 177–210 ms. No Qwen calls were used. See [paired measurements](TESTING.md#reference-expansion-and-reranking-16-december-2026).
- **Experiments left off by default.** A budget reminder did not solve the coding failures. A 45 MB MiniLM trial on 8,876 top-level definitions scored 3/15. Fusion with the previous hybrid search changed winners but held at 5/15. A larger candidate set alone can improve recall. Measure what reaches the model.
- **Open question.** A correct source excerpt did not guarantee that Qwen distinguished malformed and impossible dates. Track behavior, citations, successful edits and test outcomes separately. No comparison with a larger assistant or a human developer has been established.

## Engineering backlog

Rows are priorities for development, never an execution order imposed on Ciro. **Partial** means a related mechanism exists. **Proposed** means the capability still needs implementation and evaluation.

| Priority | State | Next change and acceptance test |
| --- | --- | --- |
| 1 · Contracts and reasoning | Partial | Extract types, return values, exceptions, state and edge cases from visible signatures, docs and real call sites. Permit small verification experiments through approved tools. Measure wrong-contract failures on unseen examples. Keep hidden evaluator tests isolated. |
| 2 · Budgets and repair | Partial | Adjust call budgets to complexity and progress within a hard cap. Try more than one repair, compare regressions and preserve the best verified result. Compare fixed and adaptive budgets with equal maximum cost. |
| 3 · Evaluation and planning | Partial | Let the agent decompose larger goals, replan after failures and hand off structured objectives, evidence and unresolved items. Use a fresh reviewer with explicit acceptance criteria. Score missed defects and false approvals. |
| 4 · Applying changes | Partial | Compare concise patches with exact replacement, recover from stale anchors, validate edits before application and preserve unrelated code. Measure syntax errors, failed application and regressions. |
| 5 · Tools, MCP, skills and hooks | Partial | Route tools by current need. Bring lazy discovery, compact schemas, filtered responses and role-specific skill loading into the local runner. Compare pre-edit validation, post-edit diagnostics and lint, type and test feedback. Preserve permission gates. Measure prompt size and tool errors. |
| 6 · Context quality | Partial | Decompose or rewrite weak queries, assess missing evidence, reveal more source progressively and adapt to prior failures. Compare observation masking and learned pruning with the existing compactor. Measure useful evidence per token. |
| 7 · Graph accuracy | Partial | Build symbol-level call edges, execution traces, change impact, test links, a ranked repository map and cross-language definitions. Evaluate live refresh, stale aliases, first-result reranking and semantic retrieval. Compare at equal candidate counts on a second repository. |
| 8 · Continuity | Proposed | Add scoped project memory, resumable task state, shared handoffs and validated decisions with source, revision and expiry. Test invalidation after edits, branch changes and deleted files. |
| 9 · Research and scaling | Partial | Automate paired harness variants, classify failures, retrieve successful trajectories, tune prompts and tools, and evaluate hardware-aware budgets and tiny-model routing. Track regressions, memory, time and diminishing returns. Keep the practical local path usable without research services. |

**Next comparison.** Freeze fresh repository tasks. Compare Qwen with retrieval off and on using the same model digest, seed, cache, permissions and budgets. Score verified behavior and edits alongside time, tokens and peak memory. Then isolate contract extraction and extra repair calls. Retire evaluation questions from the held-out pool once they guide tuning.

## Source register

These are design references. None of their published results are Ciro measurements.

- [Claude Code execution loop](https://code.claude.com/docs/en/how-claude-code-works), [AI-native SDLC playbook](https://claude.com/resources/articles/the-ai-native-sdlc-playbook) and [Kiro specs](https://kiro.dev/docs/specs/) inform flexible task selection and optional planning.
- [Anthropic harness design](https://www.anthropic.com/research/harness-design-long-running-apps) informs independent evaluation and handoffs. [Same Model, Different Harness](https://huggingface.co/papers/2608.26218) is the candidate Hugging Face reference for fixed-weight comparisons. The originally intended paper remains unconfirmed.
- [GitNexus query implementation](https://github.com/abhigyanpatwari/GitNexus/blob/main/gitnexus/src/mcp/tools.ts), [Aider repository maps](https://aider.chat/docs/repomap.html) and [context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) inform retrieval, ranking and compaction.
- [Aider edit formats](https://aider.chat/docs/more/edit-formats.html), [advanced tool use](https://www.anthropic.com/engineering/advanced-tool-use) and [Kiro hooks](https://kiro.dev/docs/hooks/) inform the edit, tool discovery and validation backlog.
- [Pinned Polyglot Python exercises](https://github.com/Aider-AI/polyglot-benchmark/tree/7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f/python/exercises/practice), [Django 5.2.3](https://github.com/django/django/tree/5.2.3) and [Ollama settings](https://docs.ollama.com/faq) underpin the local protocols.
- **Unverified leads.** The contents of the [first reel](https://www.instagram.com/reel/Dgvvi5Txj8U/), [post](https://www.instagram.com/p/Dg5J4wUke5k/) and [second reel](https://www.instagram.com/reel/DgBT5zFBLag/) were unavailable. No technique or repository is attributed to them.
