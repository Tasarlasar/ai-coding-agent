from agent.factory.formats import parse_document
from agent.factory.validator import (ValidationContext, format_correction, validate_review,
                                     validate_stage)
from factory_fixtures import DESIGN, DOCS, SPEC, TASKS, TESTS


def docs(**over):
    base = {"spec.md": SPEC, "design.md": DESIGN, "tasks.md": TASKS, "tests.md": TESTS, "docs.md": DOCS}
    base.update(over)
    return {k: parse_document(v) for k, v in base.items()}


def codes(problems):
    return {p.code for p in problems}


def test_valid_stages_pass():
    d = docs()
    for stage in ("requirements", "design", "testing", "documentation"):
        assert validate_stage(stage, d) == [], stage


def test_unknown_ref_names_id():
    d = docs(**{"design.md": DESIGN.replace("[REQ-2]", "[REQ-7]")})
    ps = validate_stage("design", d)
    p = next(p for p in ps if p.code == "unknown_ref")
    assert p.id == "DES-2" and "REQ-7" in p.message


def test_missing_section_duplicate_bad_id():
    d = docs(**{"spec.md": SPEC.replace("## Out of scope\ngui\n", "") + "### REQ-1: dup\npriority: must\nacceptance: x\n"
                + "### REQ-0: zero\npriority: must\nacceptance: x\n"})
    c = codes(validate_stage("requirements", d))
    assert {"missing_section", "duplicate_id", "bad_id"} <= c


def test_dropped_req_coverage():
    d = docs(**{"design.md": DESIGN.replace("covers: [REQ-2]", "covers: []")})
    ps = validate_stage("design", d)
    assert any(p.code == "dropped_req" and p.id == "REQ-2" for p in ps)
    ps = validate_stage("testing", docs(**{"tests.md": TESTS.replace("[REQ-1]", "[REQ-2]")}))
    assert any(p.code == "dropped_req" and p.id == "REQ-1" for p in ps)


def test_renumbered():
    prev = docs()
    d = docs(**{"spec.md": SPEC.replace("REQ-2", "REQ-3").replace("[REQ-3]", "[REQ-3]")})
    assert any(p.code == "renumbered" and p.id == "REQ-2" for p in validate_stage("requirements", d, prev))


def test_owns_depends_bad_paths_and_inversion():
    inv = TASKS.replace("owns: [pkg/report.py]", "owns: [pkg/counter.py]").replace(
        "depends: []\nrole: Developer\n### TASK-2", "depends: [TASK-2]\nrole: Developer\n### TASK-2")
    ps = validate_stage("design", docs(**{"tasks.md": inv}))
    assert "owns_dep_inversion" in codes(ps)
    bad = TASKS.replace("[pkg/counter.py]", "[/etc/passwd]").replace("[pkg/report.py]", "[tests/x.py]")
    assert "bad_owns" in codes(validate_stage("design", docs(**{"tasks.md": bad})))
    msgs = [p.message for p in validate_stage("design", docs(**{"tasks.md": bad})) if p.code == "bad_owns"]
    assert any("delete this task" in m for m in msgs)
    assert "task_no_owns" in codes(validate_stage("design", docs(**{"tasks.md": TASKS.replace("[pkg/report.py]", "[]")})))
    cyc = TASKS.replace("owns: [pkg/counter.py]\ndepends: []", "owns: [pkg/counter.py]\ndepends: [TASK-2]").replace(
        "owns: [pkg/report.py]\ndepends: []", "owns: [pkg/report.py]\ndepends: [TASK-1]")
    assert "bad_depends" in codes(validate_stage("design", docs(**{"tasks.md": cyc})))


def test_bad_files_interfaces_unknown_misuse_task_limit():
    ps = validate_stage("testing", docs(**{"tests.md": TESTS.replace("tests/test_counter.py", "src/x.py")}))
    assert "bad_test_file" in codes(ps)
    ps = validate_stage("documentation", docs(**{"docs.md": DOCS.replace("docs/usage.md", "src/u.md")}))
    assert "bad_doc_file" in codes(ps)
    ps = validate_stage("design", docs(**{"design.md": DESIGN.replace("interfaces: none", "interfaces: see below")}))
    assert "missing_interfaces" in codes(ps)
    ps = validate_stage("design", docs(**{"design.md": DESIGN.replace("Formats the counts.", "UNKNOWN: which format")}))
    assert "unknown_misuse" in codes(ps)
    ps = validate_stage("design", docs(), None, ValidationContext(max_tasks=1))
    assert "too_many_tasks" in codes(ps)


