"""Slice 10: Reviewer (quality), SecurityAuditor, DevOps and Integrator stages: config, scopes, DAG, validator."""
import pytest
from agent import config
from agent.factory import config as fc
from agent.factory.formats import parse_document
from agent.factory.graph import build_static_nodes
from agent.factory.roles import ROLES, ScopeContext
from agent.factory.scopes import matches
from agent.factory.store import owner_of
from agent.factory.trace import matrix_gaps
from agent.factory.validator import (ValidationContext, acceptance_verdict, blocking_findings,
                                     validate_stage)
from factory_fixtures import DESIGN, DOCS, SPEC, TASKS, TESTS

R = ".factory/runs/20261201-101500-ab12/"
NEW = ("SecurityAuditor", "DevOps", "Integrator")


def fm(stage):
    return f"---\nid: x\nstage: {stage}\nauthor: a\nstatus: final\n---\n"


# ---- config ----
def test_default_profile_has_the_new_stages_after_the_classic_ones():
    assert fc.DEFAULT_STAGES[:6] == fc.CLASSIC_STAGES
    assert fc.DEFAULT_STAGES[6:] == ("quality", "security", "release", "acceptance")
    assert fc.validate_stages(list(fc.DEFAULT_STAGES)) is None
    assert fc.validate_stages(list(fc.CLASSIC_STAGES)) is None


@pytest.mark.parametrize("stages", [
    ["requirements", "design", "quality"],                                  # quality needs coding
    ["requirements", "design", "coding", "release", "quality"],             # release before quality
    ["requirements", "design", "coding", "acceptance", "release"],          # acceptance before release
    ["requirements", "quality", "coding"],
])
def test_new_stages_cannot_be_reordered_past_prerequisites(stages):
    assert fc.validate_stages(stages)


def test_new_stages_can_be_dropped():
    assert fc.validate_stages(["requirements", "design", "coding", "security", "acceptance"]) is None


def test_checkpoints_default_and_configurable():
    assert fc.FactorySettings().checkpoints == {"requirements": True, "design": True}
    assert fc.FactorySettings().checkpoint_enabled("design") and not fc.FactorySettings().checkpoint_enabled("release")
    assert fc.CHECKS["checkpoints"]({"release": True, "acceptance": True})
    assert not fc.CHECKS["checkpoints"]({"deploy": True})


def test_per_role_model_steps_and_token_budget():
    base = config.load_settings(None, {"model": "m"}).settings
    fs = fc.FactorySettings(roles={"SecurityAuditor": {"model": "sec-model", "max_steps": 7, "token_budget": 5000},
                                   "DevOps": {"max_steps": 9}}, token_budget=90000)
    sec = fc.resolve_role_model("SecurityAuditor", fs, base)
    assert (sec.model, sec.max_steps, sec.token_budget) == ("sec-model", 7, 5000)
    assert fc.resolve_role_model("DevOps", fs, base).token_budget is None
    assert fc.resolve_role_model("Integrator", fs, base).max_steps == ROLES["Integrator"].default_max_steps
    assert fc._roles_ok({"Integrator": {"token_budget": 1000}})
    assert not fc._roles_ok({"Integrator": {"token_budget": 10}})
    assert not fc._roles_ok({"Integrator": {"token_budget": True}})
    assert fc.CHECKS["token_budget"](50000) and not fc.CHECKS["token_budget"](5)


def test_default_steps_per_new_role():
    assert {r: ROLES[r].default_max_steps for r in NEW} == {"SecurityAuditor": 12, "DevOps": 15, "Integrator": 12}


def test_workspace_may_set_token_budget_but_not_models(tmp_path):
    fc.save_factory_setting("workspace", "roles.DevOps.token_budget", 20000, tmp_path)
    with pytest.raises(config.ConfigError):
        fc.save_factory_setting("workspace", "roles.DevOps.model", "x", tmp_path)
    with pytest.raises(config.ConfigError):
        fc.save_factory_setting("workspace", "token_budget", 20000, tmp_path)
    fs, warnings = fc.load_factory_settings(tmp_path)
    assert fs.roles["DevOps"]["token_budget"] == 20000 and not warnings


