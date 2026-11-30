"""Shared sample artifacts for factory tests."""
SPEC = """---
id: spec
stage: requirements
author: Analyst
status: final
---
## Summary
Word counter.
## Requirements
### REQ-1: Count words
priority: must
acceptance: counts words case-insensitively
### REQ-2: Report
priority: should
acceptance: prints a table
### REQ-9: Secret extra
priority: could
acceptance: DISTINCTIVE_UNCITED_STRING
## Assumptions
none
## Out of scope
gui
"""

DESIGN = """---
id: design
stage: design
author: Architect
status: final
---
## Overview
Small package.
## Decisions
### DES-1: Counter
covers: [REQ-1, REQ-9]
interfaces: see below
Counts words.
```python
def count_words(text: str) -> dict[str, int]: ...
```
### DES-2: Report
covers: [REQ-2]
interfaces: none
Formats the counts.
## Run commands
```
stack: python-cli
test_command: python -m pytest -q
run_command: python -m textstats --help
```
"""

TASKS = """---
id: tasks
stage: design
author: Architect
status: final
---
## Tasks
### TASK-1: Counter module
implements: [DES-1]
reqs: [REQ-1]
owns: [pkg/counter.py]
depends: []
role: Developer
### TASK-2: Report module
implements: [DES-2]
reqs: [REQ-2]
owns: [pkg/report.py]
depends: []
role: Developer
"""

TESTS = """---
id: tests
stage: testing
author: Tester
status: final
test_command: pytest -q
---
## Strategy
Unit tests.
## Tests
### TEST-1: Counting
verifies: [REQ-1]
file: tests/test_counter.py
"""

DOCS = """---
id: docs
stage: documentation
author: Writer
status: final
---
## Documents
### DOC-1: Usage
describes: [DES-1, DES-2]
file: docs/usage.md
"""


def make_runner(tmp_path, factory=None, fs_over=None, perms=None, **kw):
    """Build a FactoryRunner on the stub provider inside tmp_path/ws."""
    from dataclasses import replace
    from agent import config
    from agent.factory.config import FactorySettings
    from agent.factory.runner import FactoryRunner
    from agent.factory.stub_scripts import IDEA, StubProviderFactory
    from agent.workspace import Workspace
    ws_path = tmp_path / "ws"
    ws_path.mkdir(exist_ok=True)
    ws = Workspace.validate(str(ws_path))
    allow = {"read": "allow", "write": "allow", "edit": "allow", "shell": "allow"}
    base = config.load_settings(ws_path, {"model": "stub-model", "permissions": perms or allow}).settings
    fs = replace(FactorySettings(), **(fs_over or {}))
    factory = factory or StubProviderFactory()
    kw.setdefault("auto_checkpoints", True)
    runner = FactoryRunner(ws, base, fs, factory, kw.pop("idea", IDEA), stub=True, **kw)
    return runner, factory
