from agent.factory.formats import fenced_blocks, parse_document, stamp_updated
from factory_fixtures import DESIGN, SPEC


def test_parse_front_sections_entries():
    doc = parse_document(SPEC)
    assert doc.front["author"] == "Analyst" and not doc.errors
    assert doc.section_names() == ["Summary", "Requirements", "Assumptions", "Out of scope"]
    assert [e.id for e in doc.entries] == ["REQ-1", "REQ-2", "REQ-9"]
    assert doc.entry("REQ-1").fields["priority"] == "must"


def test_lists_and_fenced_interfaces():
    doc = parse_document(DESIGN)
    d1 = doc.entry("DES-1")
    assert d1.fields["covers"] == ["REQ-1", "REQ-9"]
    assert fenced_blocks(d1.body)[0][0] == "python"


def test_malformed_front_matter_reports_line():
    doc = parse_document("---\nid: x\nbad line here\n---\n")
    assert doc.errors and doc.errors[0][0] == 3
    assert parse_document("no front matter").errors
    assert parse_document("---\nid: x\n").errors


def test_heading_inside_fence_is_not_an_entry():
    doc = parse_document("---\nid: a\n---\n### REQ-1: t\npriority: must\n```\n### REQ-2: fake\n```\n")
    assert [e.id for e in doc.entries] == ["REQ-1"]


def test_stamp_three_cases():
    valid = "---\nid: a\n---\nbody\n"
    assert "updated: T1" in stamp_updated(valid, "T1")
    stale = "---\nid: a\nupdated: old\n---\nbody\n"
    out = stamp_updated(stale, "T2")
    assert "updated: T2" in out and "old" not in out
    bad = "no block\n"
    assert stamp_updated(bad, "T3") == bad
