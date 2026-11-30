# Agentic Software Factory: design

The factory (Project 2) runs several role agents over the Project 1 agent loop. Each agent is the existing `AgentLoop` with its own system prompt, tool set, path scope, model and change log. The agents share state only through Markdown files in `<workspace>/.factory/runs/<run-id>/`.

```mermaid
flowchart LR
    I[idea.md] --> A[Analyst] --> S[spec.md REQ-n]
    S --> R1{Reviewer + checkpoint}
    R1 --> AR[Architect] --> D[design.md DES-n<br/>tasks.md TASK-n]
    D --> R2{Reviewer + checkpoint}
    R2 --> T1[Developer TASK-1] & T2[Developer TASK-2]
    R2 -. early .-> TE[Tester: tests.md TEST-n]
    R2 -. early .-> WD[Writer: draft docs]
    T1 & T2 --> T3[Developer TASK-3] --> CG{coding gate}
    CG --> TR[run tests]
    TE --> TR
    TR -->|fail| DB[Debugger, max 5 rounds] --> TR
    TR -->|pass| WF[Writer: final docs.md DOC-n]
    DB -->|5 rounds failed| STOP[stop and report]
```

## Ground truth in Markdown (`.factory/`)

| File | Written by | Content |
|---|---|---|
| `idea.md` | runtime | the user's idea |
| `spec.md` | Analyst | `REQ-n` entries with priority and acceptance |
| `design.md`, `tasks.md` | Architect | `DES-n` (covers REQ, interfaces) and `TASK-n` (implements DES, owns files, depends) |
| `tests.md` | Tester | `TEST-n` (verifies REQ, file) and the test command |
| `docs.md` | Writer | `DOC-n` (describes DES, file) |
| `questions.md` | `unknown` tool | `UNKNOWN-n` with the default the agent assumed |
| `reviews/<stage>.md`, `handoffs/<stage>.md` | Reviewer, stage authors or runtime | verdict, and a short summary for the next stage |
| `status.md`, `trace.md`, `summary.md/json`, `tests-last.md` | runtime | resume state, traceability table, metrics |
| `changes/<node>.log` | runtime | per-agent change log lines with role and reason |

An entry is `### ID: title`, then `key: value` field lines, then free text. The parser is hand written (no YAML). Why Markdown files instead of chat history:

- **Cost.** An agent receives only the slice of ground truth it needs (`slicing.py`): a Developer gets its TASK, the DES it implements and the REQs those cover. Uncited requirements never enter its context, and every agent starts with a fresh context.
- **Hallucination.** `validator.py` rejects outputs that cite IDs that do not exist, drop a requirement, renumber IDs, give a task no owned files, or create a dependency cycle. The problems are returned to the agent as a correction (at most two per stage). Agents are told to call the `unknown` tool instead of guessing.
- **Safe parallelism.** Every artifact has one owner role. Writes are atomic (temp file, fsync, `os.replace`) under a per-file lock, and a role cannot write a file it does not own.

## Fixed control flow, dynamic overlap

The stage order is declared in the factory config and never decided by an agent: requirements, design, coding, testing, debugging, documentation, with a Reviewer gate after each stage. The pipeline is a dependency graph (`graph.py`). The scheduler (`scheduler.py`, a pure state machine) starts every node whose dependencies are done, up to a cap (default 3). Only the overlap is dynamic:

- Developer tasks without a dependency between them run in parallel.
- The Tester writes tests from the requirements and the interface signatures while Developers code. The Writer drafts docs from the design.
- Tasks that own the same file never overlap; the lower TASK number goes first. The validator rejects task lists whose dependencies and file ownership would deadlock.

Threads rather than asyncio: the agent loop, LiteLLM and the shell tool are synchronous, so asyncio would wrap each in a thread anyway. Calls are I/O bound, and the cap is 3. Cost: cancellation is cooperative, so a model call already in flight finishes first (the LiteLLM timeout is 120 s).

Other parallel safeguards: a global limiter on in-flight model calls, exponential backoff with jitter for retryable provider errors (base 2 s, cap 30 s, 5 retries, `Retry-After` honored, optional `min_call_interval_s`), a lock around git commits (`gitlock.py`, opt in with `--git-commits`), and cooperative cancellation (Ctrl-C or stage failure sets one flag that the loop, the provider wrapper, backoff sleeps and the shell tool all check). A failed task skips only its dependents; siblings finish, then the stage fails and everything else stops.

## Roles and enforcement

| Role | May write | Tools |
|---|---|---|
| Analyst | `spec.md`, its handoff | read, write, unknown |
| Architect | `design.md`, `tasks.md`, its handoff | read, write, unknown |
| Developer | the files its TASK owns (never `tests/`, `docs/`, `.factory/`, `.agent/`) | all six |
| Tester | `tests/**`, `tests.md`, its handoff | read, write, edit, shell |
| Debugger | owned files of the failing tasks, never `tests/` | all six |
| Writer | `docs/**`, `README.md`, `docs.md`, its handoff | read, write, edit |
| Reviewer | `reviews/<stage>.md` for its stage only | read, write |

