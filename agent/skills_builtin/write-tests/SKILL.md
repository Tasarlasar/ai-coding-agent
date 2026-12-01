---
name: write-tests
description: Writing pytest tests that follow project conventions.
when_to_use: When asked to write, review, or extend tests.
---
Write pytest tests under `tests/`, one behavior per test function, named
`test_<subject>_<behavior>`. Use fixtures (`tmp_path`, `monkeypatch`) for
setup instead of copy-pasted blocks. Assert on observable outcomes, never
on incidental text. Prefer table-driven loops over repeated assertions.

Conventions:
- Keep tests offline: no network, no real credentials, no sleeps over a
  few seconds. Use the existing fake/stub providers.
- One logical assertion chain per test; if a test needs three unrelated
  asserts, it is three tests.
- Run the project's full suite before declaring tests done:
  `.venv/bin/python -m pytest -q` from the repository root.
