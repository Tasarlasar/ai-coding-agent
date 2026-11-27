from agent.factory.formats import parse_document
from agent.factory.graph import Node, build_static_nodes, expand_tasks, validate_stages
from factory_fixtures import TASKS

STAGES = ("requirements", "design", "coding", "testing", "debugging", "documentation")


def by_id(nodes):
    return {n.id: n for n in nodes}


def test_default_pipeline_edges():
    n = by_id(build_static_nodes(STAGES))
    assert n["requirements"].deps == () and n["design"].deps == ("requirements:gate",)
    assert n["coding:expanded"].deps == ("design:gate",)
    assert n["testing:author"].deps == ("design:gate",)       # early: overlaps coding
    assert n["documentation:draft"].deps == ("design:gate",)  # early
    assert set(n["testing:run"].deps) == {"testing:check", "coding:gate"}
    assert set(n["debugging:loop"].deps) == {"coding:gate", "testing:gate"}
    assert set(n["documentation:final"].deps) == {"debugging:gate", "documentation:draft"}


def test_order_follows_stage_order_and_gates_last():
    nodes = build_static_nodes(STAGES)
    assert all(n.order // 1000 == STAGES.index(n.stage) for n in nodes)
    assert by_id(nodes)["design:gate"].order == 1999


def test_stage_config_changes_edges():
    n = by_id(build_static_nodes(("requirements", "design", "testing", "documentation")))
    assert "coding:expanded" not in n and n["testing:run"].deps == ("testing:check",)
    assert n["documentation:final"].deps == ("testing:gate", "documentation:draft")


def test_expand_tasks_uses_numeric_id_for_order():
    doc = parse_document(TASKS.replace("TASK-1", "TASK-7"))
    nodes = expand_tasks(doc.entries, STAGES)
    assert [x.id for x in nodes] == ["TASK-2", "TASK-7"]
    assert nodes[0].order == 2002 and nodes[1].order == 2007
    assert nodes[0].deps == ("coding:expanded",) and nodes[0].owns == frozenset({"pkg/report.py"})


def test_validate_stages():
    assert validate_stages(list(STAGES)) is None and validate_stages(["design"])
