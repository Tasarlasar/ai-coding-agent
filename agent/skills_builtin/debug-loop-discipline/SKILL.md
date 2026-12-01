---
name: debug-loop-discipline
description: Bounding the debug loop so it converges instead of wandering.
when_to_use: When tests fail or a bug must be diagnosed and fixed.
---
Reproduce first: run the failing command and read the whole error before
touching code. Form one hypothesis, make the smallest change that tests
it, and re-run. If the hypothesis is wrong, revert the change and form a
new one — do not stack speculative edits.

The debug loop is capped at 5 rounds. Each round must end with either a
passing test or a written diagnosis of why it did not. When the cap is
reached, stop, summarize what was tried, and hand the diagnosis to the
reviewer instead of guessing further. Never edit tests to make them pass.
