"""Run summary data and rendering. Pure."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

SCHEMA_VERSION = 2


def parse_pytest_summary(output: str) -> tuple[int, int, int] | None:
    """Return (passed, failed, errors) from the last pytest summary line, or None."""
    for line in reversed(output.splitlines()):
        found = {k: 0 for k in ("passed", "failed", "error")}
        hit = False
        for n, word in re.findall(r"(\d+) (passed|failed|errors?)", line):
            found["error" if word.startswith("error") else word] += int(n)
            hit = True
        if hit and re.search(r"\b(passed|failed|errors?)\b", line) and (" in " in line or line.startswith("=")):
            return found["passed"], found["failed"], found["error"]
    return None


def parse_node_summary(output: str) -> tuple[int, int, int] | None:
    """Return (passed, failed, 0) from the `# pass N` / `# fail N` lines of `node --test`, or None."""
    p = re.findall(r"(?m)^\s*(?:ℹ|#)\s*pass\s+(\d+)\s*$", output)
    f = re.findall(r"(?m)^\s*(?:ℹ|#)\s*fail\s+(\d+)\s*$", output)
    return (int(p[-1]), int(f[-1]), 0) if p and f else None
def parallel_stats(spans: list[tuple[float, float]]) -> dict[str, float]:
    """Concurrency of node intervals: max overlap, busy seconds, sum of node seconds and seconds with 2+ running."""
    events = sorted([(a, 1) for a, b in spans if b >= a] + [(b, -1) for a, b in spans if b >= a],
                    key=lambda e: (e[0], e[1]))  # ends before starts at equal times
    busy = weighted = overlap = 0.0
    cur = peak = 0
    last = events[0][0] if events else 0.0
    for t, d in events:
        dt = t - last
        if cur > 0:
            busy += dt
            weighted += dt * cur
            if cur > 1:
                overlap += dt
        cur += d
        peak = max(peak, cur)
        last = t
    return {"max": float(peak), "busy": busy, "weighted": weighted, "overlap": overlap}
def merge_parallel(a: dict, b: dict) -> dict[str, float]:
    """Add two parallel_stats results (a resumed run keeps its earlier segments)."""
    out = {k: float(a.get(k, 0)) + float(b.get(k, 0)) for k in ("busy", "weighted", "overlap")}
    out["max"] = max(float(a.get("max", 0)), float(b.get("max", 0)))
    return out
@dataclass
class RunSummary:
    """Machine-readable result of one factory run."""
    run_id: str
    idea: str
    outcome: str
    exit_code: int
    started: str
    ended: str
    wall_seconds: float
    stage_seconds: dict = field(default_factory=dict)
    calls_total: int = 0
    calls_per_role: dict = field(default_factory=dict)
    tokens_total: int | None = None
    tokens_per_role: dict = field(default_factory=dict)
    tokens_complete: bool = True
    models: dict = field(default_factory=dict)
    debug_rounds: int = 0
    debug_max_rounds: int = 5
    debug_outcome: str = "not_run"
    tests: dict = field(default_factory=dict)
    failed_tasks: list = field(default_factory=list)
    skipped_tasks: list = field(default_factory=list)
    retries_total: int = 0
    retries_per_role: dict = field(default_factory=dict)
    corrections: dict = field(default_factory=dict)
    revisions: dict = field(default_factory=dict)
    unresolved_unknowns: list = field(default_factory=list)
    resumed: bool = False
    scope_violations: int = 0
    changes: list = field(default_factory=list)
    stages: list = field(default_factory=list)
    token_budgets: dict = field(default_factory=dict)
    time_split: dict = field(default_factory=dict)
    stage_retries: dict = field(default_factory=dict)
    parallelism: dict = field(default_factory=dict)
    def parallel_view(self) -> dict:
        """max_observed, avg concurrency while busy, and seconds with two or more nodes running."""
        p = self.parallelism or {}
        busy = p.get("busy", 0.0)
        return {"max_observed": int(p.get("max", 0)), "avg": round(p["weighted"] / busy, 2) if busy else 0.0,
                "overlap_seconds": round(p.get("overlap", 0.0), 3)}

    def to_dict(self) -> dict:
        """Return the summary.json structure."""
        return {
            "schema_version": SCHEMA_VERSION, "run_id": self.run_id, "idea": self.idea,
            "outcome": self.outcome, "exit_code": self.exit_code, "started": self.started,
            "ended": self.ended, "wall_seconds": round(self.wall_seconds, 3),
            "stage_seconds": {k: round(v, 3) for k, v in self.stage_seconds.items()},
            "calls": {"total": self.calls_total, "per_role": self.calls_per_role},
            "tokens": {"total": self.tokens_total, "per_role": self.tokens_per_role,
                       "complete": self.tokens_complete},
            "models": self.models,
            "debug": {"rounds": self.debug_rounds, "max_rounds": self.debug_max_rounds,
                      "outcome": self.debug_outcome},
            "tests": self.tests, "failed_tasks": self.failed_tasks, "skipped_tasks": self.skipped_tasks,
            "retries": {"total": self.retries_total, "per_role": self.retries_per_role},
            "corrections": self.corrections, "revisions": self.revisions,
            "unresolved_unknowns": self.unresolved_unknowns, "resumed": self.resumed,
            "scope_violations": self.scope_violations, "changes": self.changes,
            "stages": self.stages, "token_budgets": self.token_budgets,
            "schema": SCHEMA_VERSION,
            "time": {"wall": round(self.wall_seconds, 3), **self.time_split},
            "per_stage_retries": self.stage_retries, "parallelism": self.parallel_view(),
        }

    def render_md(self) -> str:
        """Return summary.md: the same numbers as a table."""
        def n(v):
            return "n/a" if v is None else str(v)
        rate = self.tests.get("pass_rate")
        rows = [("outcome", self.outcome), ("wall seconds", f"{self.wall_seconds:.1f}"),
                ("model calls", self.calls_total), ("tokens", n(self.tokens_total)),
                ("retries", self.retries_total), ("debug rounds", f"{self.debug_rounds}/{self.debug_max_rounds}"),
                ("test pass rate", "unknown" if rate is None else f"{rate:.0%}"),
                ("model wait seconds", self.time_split.get("model_wait", 0.0)),
                ("queue seconds", self.time_split.get("queue", 0.0)),
                ("parallel (max / avg / overlap s)", "{max_observed} / {avg} / {overlap_seconds}".format(**self.parallel_view())),
                ("scope violations", self.scope_violations),
                ("unresolved UNKNOWNs", len(self.unresolved_unknowns))]
        lines = [f"# Run {self.run_id}", "", f"Idea: {self.idea}", "", "| metric | value |", "|---|---|"]
        lines += [f"| {k} | {v} |" for k, v in rows]
        lines += ["", "## Per role", "", "| role | calls | tokens | retries |", "|---|---|---|---|"]
        for role in sorted(self.calls_per_role):
            lines.append(f"| {role} | {self.calls_per_role[role]} | {n(self.tokens_per_role.get(role))} | "
                         f"{self.retries_per_role.get(role, 0)} |")
        budgets = self.token_budgets.get("per_role", {})
        if budgets or self.token_budgets.get("run"):
            lines += ["", "## Token budgets", "", "| scope | used | limit |", "|---|---|---|"]
            if self.token_budgets.get("run"):
                lines.append(f"| run | {n(self.tokens_total)} | {self.token_budgets['run']} |")
            for role in sorted(budgets):
                lines.append(f"| {role} | {n(self.tokens_per_role.get(role))} | {budgets[role]} |")
        lines += ["", "Stage seconds run first node start to gate end, so overlapping stages can sum to more than wall time."]
        return "\n".join(lines) + "\n"
