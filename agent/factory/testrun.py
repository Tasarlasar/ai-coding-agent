"""Result of one execution of the project's test command."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TestRun:
    """Outcome of one test command run. Counts are None when they could not be parsed."""
    __test__ = False  # not a pytest test class

    passed: bool
    exit_code: int | None
    output: str = ""
    total: int | None = None
    failed_n: int | None = None
    passed_n: int | None = None
    command: str = ""
    skipped: bool = False  # the runner was not available; `passed` is True and `output` says why