# ---- scopes ----
SCOPE_CTX = ScopeContext("20261201-101500-ab12", ("pkg/a.py",), "quality")
OUT_OF_SCOPE = ["pkg/a.py", "src/app.py", "tests/test_x.py", "docs/a.md", "README.md", ".agent/x", ".git/config",
                R + "spec.md", R + "design.md", R + "tasks.md", R + "tests.md", R + "docs.md",
                R + "status.md", R + "summary.json", "../outside.py"]
OWN = {
    "SecurityAuditor": [R + "security.md", R + "handoffs/security.md"],
    "DevOps": ["CHANGELOG.md", "VERSION", "scripts/run.sh", ".github/workflows/ci.yml", "Dockerfile",
               R + "release.md", R + "handoffs/release.md"],
    "Integrator": [R + "acceptance.md", R + "handoffs/acceptance.md"],
}


@pytest.mark.parametrize("role", NEW)
def test_new_role_writes_only_inside_its_scope(role):
    scope = ROLES[role].scopes(SCOPE_CTX)
    for path in OWN[role]:
        assert matches(scope, path), path
    others = [p for r, ps in OWN.items() if r != role for p in ps if p not in OWN[role]]
    for path in OUT_OF_SCOPE + others:
        assert not matches(scope, path), path


def test_quality_reviewer_scope_depends_on_stage():
    quality = ROLES["Reviewer"].scopes(ScopeContext("20261201-101500-ab12", (), "quality"))
    design = ROLES["Reviewer"].scopes(ScopeContext("20261201-101500-ab12", (), "design"))
    assert matches(quality, R + "code-review.md") and not matches(design, R + "code-review.md")
    for scope in (quality, design):
        assert not matches(scope, "src/app.py") and not matches(scope, R + "security.md")
        assert not matches(scope, R + "spec.md") and not matches(scope, "CHANGELOG.md")
    assert matches(design, R + "reviews/design.md") and not matches(design, R + "reviews/quality.md")


def test_read_only_roles_have_no_edit_or_shell_tools():
    for role in ("SecurityAuditor", "Integrator"):
        assert "run_shell" not in ROLES[role].tools and "edit_file" not in ROLES[role].tools
    assert "run_shell" not in ROLES["DevOps"].tools


def test_developers_cannot_own_devops_files():
    ctx = ScopeContext("20261201-101500-ab12", ("pkg/a.py", "scripts/run.sh", ".github/workflows/ci.yml",
                                                 "CHANGELOG.md", "VERSION"), "coding")
    assert ROLES["Developer"].scopes(ctx) == ("pkg/a.py",)


def test_run_directory_ownership():
    assert owner_of("code-review.md") == "Reviewer" and owner_of("security.md") == "SecurityAuditor"
    assert owner_of("release.md") == "DevOps" and owner_of("acceptance.md") == "Integrator"
    assert owner_of("handoffs/release.md") == "DevOps" and owner_of("handoffs/acceptance.md") == "Integrator"
    assert owner_of("trace.md") == "runtime"


# ---- DAG ----
def by_id(nodes):
    return {n.id: n for n in nodes}


def test_default_dag_edges_and_parallel_start():
    n = by_id(build_static_nodes(fc.DEFAULT_STAGES))
    assert n["quality:review"].deps == ("debugging:gate",) and n["security:audit"].deps == ("debugging:gate",)
    assert n["documentation:final"].deps == ("debugging:gate", "documentation:draft")
    # quality, security and documentation do not wait for each other
    assert "security:gate" not in n["quality:review"].deps and "quality:gate" not in n["documentation:final"].deps
    assert set(n["release"].deps) == {"documentation:gate", "quality:gate", "security:gate"}
    assert n["acceptance:matrix"].deps == ("release:gate",) and n["acceptance"].deps == ("acceptance:matrix",)
    assert n["acceptance:gate"].deps == ("acceptance",)
    assert (n["quality:review"].role, n["security:audit"].role, n["release"].role, n["acceptance"].role) == \
        ("Reviewer", "SecurityAuditor", "DevOps", "Integrator")


