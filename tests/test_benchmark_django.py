"""The benchmark must be local, scoped, and honest about retrieval failures."""
import json

import pytest

from agent.providers import Response
from agent.providers.fake import FakeProvider
from agent.tools import ToolResult
from scripts import benchmark_django as benchmark


def _workspace(tmp_path):
    package = tmp_path / "django"
    package.mkdir()
    (package / "__init__.py").write_text('VERSION = (5, 2, 3, "final", 0)\n')
    (package / "sample.py").write_text("\ndef sample(): pass")
    return ["--workspace", str(tmp_path)]


def test_retrieval_counts_definition_separately_from_file(tmp_path, monkeypatch, capsys):
    args = _workspace(tmp_path)
    monkeypatch.setattr(benchmark, "_TARGETS", "django/sample.py sample simple example")
    monkeypatch.setattr(benchmark.KnowledgeGraph, "_lookup", lambda self, data, ctx:
                        ToolResult(True, "django/sample.py:2 sample | related: " if data["query"] == "sample"
                                   else "django/sample.py:1  | related: "))
    assert benchmark.main(args + ["--condition", "retrieval"]) == 0
    report = json.loads(capsys.readouterr().out)
    name, description = report["queries"]
    assert report["summary"]["name"]["first"] == 1
    assert report["summary"]["description"]["first"] == 0
    assert name["definition"] and description["file"] and not description["definition"]
    monkeypatch.setattr(benchmark.KnowledgeGraph, "_lookup", lambda *args: ToolResult(False, "offline"))
    with pytest.raises(SystemExit) as failure:
        benchmark.main(args + ["--condition", "retrieval"])
    assert failure.value.code == 2


def test_fresh_targets_are_separate_and_retrieval_only(tmp_path, monkeypatch, capsys):
    args = _workspace(tmp_path) + ["--fresh"]
    assert not ({r.split()[1] for r in benchmark._TARGETS.splitlines()} &
                {r.split()[1] for r in benchmark._FRESH.splitlines()})
    with pytest.raises(SystemExit):
        benchmark.main(args)
    monkeypatch.setattr(benchmark, "_FRESH", "django/sample.py sample separate prompt")
    monkeypatch.setattr(benchmark.KnowledgeGraph, "_lookup", lambda *a:
                        ToolResult(True, "django/sample.py:2 sample | related: "))
    assert benchmark.main(args + ["--condition", "retrieval"]) == 0
    assert json.loads(capsys.readouterr().out)["queries"][1]["query"] == "separate prompt"


def test_benchmark_comparison_disables_mutations(tmp_path, monkeypatch, capsys):
    args = _workspace(tmp_path)
    monkeypatch.setenv("AIVAR_NEO4J_PASSWORD", "fixture")
    monkeypatch.setattr(benchmark, "_QUESTIONS", {"demo": "Find the example."})
    monkeypatch.setattr(benchmark, "_retrieval", lambda graph: {"queries": [{"hits": ["sample"]}]})
    providers = []

    def provider():
        fake = FakeProvider([Response("no action")])
        providers.append(fake)
        return fake

    real = benchmark.FactoryRunner

    def runner(ws, settings, *a, **kwargs):
        assert settings.max_steps == 7 and settings.permissions["read"] == "allow"
        assert all(settings.permissions[k] == "deny" for k in ("write", "edit", "mcp", "shell"))
        return real(ws, settings, *a, **kwargs)

    monkeypatch.setattr(benchmark, "FactoryRunner", runner)
    monkeypatch.setattr(benchmark, "OllamaProvider", provider)
    assert benchmark.main(args) == 0
    rows = [json.loads(s) for s in capsys.readouterr().out.splitlines()[1:]]
    assert [r["condition"] for r in rows] == ["off", "on", "guided"]
    assert rows[0]["prompt"] == rows[1]["prompt"]
    assert rows[2]["prompt"].startswith(benchmark._GUIDE)
    assert ["knowledge" in {t["function"]["name"] for t in p.tools_seen[0]} for p in providers] == [
        False, True, True]


def test_benchmark_rejects_wrong_workspace(tmp_path):
    with pytest.raises(SystemExit) as failure:
        benchmark.main(["--workspace", str(tmp_path)])
    assert failure.value.code == 2


def test_branch_suite_is_distinct_and_repeats_seed(tmp_path, monkeypatch, capsys):
    args = _workspace(tmp_path) + ["--condition", "off", "--seed", "17"]
    seeds = []

    def provider(*, seed):
        seeds.append(seed)
        return FakeProvider([Response("no source"), Response("still no source")])

    monkeypatch.setattr(benchmark, "OllamaProvider", provider)
    for suite in ("original", "branches", "both", "transfer"):
        assert benchmark.main([*args, "--suite", suite]) == 0
        rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert all(r["seed"] == 17 and r["condition"] == "off" for r in rows)
        expected = {"original": benchmark._QUESTIONS, "branches": benchmark._BRANCHES,
                    "both": benchmark._QUESTIONS | benchmark._BRANCHES, "transfer": benchmark._TRANSFER}[suite]
        assert {row["case"]: row["prompt"] for row in rows} == expected
    assert set(benchmark._TRANSFER).isdisjoint(benchmark._QUESTIONS | benchmark._BRANCHES)
    assert seeds == [17] * 20
