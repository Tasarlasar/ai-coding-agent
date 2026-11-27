from agent.factory.formats import parse_document
from agent.factory.slicing import SliceRequest, build_slice
from factory_fixtures import DESIGN, SPEC, TASKS


def docs():
    return {k: parse_document(v) for k, v in {"spec.md": SPEC, "design.md": DESIGN, "tasks.md": TASKS}.items()}


def test_coding_slice_excludes_uncited_req_text():
    # TASK-2 cites only REQ-2/DES-2; REQ-9 is only reachable through DES-1
    s = build_slice(SliceRequest("coding", ("TASK-2",)), docs())
    assert "REQ-2" in s.ids and "DES-2" in s.ids and "TASK-2" in s.ids
    assert "DISTINCTIVE_UNCITED_STRING" not in s.text and "REQ-9" not in s.ids


def test_coding_slice_includes_cited_ancestors():
    s = build_slice(SliceRequest("coding", ("TASK-1",)), docs())
    assert "REQ-1" in s.ids and "REQ-9" in s.ids


def test_tester_sees_signature_only():
    s = build_slice(SliceRequest("tester"), docs())
    assert "def count_words" in s.text and "Counts words." not in s.text


def test_budget_drops_could_first():
    s = build_slice(SliceRequest("architect"), docs(), budget_chars=190)
    assert s.truncated and "REQ-9" not in s.ids and "REQ-1" in s.ids
