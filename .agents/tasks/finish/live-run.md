# Slice 17: live validation

Gateway http://127.0.0.1:8010/v1 reachable, key from env (not logged). Model openai/claude-sonnet-4.5, concurrency 2, max-steps 14, stack python-cli, checkpoints auto-approved, grants write/edit/shell. Idea: small Python todo CLI (add/list/done/remove, JSON storage, unit tests).

## Run 1 (failed at design:gate, 226 s, 17 calls, 158,773 tokens)
The Architect planned TASK-6..9 as test-writing tasks owning `tests/...`. The validator rejects `tests/` in `owns` (bad_owns). The model's two correction attempts only changed the files, never deleted the tasks. Cause: the prompt said "never tests/" but did not say to omit test tasks, and the error message did not say what to do.

Fix (commit with this slice): Architect prompt now says to plan only source-code tasks (Tester and Writer produce tests and docs); the `bad_owns` message for tests/, docs/, scripts/, .github/ paths says to delete the task instead of changing owns. Test added in tests/test_factory_validator.py.

## Run 2 (passed after the fix)
| metric | value |
|---|---|
| outcome | passed |
| wall time | 1176.8 s (about 19.6 min) |
| model calls | 145 |
| tokens | 1,476,058 |
| retries | 0 |
| debug rounds | 1 / 5 |
| test pass rate | 100% (generated project: `pytest -q` gives 37 passed, re-run by hand) |
| parallelism | max 2, avg 1.26, overlap 300 s |
| calls per role | Reviewer 66, Developer 35, Debugger 11, Writer 8, DevOps 8, Tester 6, Architect 4, SecurityAuditor 3, Analyst 2, Integrator 2 |

All 10 stages ran, including security, release (CHANGELOG, VERSION, RELEASE_NOTES, Makefile, CI, scripts) and acceptance with DELIVERY_REPORT.md. Workspace: /tmp/live-todo2 (run 20261130-102852-7e11).

Observations: Reviewer takes 42% of calls and 42% of tokens (gate rounds, coding:gate needed 3 attempts); Developer TASK-2 and TASK-3 needed 3 attempts each. Not changed, no failing behavior.

## Not done
IDE/factory screenshots of the live run were not taken (the existing stub-based shots in docs/images remain).