Enforcement is in code: the tool registry of a role contains only its tools, `PermissionGate(scope=...)` rejects out-of-scope writes before any prompt (a user `deny` still wins, the scope can only narrow), and the run directory is ownership checked. `run_shell` cannot be path scoped, so a detective audit compares workspace hashes at the start and end of each stage window and fails the stage on writes outside every active role's scope (see `docs/security.md` for the limits).

## Checkpoints, reviews and the debug loop

After each stage the Reviewer writes `approve` or `revise`; a revise reruns the author (at most twice). Then an optional human checkpoint (on by default after requirements and design) asks to approve, reject with a note, or abort. The pending checkpoint is stored in `status.md`, so `--resume RUN_ID` continues after a restart.

The debug loop is `test -> debug -> retest`, **capped at 5 rounds** (`debug_max_rounds`, 1 to 20). Round 0 is the test run of the testing stage. A run that never passes executes the Debugger exactly five times and the tests six times, then stops with outcome `debug_limit` and prints the failing output. It stops at the first pass. The counter is saved in `status.md`, so a restart does not reset it.

## Models and configuration

The `factory` object in the global `config.json` sets `concurrency`, `debug_max_rounds`, `checkpoints`, `stages`, `backoff` and `roles`. Each role may set `model`, `api_base`, `api_key_env` (the name of an environment variable, never a key) and `max_steps`, and falls back to the global model. JSON in the existing config file was chosen over a new TOML file because Python 3.10 has no `tomllib`, and one file keeps one precedence rule. A workspace `.agent/factory.json` may only tune `concurrency`, `max_corrections`, `max_revisions`, `debug_max_rounds`, checkpoints (on only) and `roles.<R>.max_steps`, so a cloned repository cannot redirect keys or loosen scopes.

```json
{"factory": {"concurrency": 3, "debug_max_rounds": 5,
  "checkpoints": {"requirements": true, "design": true},
  "roles": {"Developer": {"model": "openai/model-a", "api_base": "http://localhost:8000/v1", "api_key_env": "DEV_KEY"},
            "Reviewer": {"model": "openai/model-b"}}}}
```

## Metrics and report

`summary.json` (schema version 1) and `summary.md` hold wall time, per-stage seconds, model calls and tokens per role (`null` when the provider reports no usage), retries, debug rounds, test pass rate (`null` when the output cannot be parsed), corrections, revisions, failed and skipped nodes, unresolved UNKNOWNs and the list of changes with role and reason. A single-agent run and a factory run can be compared from these numbers. The CLI prints the same data as the final report.

## Offline demo and tests

`--stub` runs scripted agents (`stub_scripts.py`) that build a small text statistics project. The first design the Architect writes cites a requirement that does not exist, so the demo shows the validator rejecting an output and the agent correcting it. Tests use the same scripts with barriers to prove overlap and the cap without sleeping.

## Iterate (maintenance) mode
`agent factory iterate "<change request>" --workspace DIR [--run RUN_ID] [--force-base]` (or the Iterate button in the IDE Factory view) changes a project the factory already built. It exits with a clear message when the workspace has no `.factory/` or no finished base run.
1. A new run starts from a copy of the base run's `spec.md design.md tasks.md tests.md docs.md release.md`; the base run is never modified. `iterate.md` in the new run records `base_run` and the request, and `status.md` stores `iterate_of` and `cr` so `--resume` works.
2. The next `CR-n` is appended to `.factory/changerequests.md` (`status: open`, base run, run id, quoted text). It becomes `applied` when the run passes.
3. The Analyst and Architect work incrementally: existing IDs stay, new ones take the next numbers, removed requirements become `status: dropped`, and each new or modified entry carries `cr: [CR-n]`. The validator rejects a run that loses an existing ID.
4. `iterate.affected` compares entry hashes (the `cr` field is ignored) and follows REQ to DES to TASK (plus tasks that depend on an affected task) to TEST to DOC. Tasks outside the set are restored as `done` and not run. The Tester rewrites only affected tests, the Writer only affected docs, and the whole test command still runs as the regression suite. Quality, security and acceptance cover the whole workspace.
5. The runtime (not a model) guarantees the release record: a new `## [x.y.0]` section at the top of `CHANGELOG.md` that cites REQ and CR IDs, old sections kept, `VERSION` (and `pyproject.toml` or `package.json` when they hold the old version) bumped by one minor, and a new `REV` entry in `release.md`.
6. `trace.md` gets a `CR` column when any entry has a `cr` field, and `DELIVERY_REPORT.md` ends with a "Change request CR-n" section (affected IDs, tasks re-run and kept, regression result).
If the request changes no requirement, design entry or task, the run records an `UNKNOWN` ("no change needed") and refreshes quality, security and documentation only. Tests: `tests/test_factory_iterate.py`.

## Known limits

- Reads are not scoped: an agent may `read_file` any workspace file.
- The shell audit is detective, not preventive, and cannot attribute a write to one parallel agent.
- Resume re-runs the Reviewer of a stage that was waiting at a checkpoint.
- Resume does not restore metrics totals: tokens and calls spent before the interruption are not counted in the resumed run's summary, so resumed runs undercount and should not be used for single-agent vs factory comparison.
- Live behavior depends on the model's tool-calling quality; tests use scripted providers.
