"""Summarize one Python run or compare two matched runs without executing submissions."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.benchmark_polyglot import _REV, _call_cap


def _load(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if len(rows) != 34 or len({row["case"] for row in rows}) != 34:
        raise ValueError("Expected 34 unique exercises per run")
    if sum(row["score"]["expected"] for row in rows) != 584:
        raise ValueError("Expected 584 upstream tests")
    cap = _call_cap(rows)
    for row in rows:
        row["max_steps"] = cap
        score = row["score"]
        if row.get("track"):
            raise ValueError("Compare first submissions only. Repair results include test feedback.")
        if "edited" in row:
            successes = score.get("successes")
            if (type(row["edited"]) is not bool or type(successes) is not int
                    or not 0 <= successes <= score["expected"]
                    or (successes and score.get("count") != score["expected"])
                    or (score["passed"] and (not row["edited"] or successes != score["expected"]))):
                raise ValueError(f"Invalid edit or test count for {row['case']}")
        if (row["revision"] != _REV or type(score["passed"]) is not bool
                or (score["passed"] and score["count"] != score["expected"])
                or "calls" not in row):
            raise ValueError(f"Invalid result for {row['case']}")
    return rows


def _summary(label, rows):
    passed = {r["case"] for r in rows if r["score"]["passed"]}
    print(f"{label} {len(passed)}/34 ({len(passed)/34:.1%}), "
          f"{sum(r['calls'] for r in rows)} calls (cap {rows[0]['max_steps']} per task), "
          f"{sum(r['outcome'] == 'provider_error' for r in rows)} provider errors, "
          f"{sum(r['wall_seconds'] for r in rows):.1f} agent seconds")
    if all("edited" in r for r in rows):
        edited = [r for r in rows if r["edited"]]
        tests = sum(r["score"]["expected"] for r in edited)
        successes = sum(r["score"]["successes"] for r in edited)
        starter = sum(r["score"]["successes"] for r in rows if not r["edited"])
        print(f"  {len(edited)}/34 files changed, {successes} of {tests} tests passed on changed files, "
              f"{starter} tests passed on unchanged starters")
    return passed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path, nargs="?")
    args = parser.parse_args(argv)
    before = _load(args.before)
    if not args.after:
        print("Solved", sorted(_summary("Run", before)))
        return 0
    after = _load(args.after)
    for a, b in zip(before, after, strict=True):
        for key in ("case", "prompt_hash", "seed", "model", "window", "reply", "max_steps"):
            if a[key] != b[key]:
                raise ValueError(f"Unmatched {key} for {a['case']}")
        if a["score"]["expected"] != b["score"]["expected"]:
            raise ValueError(f"Test count changed for {a['case']}")
    old, new = _summary("Before", before), _summary("After", after)
    print("New passes", sorted(new - old))
    print("Regressions", sorted(old - new))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
