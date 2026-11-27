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
    lines = ["# Trace", "", "| REQ | DES | TASK | TEST | DOC |", "|---|---|---|---|---|"]
    for r in reqs:
        ds = des_for[r.id]
        ts = [t.id for t in tasks if r.id in t.list_field("reqs") or set(ds) & set(t.list_field("implements"))]
        te = [t.id for t in tests if r.id in t.list_field("verifies")]
        do = [x.id for x in doc_entries if set(ds) & set(x.list_field("describes"))]
        mark = " (dropped)" if r.fields.get("status") == "dropped" else ""
        lines.append(f"| {r.id}{mark} | {', '.join(_sorted_ids(ds))} | {', '.join(_sorted_ids(ts))} | "
                     f"{', '.join(_sorted_ids(te))} | {', '.join(_sorted_ids(do))} |")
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
