from agent.factory.formats import parse_document
from agent.factory.trace import build_trace
from factory_fixtures import DESIGN, DOCS, SPEC, TASKS, TESTS


def docs():
    return {k: parse_document(v) for k, v in {"spec.md": SPEC, "design.md": DESIGN, "tasks.md": TASKS,
                                              "tests.md": TESTS, "docs.md": DOCS}.items()}


def test_trace_rows_and_determinism():
    a, b = build_trace(docs()), build_trace(docs())
    assert a == b
    row = next(ln for ln in a.splitlines() if ln.startswith("| REQ-1"))
    assert "DES-1" in row and "TASK-1" in row and "TEST-1" in row and "DOC-1" in row


def test_orphans_listed():
    d = docs()
    d["tests.md"] = parse_document(TESTS.replace("[REQ-1]", "[REQ-77]"))
    assert "TEST-1: verifies no requirement" in build_trace(d)
