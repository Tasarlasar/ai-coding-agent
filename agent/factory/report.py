"""Final run report rendered for the CLI and the IDE."""
from __future__ import annotations

from typing import Any, Mapping, Sequence


def read_changes(change_dir) -> list[dict]:
    """Parse every per-node change log into role/task/action/path/reason records."""
    out: list[dict] = []
    try:
        files = sorted(change_dir.glob("*.log"))
    except OSError:
        return out
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for ln in lines:
            if ln.startswith("#"):
                continue
            parts = [p.strip() for p in ln.split(" | ")]
            if len(parts) >= 6 and parts[4].startswith("role="):
                out.append({"ts": parts[0], "role": parts[4][5:], "task_id": parts[5][5:], "action": parts[1],
                            "path": parts[2], "reason": parts[3]})
    out.sort(key=lambda c: c.get("ts", ""))
    return out


def render_report(summary: Mapping[str, Any], warnings: Sequence[str] = (), failing_output: str = "",
                  run_dir: str = "") -> str:
    """Return the human-readable end-of-run report."""
    def n(v: Any) -> str:
        return "n/a" if v is None else str(v)
    tests = summary.get("tests", {})
    rate = tests.get("pass_rate")
    lines = [f"Factory run {summary['run_id']}: {summary['outcome']}",
             f"  time: {summary['wall_seconds']}s   calls: {summary['calls']['total']}   "
             f"tokens: {n(summary['tokens']['total'])}   retries: {summary['retries']['total']}",
             f"  debug rounds: {summary['debug']['rounds']}/{summary['debug']['max_rounds']}   "
             f"test pass rate: {'unknown' if rate is None else format(rate, '.0%')}"]
    par, tm = summary.get("parallelism"), summary.get("time")
    if par and tm:
        lines.append(f"  model wait: {tm.get('model_wait', 0)}s   queue: {tm.get('queue', 0)}s   parallel: max "
                     f"{par['max_observed']}, avg {par['avg']}, overlap {par['overlap_seconds']}s")
    if summary.get("per_stage_retries"):
        lines.append("  retries by stage: " + ", ".join(f"{k} {v}" for k, v in summary["per_stage_retries"].items()))
    if summary.get("stage_seconds"):
        lines.append("  stages: " + ", ".join(f"{k} {v}s" for k, v in summary["stage_seconds"].items()))
    lines.append("  per role:")
    for role, calls in sorted(summary["calls"]["per_role"].items()):
        lines.append(f"    {role}: {calls} calls, tokens {n(summary['tokens']['per_role'].get(role))}")
    changes = summary.get("changes", [])
    if changes:
        lines.append("  changes:")
        for c in changes:
            lines.append(f"    [{c['role']} {c['task_id']}] {c['action']} {c['path']}: {c['reason']}")
    if summary.get("failed_tasks"):
        lines.append("  failed: " + ", ".join(summary["failed_tasks"]))
    if summary.get("skipped_tasks"):
        lines.append("  skipped: " + ", ".join(summary["skipped_tasks"]))
    if summary.get("unresolved_unknowns"):
        lines.append("  assumed defaults (no human answer): " + ", ".join(summary["unresolved_unknowns"]))
    for w in warnings:
        lines.append(f"  warning: {w}")
    if failing_output:
        lines += ["  failing output:", *("    " + ln for ln in failing_output.splitlines()[-40:])]
    if summary.get("outcome") != "passed":
        lines.append(f"  resume with: agent factory --resume {summary['run_id']}")
    if run_dir:
        lines.append(f"  run directory: {run_dir}")
    return "\n".join(lines)
