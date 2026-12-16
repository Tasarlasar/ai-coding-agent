# Testing Ciro

Use a disposable workspace for model-driven tests. Review the actions and the actual files. A plain-text answer, a successful shell command or a high token count cannot establish that a goal was met.

## Offline checks

Run the commands from the repository root in sequence. The model and Neo4j are replaced with scripted responses or HTTP transports. Packaging tests may download build tools. The browser check installs Playwright and Chromium under a temporary environment if needed.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python scripts/e2e_check.py
.venv/bin/python scripts/e2e_msh_check.py
.venv/bin/python scripts/blackbox_factory.py
IDE_JS=agent/ide/static/js node --test tests/js/*.test.mjs
CIRO_UI_IMAGES="$(mktemp -d)" .venv/bin/python scripts/ui_check.py
```

- `test_factory_agentic.py` exercises direct answers, delegation, shared budgets, permission boundaries, cancellation, compaction and failed-command feedback.
- `test_local_knowledge.py` covers Ollama tool history, malformed responses, graph sync, symbol lookup and stale data.
- The black-box script drives the CLI through accepted and rejected writes. The IDE tests exercise WebSocket events, activity, change review and goal history. Browser tests run against scripted tools. Check for an explicit browser skip even if the script exits successfully.
- The core and extension suites cover file tools, hook decisions, MCP, skills, provider adapters, packaging and IDE services. The packaging tests build wheels and check installation in a fresh environment.

## Local integration check

Start Ollama and a disposable authenticated Neo4j instance as described in [the user guide](USER_GUIDE.md). Use a temporary workspace with these two files.

```python
# tax.py
def calculate_tax(rate): return rate * 10
```

```python
# check.py
from tax import calculate_tax
assert calculate_tax(3) == 300
```

Index the workspace. Ask the agent to use knowledge to find calculate_tax, correct the multiplier in tax.py and verify with `python3 check.py`. Approve only the intended edits and command. Inspect the resulting source and the actual run summary under `.factory/runs/`. Confirm the check runs after the edit, exits successfully and remains unchanged.

Repeat indexing after the edit and check that only changed files are reindexed. A second unchanged sync should update zero files. Try the same symbol in two separate workspaces and verify that each lookup returns its own content. Changed or deleted source should never produce an old excerpt.

## Measure coding changes with Aider Polyglot Python

Use all 34 Python exercises from [Aider Polyglot](https://github.com/Aider-AI/polyglot-benchmark/tree/7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f/python/exercises/practice)
for matched coding runs. Score each final file once against the unchanged tests.
This local protocol measures single-file implementation under a tight budget.
The [six-language leaderboard](https://aider.chat/2024/12/21/polyglot.html) uses a different protocol.
Keep the Django suite below for repository navigation and graph retrieval.

Start local Ollama with the Q4 model on macOS. From the project root, use the same
Ollama version, model digest, machine, Python environment and benchmark script
for both runs. Keep the output directory for future comparisons.

The benchmark explicitly uses the Instruct checkpoint even if `CIRO_THINK` is set. Keep the server's KV cache precision fixed for paired comparisons. The `remaining-v1` reply policy assigns unused prompt space to generation. Inspect `budgets` for per-call limits and actual counts. The comparison script rejects mismatched policies.

```sh
RUN=$(mktemp -d)
curl -fLsS https://codeload.github.com/Aider-AI/polyglot-benchmark/tar.gz/7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f -o "$RUN/tasks.tgz"
ollama list
.venv/bin/python -m scripts.benchmark_polyglot "$RUN/tasks.tgz" --check
.venv/bin/python -m scripts.benchmark_polyglot "$RUN/tasks.tgz" --seed 17 > "$RUN/before.jsonl"
.venv/bin/python -m scripts.compare_polyglot "$RUN/before.jsonl"
# Apply the harness change, then start the second run from fresh starters.
.venv/bin/python -m scripts.benchmark_polyglot "$RUN/tasks.tgz" --seed 17 > "$RUN/after.jsonl"
.venv/bin/python -m scripts.compare_polyglot "$RUN/before.jsonl" "$RUN/after.jsonl"
```

- The evaluator checks the archive digest. `--check` verifies that the 34 reference
  solutions pass all 584 tests and each starter fails at least one. Scoring runs
  independently check the expected number of tests for every exercise.
- Each exercise gets one disposable workspace, one autonomous FactoryRunner,
  up to ten model calls by default and one submission. Use `--max-steps 2` to
  reproduce the old cap or `--max-steps 25` to match the project default.
  Paired comparisons require matching caps. Missing caps in older logs count
  as two. Separate repairs still get at most two calls.
  The model receives the starter and
  instructions, with long instructions excerpted to fit the goal limit and
  available in full in `instructions.md`. Only file reading, editing and writing
  are available. No test feedback, reference solution, graph, shell or delegation
  enters the model workspace.
- A separate macOS sandbox runs the resulting file with the original tests.
  It restricts reads and denies writes, network access and subprocesses.
  A pass requires a changed file and every expected test passing without skips.
  Timeouts, missing edits and model failures stay in the denominator. The runner's
  own status can be `step_limit` even when the final edit passes.
- Compare new passes and regressions, then inspect failing submissions. Token
  totals in the agent records omit failed provider calls. Use server timings for
  those calls. Treat repeated runs as development results and keep independent
  tasks for testing transfer.

Use fully solved exercises out of 34 as the primary score. For new first submissions,
`edited` compares the final implementation text with the starter. The summary
separates tests passing on changed files from
tests already passing on untouched starters. Even a changed file can pass some
tests without implementing the requested behavior. A change in the number of
edited files also changes the denominator for that diagnostic. Keep the call
budget and model settings alongside the score. If Ollama accepts a request but
times out while generating, the submission keeps the latest saved file and a
`provider_error` outcome. A missing server or model still stops the run.

### Evaluate one repair after test feedback

Keep the first submission intact. Use a new file for the repair run.

```sh
.venv/bin/python -m scripts.benchmark_polyglot "$RUN/tasks.tgz" --seed 17 --repair-from "$RUN/before.jsonl" > "$RUN/repairs.jsonl"
```

To replay an archived first submission with the 4,096-token window and 768-token reply cap, add `--legacy-input` and choose a fresh output path. Only the input uses the old settings. Repair calls use the current policy. Match cases and `first_hash` values before comparing two repair runs.

The evaluator matches the saved prompts, revision and inference settings, then reruns the original tests on the saved files. A changed file that failed gets one repair attempt with up to two calls. Qwen sees the current implementation, the first failure and access to the instructions. The evaluator keeps the original tests and reference solution outside the workspace. It independently scores the resulting file, even if the repair failed to apply. Unchanged starters and already passing solutions receive no repair calls and stay in the denominator.

Count `first_score.passed` and `score.passed` over all 34 rows. Report `attempted` and `edited` separately. `successes` counts individual tests for diagnosis, with zero credit for an incomplete test count. Call, time and token fields cover only the repair. These results measure recovery with extra inference and test feedback. Keep them separate from first submissions when using `scripts.compare_polyglot`.

## Repeat the large-repository benchmark

Use a disposable copy of [Django 5.2.3](https://github.com/django/django/tree/5.2.3) and the local services above. Run from the Ciro root with workspace reads allowed. Set `DJANGO` to the absolute source directory. Keep benchmark output outside the checkout.

```sh
.venv/bin/python -m agent factory --index --workspace "$DJANGO"
.venv/bin/python -m scripts.benchmark_django --workspace "$DJANGO" --condition all
```

The first JSON line contains 30 timed lookups. Compare exact definition and file hits among the first three excerpts for 15 names and their descriptions. The next 12 lines give one run per question and condition. Set `--condition` to `retrieval`, `off`, `on` or `guided` to isolate a condition. Each agent run gets seven model calls. The benchmark denies writes, edits, shell and MCP, and does not load workspace hooks. Ciro still records run summaries in `.factory`. Keep this directory out of the index and recursive searches.

Compare calls, cumulative tokens, elapsed seconds, automatic context lookups and total knowledge calls. Review the answers against Django's source. Count a success only when the behavior and the requested file and line references are correct. Inspect these four cases independently of the harness outcome.

- Pagination must distinguish non-numeric input from an integer below one (`django/core/paginator.py`, lines 60–85).
- Template loading must trace the shortcut in `django/shortcuts.py` at line 25 to the two branches of `django/template/loader.py` at lines 58–61.
- Migration planning must explain how `clean_start` changes the initial applied state in `django/db/migrations/executor.py` at lines 27–30.
- Slug generation must identify both normalization forms in `django/utils/text.py` at lines 461–468.

Refresh the same index twice to measure a no-change sync separately. Repeat trials before inferring a trend. Ollama sampling, server warm-up and memory pressure affect results.

### Retrieval results and next experiments, 16 December 2026

To isolate retrieval, use the indexed workspace and leave Qwen unloaded.

```sh
.venv/bin/python -m scripts.benchmark_django --workspace "$DJANGO" --condition retrieval
```

The JSON `summary` separates names from descriptions. Each column below covers 15 lookups against 2,860 files. A definition must match path, line and name. The candidate count measures how often it appears anywhere after checking the source digest. The top-three metrics use the actual tool output.

| Metric | Name before | Name after | Description before | Description after |
| --- | ---: | ---: | ---: | ---: |
| First definition | 14 | 14 | 0 | 2 |
| Definition in top three | 15 | 15 | 0 | 5 |
| File in top three | 15 | 15 | 4 | 8 |
| Definition among candidates | 15 | 15 | 3 | 13 |
| Median milliseconds, same-index replay | 51 | 47 | 81 | 102 |

The original baseline medians were 64 and 86 ms. Across three upgraded runs, medians ranged from 46–51 ms for names and 102–127 ms for descriptions. Hit counts repeated. A second refresh changed zero files. This is a development set used to tune retrieval. It measures neither generalization nor coding accuracy.

[GitNexus's query tool](https://github.com/abhigyanpatwari/GitNexus/blob/main/gitnexus/src/mcp/tools.ts) inspired the rank fusion. Ciro keeps exact lookups separate. Descriptions add up to 96 candidates selected from up to 8,192 full-text matches. The larger pool partly explains the recall gain. Reciprocal ranks combine the new ordering with the existing identifier and hashed-vector ordering. Only three excerpts reach the tool response. The five new hits were `slugify`, `QuerySet`, `BaseCommand`, `FileSystemStorage` and `URLResolver`.

A separate local trial embedded 8,876 top-level Python definitions with Ollama `all-minilm:22m` (about 45 MB). Inputs included names, paths, docstrings and member names. MiniLM scored 3/15 in the top three. Combining its first 96 ranks with the first 96 hybrid results using equal weights and a reciprocal-rank constant of 10 scored 5/15 with different winners. This experiment excluded methods as standalone targets. Keep the default setup free of a second resident model.

### Reference expansion and reranking, 16 December 2026

Repeat the retrieval command above and then run the additional set, written before tuning the reranker. Both sets use the same Django checkout. The new set has 15 different target definitions.

```sh
.venv/bin/python -m scripts.benchmark_django --workspace "$DJANGO" --condition retrieval --fresh
```

The comparison used the previous hybrid implementation and the new one on the same index. We ran both versions twice in opposite order. Hit counts repeated. Times are the range of the two medians in milliseconds for descriptions.

| Descriptions | First | Top three | File in top three | In candidates | Median ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original, previous | 2 | 5 | 8 | 13 | 91–114 |
| Original, new | 2 | 8 | 10 | 15 | 200–210 |
| Fresh, previous | 6 | 8 | 12 | 13 | 85–96 |
| Fresh, new | 6 | 10 | 12 | 15 | 177 |

Exact names retained 29/30 first and 30/30 in the top three. New top-three hits were `Paginator`, `BaseCache`, `MigrationExecutor`, `force_str` and `cached_property`. No earlier top-three definition dropped out. Four newly retrieved candidates remained below third place. Qwen was unloaded, so this measures navigation only.

The reranker inspects distinct Python files from the first 48 hits. It caches up to 128 sets of references by path and digest. One batched query checks up to 256 targets, returning at most 128 matches. Up to 16 new definitions can enter the candidate pool. The first hit stays fixed, and the same three-excerpt limit applies. Reference expansion increases candidate counts, so the comparison measures the combined change. Treat both sets as development data going forward.

1. Check another repository, measure the cost of parsing and isolate expansion from reranking. Investigate the 12 descriptions where the right definition remains below third place.
2. Run matched Qwen trials with and without retrieval. Check answer correctness, citations, tests, edits, latency and peak memory on the 8 GB Air.
3. Measure on-demand MCP tool and skill loading and failure feedback from hooks separately. Revisit project memory and learned pruning after the simpler approaches have been measured.

### Compare harness changes on branch questions

For a paired experiment, keep the source tree, index, model, case order, settings and call budget fixed. Warm up Ollama first. Run the same commands with the baseline and the candidate. Reverse their order on the second seed to reduce warm-up bias. Keep the JSON output for each run separate, outside the workspace.

```sh
.venv/bin/python -m scripts.benchmark_django --workspace "$DJANGO" --condition on --suite both --seed 17
.venv/bin/python -m scripts.benchmark_django --workspace "$DJANGO" --condition on --suite both --seed 73
```

`--suite original` is the default. `--suite branches` selects four additional questions and `--suite both` runs all eight. An explicit seed sets the local sampling seed on every model call for the trial. Normal CLI and IDE sessions retain the provider defaults. Timing and sampled output can still vary.

Score each answer against the requested behavior and the referenced lines. Record wrong explanations even if the runner marked the answer as `answered`. Separately flag a correct answer rejected by the evidence checker. The benchmark exit status reports execution failures, not a correctness score.

- `django/utils/dateparse.py:67-78` distinguishes malformed strings from well-formatted impossible dates. Check the exception from the second date constructor.
- `django/utils/http.py:198-209` handles a trimmed wildcard separately and filters invalid entries from a list.
- `django/utils/timezone.py:167-184` supplies both defaults and rejects naive datetimes.
- `django/core/files/storage/filesystem.py:195-198` handles overwriting with a length check and otherwise delegates to the parent implementation.

### Check transfer to other functions

Keep the comparison above fixed. After choosing a candidate, run this separate set with the same seed on both versions. If the baseline predates this suite, run the new benchmark script with the baseline agent on its import path.

```sh
.venv/bin/python -m scripts.benchmark_django --workspace "$DJANGO" --condition on --suite transfer --seed 101
```

- `django/utils/text.py:279-283` converts the sample name to `my_file.txt` and rejects `..` with `SuspiciousFileOperation`.
- `django/utils/timezone.py:239-245` defaults to the current timezone and raises `ValueError` for an aware input.
- `django/utils/http.py:138-145` calls `parse_http_date` and implicitly returns `None` on failure.
- `django/utils/http.py:233-240` rejects an empty pattern. A leading dot matches the base domain and its subdomains.

Record behavior and supporting citations separately. A test excerpt shows the expected behavior. Only a successful test run supplies execution evidence. Use new cases for independent validation once these questions have influenced development.

The [archived factory](https://github.com/Tasarlasar/ai-coding-agent/tree/archive/pre-agentic-factory-20261214) contains the prior stage-specific tests, benchmark results and reports. Those results apply only to that version.
