"""Build the small slice of ground truth each agent receives. Pure."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from agent.factory.formats import Document, Entry, fenced_blocks

PRIORITY_RANK = {"could": 0, "should": 1, "must": 2}


@dataclass(frozen=True)
class SliceRequest:
    """What the agent is about to do. `kind` selects the rule; `task_ids` names cited tasks."""
    kind: str  # analyst|architect|coding|debug|tester|writer_draft|writer_final|reviewer|quality|security|release|acceptance
    task_ids: tuple = ()
    stage: str | None = None
    idea: str = ""


@dataclass(frozen=True)
class Slice:
    """Rendered slice text, the IDs it contains and whether it was shortened."""
    text: str
    ids: tuple
    truncated: bool = False


def render_entry(e: Entry, body: bool = True, max_body: int | None = None) -> str:
    """Render one entry without front matter."""
    lines = [f"### {e.id}: {e.title}"]
    for k, v in e.fields.items():
        shown = "[" + ", ".join(v) + "]" if isinstance(v, list) else v
        lines.append(f"{k}: {shown}")
    if body and e.body.strip():
        text = e.body.strip()
        if max_body is not None and len(text) > max_body:
            text = text[:max_body] + "\n[truncated]"
        lines.append(text)
    return "\n".join(lines)


def _all(docs: Mapping[str, Document], type_: str) -> list[Entry]:
    return sorted((e for d in docs.values() for e in d.entries if e.type == type_), key=lambda e: e.number)


def _by_id(docs: Mapping[str, Document]) -> dict[str, Entry]:
    return {e.id: e for d in docs.values() for e in d.entries}


def _des_for_tester(e: Entry) -> str:
    blocks = [b for b in fenced_blocks(e.body) if b[0] in ("text", "python")]
    contract = f"```{blocks[0][0]}\n{blocks[0][1]}\n```" if blocks else "interfaces: none"
    return f"{e.id}: {e.title}\n{contract}"


def build_slice(req: SliceRequest, docs: Mapping[str, Document], handoff: str | None = None,
                budget_chars: int = 12000) -> Slice:
    """Return the ground truth an agent needs for this request and nothing else."""
    idx = _by_id(docs)
    reqs = [r for r in _all(docs, "REQ") if r.fields.get("status") != "dropped"]
    parts: list[tuple[str, str, str | None]] = []  # (id, text, priority or None) in render order
    kind = req.kind
    if kind == "analyst":
        return Slice(f"Idea:\n{req.idea}", (), False)
    if kind == "architect":
        parts = [(r.id, render_entry(r), r.fields.get("priority")) for r in reqs]
    elif kind in ("coding", "debug"):
        cited: dict[str, Entry] = {}
        for tid in req.task_ids:
            t = idx.get(tid)
            if t is None:
                continue
            cited[t.id] = t
            for d in t.list_field("implements"):
                if d in idx:
                    cited[d] = idx[d]
                    for r in idx[d].list_field("covers"):
                        if r in idx:
                            cited[r] = idx[r]
            for r in t.list_field("reqs"):
                if r in idx:
                    cited[r] = idx[r]
        order = {"REQ": 0, "DES": 1, "TASK": 2}
        for e in sorted(cited.values(), key=lambda e: (order.get(e.type, 9), e.number)):
            parts.append((e.id, render_entry(e), e.fields.get("priority")))
    elif kind == "tester":
        parts = [(r.id, render_entry(r), r.fields.get("priority")) for r in reqs]
        parts += [(d.id, _des_for_tester(d), None) for d in _all(docs, "DES")]
    elif kind in ("writer_draft", "writer_final"):
        parts = [(r.id, f"{r.id}: {r.title}", None) for r in reqs]
        parts += [(d.id, render_entry(d), None) for d in _all(docs, "DES")]
        if kind == "writer_final":
            for t in _all(docs, "TASK"):
                parts.append((t.id, f"{t.id}: owns {', '.join(t.list_field('owns'))}", None))
            for t in _all(docs, "TEST"):
                parts.append((t.id, f"{t.id}: {t.title} file={t.fields.get('file', '')}", None))
    elif kind in ("quality", "security"):
        # interfaces and file ownership only; the agent reads the source itself
        parts = [(d.id, render_entry(d), None) for d in _all(docs, "DES")]
        parts += [(t.id, f"{t.id}: owns {', '.join(t.list_field('owns'))}", None) for t in _all(docs, "TASK")]
    elif kind in ("release", "acceptance"):
        parts = [(r.id, f"{r.id}: {r.title} [{r.fields.get('priority', '?')}]", r.fields.get("priority"))
                 for r in reqs]
        if kind == "release":
            parts += [(x.id, f"{x.id}: {x.title} file={x.fields.get('file', '')}", None) for x in _all(docs, "DOC")]
    elif kind == "reviewer":
        for r in reqs:
            parts.append((r.id, f"{r.id}: {r.title} [{r.fields.get('priority', '?')}]", None))
        for name in sorted(docs):
            doc = docs[name]
            if req.stage and name.split(".")[0] not in (req.stage, "spec"):
                if not (req.stage == "design" and name == "tasks.md"):
                    continue
            for e in doc.entries:
                if e.type != "REQ":
                    parts.append((e.id, render_entry(e), None))
    return _fit(parts, set(req.task_ids), handoff, budget_chars)


def _fit(parts, cited: set[str], handoff: str | None, budget: int) -> Slice:
    truncated = False
    items = list(parts)

    def total() -> int:
        return sum(len(t) + 2 for _, t, _ in items)

    for rank in ("could", "should"):
        if total() <= budget:
            break
        kept = [p for p in items if not (p[2] == rank and p[0] not in cited)]
        if len(kept) != len(items):
            truncated = True
            items = kept
    if total() > budget:
        truncated = True
        longest_first = sorted(range(len(items)), key=lambda i: -len(items[i][1]))
        for i in longest_first:
            if total() <= budget:
                break
            pid, text, pr = items[i]
            if pid in cited:
                continue
            items[i] = (pid, text[:max(80, len(text) // 3)] + "\n[truncated]", pr)
    text = "\n\n".join(t for _, t, _ in items)
    if handoff:
        text += "\n\nPrevious stage handoff:\n" + handoff[:1500]
    if truncated:
        text += "\n\n[slice truncated to fit the budget]"
    return Slice(text, tuple(i for i, _, _ in items), truncated)