def test_coding_stage_rules():
    d = docs()
    ctx = ValidationContext(owned_sizes={"pkg/counter.py": 10, "pkg/report.py": None},
                            change_counts={"TASK-1": 1, "TASK-2": 0},
                            done_tasks=frozenset({"TASK-1", "TASK-2"}))
    ps = validate_stage("coding", d, None, ctx)
    assert {(p.code, p.id) for p in ps} == {("missing_owned_file", "TASK-2"), ("no_changes", "TASK-2")}


def test_format_correction_caps_at_20():
    ps = validate_stage("design", docs(**{"design.md": DESIGN.replace("[REQ-1, REQ-9]", "[" + ", ".join(
        f"REQ-{i}" for i in range(20, 60)) + "]")}))
    text = format_correction(ps, "design.md")
    assert text.startswith("Your previous output was rejected.") and len(text.splitlines()) <= 22


def test_review_validation():
    ok = parse_document("---\nid: r\nstage: design\nauthor: Reviewer\nstatus: final\n---\n## Verdict\nverdict: approve\n## Notes\nfine\n")
    assert validate_review(ok) == []
    bad = parse_document("---\nid: r\nstage: design\nauthor: Reviewer\nstatus: final\n---\n## Verdict\nverdict: maybe\n## Notes\n")
    assert "bad_verdict" in codes(validate_review(bad))


def test_des_realized_by_stage_needs_no_task():
    """A DES with realized_by: testing (or documentation) is exempt from the
    TASK-implementation rule, but still counts for REQ coverage; a bad stage
    name is rejected; dropped DES are exempt too."""
    from agent.factory.formats import parse_document
    from agent.factory.validator import validate_stage
    spec = parse_document(
        "---\nid: spec\nstage: requirements\nauthor: Analyst\nstatus: final\nupdated: x\n---\n"
        "## Requirements\n### REQ-1: core\npriority: must\nacceptance: works\n"
        "### REQ-7: docs\npriority: must\nacceptance: documented\n")
    design = parse_document(
        "---\nid: design\nstage: design\nauthor: Architect\nstatus: final\nupdated: x\n---\n## Decisions\n"
        "### DES-1: core\ncovers: [REQ-1]\ninterfaces: none\nbody\n"
        "### DES-2: test approach\ncovers: []\nrealized_by: testing\ninterfaces: none\npytest under tests/\n"
        "### DES-3: docs plan\ncovers: [REQ-7]\nrealized_by: documentation\ninterfaces: none\nREADME and docs/\n")
    tasks = parse_document(
        "---\nid: tasks\nstage: design\nauthor: Architect\nstatus: final\nupdated: x\n---\n## Tasks\n"
        "### TASK-1: core\nimplements: [DES-1]\nreqs: [REQ-1]\nowns: [src/x.py]\ndepends: []\nrole: Developer\n")
    docs = {"spec.md": spec, "design.md": design, "tasks.md": tasks}
    problems = [p for p in validate_stage("design", docs, None, None)
                if p.code != "missing_section"]
    assert problems == [], [f"{p.code} {p.message}" for p in problems]

    bad = parse_document(design_entries := (
        "---\nid: design\n---\n## Decisions\n"
        "### DES-1: core\ncovers: [REQ-1]\ninterfaces: none\nbody\n"
        "### DES-2: x\ncovers: []\nrealized_by: lunch\ninterfaces: none\n"))
    docs2 = {"spec.md": spec, "design.md": bad, "tasks.md": tasks}
    problems2 = [p for p in validate_stage("design", docs2, None, None)]
    assert any(p.code == "bad_realized_by" for p in problems2)
    assert any(p.code == "dropped_req" and p.id == "REQ-7" for p in problems2)
