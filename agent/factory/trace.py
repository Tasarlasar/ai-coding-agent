"""Requirement traceability table generated from the artifacts. Pure and deterministic."""
from __future__ import annotations

from typing import Mapping

from agent.factory.formats import Document, Entry


def _sorted_ids(ids) -> list[str]:
    return sorted(set(ids), key=lambda i: (i.split("-")[0], int(i.split("-")[1]) if i.split("-")[1].isdigit() else 0))


def _entries(docs: Mapping[str, Document], type_: str) -> list[Entry]:
    out = [e for d in docs.values() for e in d.entries if e.type == type_]
    return sorted(out, key=lambda e: e.number)


def build_trace(docs: Mapping[str, Document]) -> str:
    """Return trace.md text: one row per REQ with linked DES, TASK, TEST and DOC, plus orphans."""
    reqs, dess = _entries(docs, "REQ"), _entries(docs, "DES")
    tasks, tests, doc_entries = _entries(docs, "TASK"), _entries(docs, "TEST"), _entries(docs, "DOC")
    des_for = {r.id: [d.id for d in dess if r.id in d.list_field("covers")] for r in reqs}
    with_cr = any(e.fields.get("cr") for e in [*reqs, *dess, *tasks, *tests, *doc_entries])
    lines = ["# Trace", "", "| REQ | DES | TASK | TEST | DOC |" + (" CR |" if with_cr else ""),
             "|---|---|---|---|---|" + ("---|" if with_cr else "")]
    for r in reqs:
        ds = des_for[r.id]
        ts = [t.id for t in tasks if r.id in t.list_field("reqs") or set(ds) & set(t.list_field("implements"))]
        te = [t.id for t in tests if r.id in t.list_field("verifies")]
        do = [x.id for x in doc_entries if set(ds) & set(x.list_field("describes"))]
        mark = " (dropped)" if r.fields.get("status") == "dropped" else ""
        row = (f"| {r.id}{mark} | {', '.join(_sorted_ids(ds))} | {', '.join(_sorted_ids(ts))} | "
               f"{', '.join(_sorted_ids(te))} | {', '.join(_sorted_ids(do))} |")
        if with_cr:  # change requests that touched this requirement or anything linked to it
            linked = {x.id for x in [*dess, *tasks, *tests, *doc_entries]} & {*ds, *ts, *te, *do}
            crs = [c for e in [r, *dess, *tasks, *tests, *doc_entries] if e.id == r.id or e.id in linked
                   for c in e.list_field("cr")]
            row += f" {', '.join(_sorted_ids(crs))} |"
        lines.append(row)
    orphans: list[str] = []
    req_ids = {r.id for r in reqs}
    des_ids = {d.id for d in dess}
    for d in dess:
        if not set(d.list_field("covers")) & req_ids:
            orphans.append(f"{d.id}: covers no requirement")
    for t in tasks:
        if not set(t.list_field("implements")) & des_ids:
            orphans.append(f"{t.id}: implements no design entry")
    for t in tests:
        if not set(t.list_field("verifies")) & req_ids:
            orphans.append(f"{t.id}: verifies no requirement")
    for x in doc_entries:
        if not set(x.list_field("describes")) & des_ids:
            orphans.append(f"{x.id}: describes no design entry")
    lines += ["", "## Orphans", ""]
    lines += [f"- {o}" for o in orphans] or ["- none"]
    return "\n".join(lines) + "\n"

def matrix_gaps(docs: Mapping[str, Document], tests_passed: bool | None, expected: tuple = ("TASK", "TEST", "DOC")) -> list[str]:
    """Gaps in the traceability matrix: a must requirement without DES, TASK, TEST or DOC, and failing tests.

    `expected` names the links the configured stages can produce (DES is always expected).
    Each gap starts with the REQ ID (or `tests`) followed by a colon and the reason.
    """
    reqs, dess = _entries(docs, "REQ"), _entries(docs, "DES")
    tasks, tests, doc_entries = _entries(docs, "TASK"), _entries(docs, "TEST"), _entries(docs, "DOC")
    out: list[str] = []
    for r in reqs:
        if r.fields.get("priority") != "must" or r.fields.get("status") == "dropped":
            continue
        ds = [d.id for d in dess if r.id in d.list_field("covers")]
        missing = []
        if not ds:
            missing.append("DES")
        if "TASK" in expected and not [t for t in tasks if r.id in t.list_field("reqs") or set(ds) & set(t.list_field("implements"))]:
            missing.append("TASK")
        if "TEST" in expected and not [t for t in tests if r.id in t.list_field("verifies")]:
            missing.append("TEST")
        if "DOC" in expected and not [x for x in doc_entries if set(ds) & set(x.list_field("describes"))]:
            missing.append("DOC")
        if missing:
            out.append(f"{r.id}: no {', '.join(missing)}")
    if tests_passed is False:
        out.append("tests: the last test run failed")
    return out