def test_dag_is_acyclic_and_orders_follow_the_stage_list():
    nodes = by_id(build_static_nodes(fc.DEFAULT_STAGES))
    state = {}

    def visit(i):
        assert state.get(i) != 1, f"cycle at {i}"
        if state.get(i) == 2:
            return
        state[i] = 1
        for d in nodes[i].deps:
            assert d in nodes, f"{i} depends on unknown {d}"
            visit(d)
        state[i] = 2
    for i in nodes:
        visit(i)
    stages = list(fc.DEFAULT_STAGES)
    assert all(n.order // 1000 == stages.index(n.stage) for n in nodes.values())
    assert nodes["release:gate"].order > nodes["release"].order


def test_dag_with_dropped_stages_falls_back_to_available_gates():
    n = by_id(build_static_nodes(("requirements", "design", "coding", "security", "release", "acceptance")))
    assert n["security:audit"].deps == ("coding:gate",)
    assert n["release"].deps == ("security:gate",)
    n = by_id(build_static_nodes(("requirements", "design", "coding", "acceptance")))
    assert n["acceptance:matrix"].deps == ("coding:gate",)


def test_classic_profile_has_no_new_nodes():
    ids = {n.id for n in build_static_nodes(fc.CLASSIC_STAGES)}
    assert not {"quality:review", "security:audit", "release", "acceptance"} & ids


# ---- validator ----
CODE_REVIEW = fm("quality") + """## Summary
ok
## Findings
### CR-1: Naming
severity: low
file: pkg/counter.py
status: accepted
"""
SECURITY = fm("security") + """## Scan
read all
## Findings
### SEC-1: Path open
severity: medium
category: other
file: pkg/counter.py
status: false_positive
rationale: local tool
"""
RELEASE = fm("release") + """## Release
### REV-1: Release 0.1.0
version: 0.1.0
tag: v0.1.0
"""
ACCEPT = fm("acceptance") + "## Verdict\nverdict: accepted\n## Gaps\nnone\n"


def docs(**over):
    base = {"spec.md": SPEC, "design.md": DESIGN, "tasks.md": TASKS, "tests.md": TESTS, "docs.md": DOCS,
            "code-review.md": CODE_REVIEW, "security.md": SECURITY, "release.md": RELEASE, "acceptance.md": ACCEPT}
    base.update(over)
    return {k: parse_document(v) for k, v in base.items()}


def codes(problems):
    return {p.code for p in problems}


def ctx(**kw):
    return ValidationContext(file_exists=lambda p: p == "pkg/counter.py", **kw)


@pytest.mark.parametrize("stage", ["quality", "security", "release", "acceptance"])
def test_valid_new_stage_artifacts_pass(stage):
    assert validate_stage(stage, docs(), None, ctx()) == []


def test_new_id_prefixes_are_known_and_typed_per_file():
    bad = docs(**{"security.md": SECURITY.replace("SEC-1", "CR-1")})
    assert "bad_id" in codes(validate_stage("security", bad, None, ctx()))
    bad = docs(**{"release.md": RELEASE.replace("REV-1", "REL-1")})
    assert "bad_id" in codes(validate_stage("release", bad, None, ctx()))


def test_missing_sections_and_fields():
    ps = validate_stage("security", docs(**{"security.md": SECURITY.replace("## Scan\nread all\n", "")}), None, ctx())
    assert "missing_section" in codes(ps)
    ps = validate_stage("quality", docs(**{"code-review.md": CODE_REVIEW.replace("severity: low\n", "")}), None, ctx())
    assert any(p.code == "missing_field" and p.id == "CR-1" for p in ps)
    ps = validate_stage("security", docs(**{"security.md": SECURITY.replace("rationale: local tool\n", "")}), None, ctx())
    assert any(p.code == "missing_field" and p.id == "SEC-1" for p in ps)
    assert "missing_section" in codes(validate_stage("acceptance", {}, None, ctx()))


def test_enum_values_and_cited_files():
    ps = validate_stage("security", docs(**{"security.md": SECURITY.replace("category: other", "category: vibes")}), None, ctx())
    assert any(p.code == "bad_value" and "category" in p.message for p in ps)
    ps = validate_stage("quality", docs(**{"code-review.md": CODE_REVIEW.replace("severity: low", "severity: huge")}), None, ctx())
    assert "bad_value" in codes(ps)
    ps = validate_stage("quality", docs(**{"code-review.md": CODE_REVIEW.replace("pkg/counter.py", "pkg/ghost.py")}), None, ctx())
    assert any(p.code == "bad_file" and "does not exist" in p.message for p in ps)
    for hostile in ("/etc/passwd", "../x.py", ".factory/runs/a/spec.md"):
        ps = validate_stage("security", docs(**{"security.md": SECURITY.replace("pkg/counter.py", hostile)}), None, ctx())
        assert "bad_file" in codes(ps), hostile
    # without a file checker (pure use) only the path shape is judged
    assert validate_stage("quality", docs(**{"code-review.md": CODE_REVIEW.replace("pkg/counter.py", "pkg/ghost.py")})) == []


def test_release_version_and_tag():
    ps = validate_stage("release", docs(**{"release.md": RELEASE.replace("0.1.0\ntag", "1.0\ntag")}), None, ctx())
    assert "bad_version" in codes(ps)
    ps = validate_stage("release", docs(**{"release.md": RELEASE.replace("tag: v0.1.0", "tag: 0.1.0")}), None, ctx())
    assert any(p.code == "bad_version" and "v0.1.0" in p.message for p in ps)


def test_acceptance_verdict_must_match_the_matrix():
    gaps = ("REQ-1: no TEST",)
    ps = validate_stage("acceptance", docs(), None, ctx(gaps=gaps))
    assert "acceptance_contradiction" in codes(ps) and "gap_not_reported" in codes(ps)
    honest = ACCEPT.replace("verdict: accepted", "verdict: accepted_with_gaps").replace("none", "REQ-1 has no TEST")
    assert validate_stage("acceptance", docs(**{"acceptance.md": honest}), None, ctx(gaps=gaps)) == []
    assert "bad_verdict" in codes(validate_stage("acceptance", docs(**{"acceptance.md": fm("acceptance") + "## Verdict\nmaybe\n## Gaps\nnone\n"}), None, ctx()))
    assert acceptance_verdict(parse_document(ACCEPT)) == "accepted"
    assert acceptance_verdict(parse_document(honest)) == "accepted_with_gaps"


def test_blocking_findings():
    assert blocking_findings("quality", docs()) == [] and blocking_findings("security", docs()) == []
    high = docs(**{"security.md": SECURITY.replace("severity: medium", "severity: high").replace("false_positive", "open")})
    assert blocking_findings("security", high) == ["SEC-1 is an open high-severity finding"]
    accepted = docs(**{"security.md": SECURITY.replace("severity: medium", "severity: high")})
    assert blocking_findings("security", accepted) == []
    rejected = docs(**{"acceptance.md": ACCEPT.replace("accepted", "rejected")})
    assert blocking_findings("acceptance", rejected) == ["acceptance verdict is rejected"]


def test_matrix_gaps():
    d = docs()
    assert matrix_gaps(d, True) == []
    assert matrix_gaps(d, False) == ["tests: the last test run failed"]
    no_tests = docs(**{"tests.md": TESTS.replace("verifies: [REQ-1]", "verifies: [REQ-2]")})
    assert matrix_gaps(no_tests, True) == ["REQ-1: no TEST"]
    assert matrix_gaps(no_tests, True, expected=("TASK", "DOC")) == []


# ---- runner integration (stub provider, no network) ----
import json  # noqa: E402
import threading  # noqa: E402
from agent.factory import stub_scripts as ss  # noqa: E402
from agent.factory.stub_scripts import script  # noqa: E402
from factory_fixtures import make_runner  # noqa: E402


def events(runner, *names):
    return [e for e in runner.bus.since(0) if e.type in names]


def test_stub_run_exercises_every_new_stage(tmp_path):
    runner, factory = make_runner(tmp_path)
    res = runner.run()
    assert res.outcome == "passed", res.report
    d = runner.store.dir
    for name in ("code-review.md", "security.md", "release.md", "acceptance.md"):
        assert (d / name).exists(), name
    ws = tmp_path / "ws"
    assert (ws / "CHANGELOG.md").exists() and (ws / "VERSION").read_text().strip() == "0.1.0"
    started = [e.stage for e in events(runner, "stage_started")]
    assert started.index("release") > started.index("quality") and started.index("acceptance") > started.index("release")
    assert {c.role for c in factory.created} >= {"SecurityAuditor", "DevOps", "Integrator"}
    summary = json.loads((d / "summary.json").read_text())
    assert summary["stages"] == list(runner.fs.stages)
    assert {"quality", "security", "release", "acceptance"} <= set(summary["stage_seconds"])
    assert events(runner, "acceptance_matrix")[0].data["count"] == 0


def test_quality_and_security_run_in_parallel(tmp_path):
    barrier = threading.Barrier(2, timeout=10)
    hit = set()

    def before(role, node):
        if node in ("quality:review", "security:audit") and node not in hit:
            hit.add(node)
            barrier.wait()   # both agents must be inside a model call at the same time
    runner, _ = make_runner(tmp_path, ss.StubProviderFactory(before_call=before))
    assert runner.run().outcome == "passed" and hit == {"quality:review", "security:audit"}


def test_open_high_security_finding_fails_the_run_and_skips_release(tmp_path):
    runner, factory = make_runner(tmp_path)
    run = f".factory/runs/{runner.store.run_id}/"
    bad = ss.SECURITY_MD.replace("severity: low", "severity: high").replace("status: false_positive", "status: open")
    for n in (1, 2, 3):
        factory.overrides[("SecurityAuditor", "security:audit", n)] = script((run + "security.md", bad, "audit"))
    res = runner.run()
    assert res.outcome == "stage_failed" and any("SEC-1" in w for w in res.warnings)
    assert not (tmp_path / "ws/CHANGELOG.md").exists()
    assert not (runner.store.dir / "acceptance.md").exists()


def test_rejected_acceptance_fails_the_run(tmp_path):
    runner, factory = make_runner(tmp_path)
    run = f".factory/runs/{runner.store.run_id}/"
    factory.overrides[("Integrator", "acceptance", 1)] = script(
        (run + "acceptance.md", ss.ACCEPTANCE_MD.replace("verdict: accepted", "verdict: rejected"), "verdict"))
    res = runner.run()
    assert res.outcome == "stage_failed" and any("rejected" in w for w in res.warnings)


def test_invalid_security_artifact_is_corrected_once(tmp_path):
    runner, factory = make_runner(tmp_path)
    run = f".factory/runs/{runner.store.run_id}/"
    factory.overrides[("SecurityAuditor", "security:audit", 1)] = script(
        (run + "security.md", ss.SECURITY_MD.replace("file: textstats/cli.py", "file: textstats/ghost.py"), "audit"))
    assert runner.run().outcome == "passed"
    assert [c.author_run for c in factory.created if c.role == "SecurityAuditor"] == [1, 2]
    assert any(not e.data["ok"] for e in events(runner, "validation") if e.stage == "security")


def test_role_cannot_write_outside_its_scope_in_a_run(tmp_path):
    runner, factory = make_runner(tmp_path)
    run = f".factory/runs/{runner.store.run_id}/"
    factory.overrides[("SecurityAuditor", "security:audit", 1)] = script(
        ("textstats/cli.py", "print('pwned')\n", "fix it myself"),
        (run + "spec.md", "x", "rewrite the spec"),
        (run + "security.md", ss.SECURITY_MD, "audit"))
    assert runner.run().outcome == "passed"
    assert "pwned" not in (tmp_path / "ws/textstats/cli.py").read_text()
    assert len(events(runner, "scope_violation")) >= 1


def test_checkpoint_after_a_new_stage_when_configured(tmp_path):
    runner, _ = make_runner(tmp_path, fs_over={"checkpoints": {"requirements": True, "design": True, "release": True}})
    res = runner.run()
    assert res.outcome == "passed"
    stages = [e.stage for e in runner.bus.since(0) if e.type.startswith("checkpoint")]
    assert "release" in stages and "acceptance" not in stages


def test_role_token_budget_stops_the_agent(tmp_path):
    runner, _ = make_runner(tmp_path, fs_over={"roles": {"DevOps": {"token_budget": 1000}}})
    # the stub reports 60 tokens per step; pre-load the recorder so the budget is already spent
    runner.recorder.tokens["DevOps"] = 1000
    res = runner.run()
    assert res.outcome == "stage_failed" and any("token budget exceeded for DevOps" in w for w in res.warnings)
    assert json.loads((runner.store.dir / "summary.json").read_text())["token_budgets"]["per_role"] == {"DevOps": 1000}


def test_run_token_budget_stops_the_run(tmp_path):
    runner, _ = make_runner(tmp_path, fs_over={"token_budget": 1000})
    res = runner.run()
    assert res.outcome == "stage_failed" and any("token budget exceeded for run" in w for w in res.warnings)


def test_budget_warns_at_eighty_percent(tmp_path):
    runner, _ = make_runner(tmp_path, fs_over={"roles": {"Integrator": {"token_budget": 5000}}})
    runner.recorder.tokens["Integrator"] = 4100
    assert runner.run().outcome == "passed"
    assert any("token budget for Integrator is at" in str(e.data.get("message")) for e in events(runner, "warning"))


def test_iter_files_skips_transient_tmp_and_tolerates_vanishing(tmp_path, monkeypatch):
    from agent.factory.delivery import iter_files
    (tmp_path / "README.md").write_text("# demo\n")
    (tmp_path / "csv2json").mkdir()
    (tmp_path / "csv2json" / "cli.py").write_text("x = 1\n")
    (tmp_path / "README.md.tmp.2307.991").write_text("transient")
    (tmp_path / "notes.tmp").write_text("transient")
    files = {p.relative_to(tmp_path).as_posix() for p in iter_files(tmp_path)}
    assert "README.md" in files and "csv2json/cli.py" in files
    assert not any(".tmp" in f for f in files)

    # a file that vanishes between is_file/is_symlink and stat must be skipped, not crash
    import pathlib
    (tmp_path / "ghost.md").write_text("here then gone")
    real_is_file = pathlib.Path.is_file

    def ghost_is_file(self):
        return True if self.name == "ghost.md" else real_is_file(self)
    monkeypatch.setattr(pathlib.Path, "is_file", ghost_is_file)
    real_stat = pathlib.Path.stat

    def vanishing_stat(self, **kw):
        if self.name == "ghost.md":
            raise FileNotFoundError(str(self))
        return real_stat(self, **kw)
    monkeypatch.setattr(pathlib.Path, "stat", vanishing_stat)
    listed = iter_files(tmp_path)
    assert listed is not None  # must not raise
    assert not any(p.name == "ghost.md" for p in listed)
