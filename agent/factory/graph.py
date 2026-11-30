"""The fixed pipeline as a dependency graph. Pure."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from agent.factory.config import DEFAULT_STAGES, validate_stages  # noqa: F401  (re-exported)
from agent.factory.formats import Entry

GATE_ORDER = 999


@dataclass(frozen=True)
class Node:
    """A unit of work. `order` = 1000 * stage_index + position, a total order."""
    id: str
    stage: str
    kind: str  # agent | gate | command | loop | marker
    role: str | None
    deps: tuple
    owns: frozenset
    order: int


def _node(id_: str, stage: str, kind: str, role: str | None, deps: Sequence[str], pos: int, idx: int,
          owns: Sequence[str] = ()) -> Node:
    return Node(id_, stage, kind, role, tuple(deps), frozenset(owns), idx * 1000 + pos)


def _gates(stages: Sequence[str], *names: str) -> list[str]:
    """Gate ids of the named stages that are configured."""
    return [f"{n}:gate" for n in names if n in stages]
def _ready(stages: Sequence[str]) -> list[str]:
    """Gates that mean the code is built and green: debugging, else coding and testing, else design."""
    return (_gates(stages, "debugging") or _gates(stages, "coding", "testing") or _gates(stages, "design"))
def build_static_nodes(stages: Sequence[str]) -> list[Node]:
    """Return the nodes every run has, from the configured stage order."""
    nodes: list[Node] = []
    stages = list(stages)
    for i, stage in enumerate(stages):
        prev_gate = [f"{stages[i - 1]}:gate"] if i > 0 else []
        gate = f"{stage}:gate"
        if stage in ("requirements", "design"):
            role = "Analyst" if stage == "requirements" else "Architect"
            nodes.append(_node(stage, stage, "agent", role, prev_gate, 0, i))
            nodes.append(_node(gate, stage, "gate", "Reviewer", [stage], GATE_ORDER, i))
        elif stage == "coding":
            nodes.append(_node("coding:expanded", stage, "marker", None, ["design:gate"], 0, i))
            nodes.append(_node(gate, stage, "gate", "Reviewer", ["coding:expanded"], GATE_ORDER, i))
        elif stage == "testing":
            run_deps = ["testing:check"] + (["coding:gate"] if "coding" in stages else [])
            nodes += [
                _node("testing:author", stage, "agent", "Tester", ["design:gate"], 0, i),
                _node("testing:check", stage, "gate", "Tester", ["testing:author"], 1, i),
                _node("testing:run", stage, "command", None, run_deps, 2, i),
                _node(gate, stage, "gate", "Reviewer", ["testing:run"], GATE_ORDER, i),
            ]
        elif stage == "debugging":
            deps = [f"{s}:gate" for s in ("coding", "testing") if s in stages]
            nodes += [
                _node("debugging:loop", stage, "loop", "Debugger", deps, 0, i),
                _node(gate, stage, "gate", "Reviewer", ["debugging:loop"], GATE_ORDER, i),
            ]
        elif stage == "documentation":
            nodes += [
                _node("documentation:draft", stage, "agent", "Writer", ["design:gate"], 0, i),
                _node("documentation:final", stage, "agent", "Writer", prev_gate + ["documentation:draft"], 1, i),
                _node(gate, stage, "gate", "Reviewer", ["documentation:final"], GATE_ORDER, i),
            ]
        elif stage in ("quality", "security"):
            # both start together as soon as the code is green, in parallel with documentation
            role, author = ("Reviewer", "quality:review") if stage == "quality" else ("SecurityAuditor", "security:audit")
            nodes += [_node(author, stage, "agent", role, _ready(stages), 0, i),
                      _node(gate, stage, "gate", role, [author], GATE_ORDER, i)]
        elif stage == "release":
            after = _gates(stages, "documentation", "quality", "security") or _ready(stages)
            nodes += [_node("release", stage, "agent", "DevOps", after, 0, i),
                      _node(gate, stage, "gate", "DevOps", ["release"], GATE_ORDER, i)]
        elif stage == "acceptance":
            after = _gates(stages, "release") or _gates(stages, "documentation", "quality", "security") or _ready(stages)
            nodes += [_node("acceptance:matrix", stage, "command", None, after, 0, i),
                      _node("acceptance", stage, "agent", "Integrator", ["acceptance:matrix"], 1, i),
                      _node(gate, stage, "gate", "Integrator", ["acceptance"], GATE_ORDER, i)]
    return nodes


def expand_tasks(tasks: Sequence[Entry], stages: Sequence[str]) -> list[Node]:
    """Turn TASK entries into Developer nodes inside the coding stage."""
    idx = list(stages).index("coding")
    return [Node(t.id, "coding", "agent", "Developer", ("coding:expanded", *t.list_field("depends")),
                 frozenset(t.list_field("owns")), idx * 1000 + t.number)
            for t in sorted(tasks, key=lambda e: e.number)]
