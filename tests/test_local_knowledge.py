import json

import httpx
import pytest

from agent.factory.knowledge import (
    KnowledgeGraph,
    _parts,
    _references,
    _source,
    _vector,
)
from agent.providers import ProviderError
from agent.providers.ollama import (
    MODEL,
    THINKING_MODEL,
    WINDOW,
    OllamaProvider,
    _available,
    _cost,
)
from agent.workspace import Workspace


def transport(monkeypatch, handler):
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))


def test_ollama_tool_exchange(monkeypatch):
    def handle(req):
        data = json.loads(req.content)
        assert req.url.host == "127.0.0.1" and "authorization" not in req.headers
        assert data["model"] == MODEL and data["options"]["num_ctx"] == WINDOW
        assert "think" not in data
        assert "seed" not in data["options"]
        assert data["messages"][-1]["tool_name"] == "read_file"
        assert data["messages"][0]["tool_calls"][0]["function"]["arguments"] == {"path": "sample.py"}
        return httpx.Response(200, json={"message": {"tool_calls": [
            {"function": {"name": "list_dir", "arguments": {}}}]}, "prompt_eval_count": 15, "eval_count": 3})
    transport(monkeypatch, handle)
    result = OllamaProvider().complete([
        {"role": "assistant", "tool_calls": [{"id": "t", "function": {
            "name": "read_file", "arguments": '{"path": "sample.py"}'}}]},
        {"role": "tool", "content": "result", "tool_call_id": "t"}], [])
    assert result.usage_total_tokens == 18 and result.tool_calls[0].name == "list_dir"


@pytest.mark.parametrize("path,source,repair", [
    ("a.py", r"class Example:\n    def run(self):\n        return 1", True),
    ("a.py", r"def run():\n    raise RuntimeError()\n", True),
    ("a.txt", r"def run():\n    pass\n", False),
    ("a.py", r"def run():\n    return (\n", False),
    ("a.py", r"def run():\n    return 'a\nb'\n", False),
    ("a.py", r"def run():\n    return '''a\nb'''\n", False),
    ("a.py", "def run():\n    return 'a\\nb\\nc'", False),
    ("a.py", r"example = 'a\nb\nc'", False),
])
def test_local_python_newlines_before_tool_approval(monkeypatch, path, source, repair):
    fn = {"name": "write_file", "arguments": {"path": path, "content": source}}
    transport(monkeypatch, lambda _: httpx.Response(200, json={
        "message": {"tool_calls": [{"function": fn}]}}))
    provider = OllamaProvider()
    call, = provider.complete([], []).tool_calls
    assert call.arguments["content"] == (source.replace(r"\n", "\n") if repair else source)
    assert json.loads(call.raw_arguments) == call.arguments
    assert provider.last_budget.get("normalized_newlines", False) is repair


def test_ollama_explicit_seed_keeps_model_and_budget(monkeypatch):
    def handle(req):
        payload = json.loads(req.content)
        assert payload["model"] == MODEL
        assert payload["options"] == {"num_ctx": WINDOW, "num_predict": _available(WINDOW, []) - _cost([]),
                                      "seed": 0}
        return httpx.Response(200, json={"message": {"content": "ok"}})

    transport(monkeypatch, handle)
    assert OllamaProvider(seed=0).complete([], []).text == "ok"
    for invalid in (True, -1, 2**31, "17"):
        with pytest.raises(ValueError, match="seed"):
            OllamaProvider(seed=invalid)


def test_generation_uses_remaining_window_and_discards_private_thinking(monkeypatch):
    sent = []

    def handle(req):
        payload = json.loads(req.content)
        sent.append(payload)
        assert payload["model"] == THINKING_MODEL and payload["think"] is True
        return httpx.Response(200, json={"message": {"content": "done", "thinking": "private text"},
                                         "prompt_eval_count": 42, "eval_count": 1030})

    transport(monkeypatch, handle)
    provider = OllamaProvider(thinking=True)
    prompt = [{"role": "user", "content": "Implement this."}]
    tools = [{"type": "function", "function": {"name": "inspect"}}]
    for messages, schemas in [(prompt, []), (prompt, tools), (prompt * 40, tools)]:
        reply = provider.complete(messages, schemas)
        assert reply.text == "done" and reply.usage_total_tokens == 1072
        assert provider.last_budget["thinking"] is True
        assert "private text" not in str(provider.last_budget)
    limits = [p["options"]["num_predict"] for p in sent]
    assert 768 < limits[2] < limits[1] < limits[0] < WINDOW
    with pytest.raises(ProviderError, match="context full"):
        provider.complete([{"role": "user", "content": "界" * WINDOW}], [])
    with pytest.raises(ProviderError, match="window"):
        provider.complete([], [], window=WINDOW + 1)
    with pytest.raises(TypeError, match="boolean"):
        OllamaProvider(thinking="0")
    assert provider.last_budget == {}
    assert len(sent) == 3


def test_slow_generation_is_distinct_from_an_offline_server(monkeypatch):
    def slow(req):
        raise httpx.ReadTimeout("slow", request=req)

    transport(monkeypatch, slow)
    with pytest.raises(ProviderError, match="generation timed out"):
        OllamaProvider().complete([], [])


def test_incomplete_tool_call_is_never_applied(monkeypatch):
    transport(monkeypatch, lambda req: httpx.Response(200, json={
        "message": {"tool_calls": [{"function": {"name": "write_file", "arguments": {}}}]},
        "done_reason": "length", "eval_count": 3021}))
    provider = OllamaProvider()
    with pytest.raises(ProviderError, match="limit"):
        provider.complete([], [])
    assert provider.last_budget["generated"] == 3021


def test_native_thinking_honors_smaller_workspace_budget(tmp_path, monkeypatch):
    from dataclasses import replace

    from agent import config
    from agent.factory.runner import FactoryRunner

    def handle(req):
        payload = json.loads(req.content)
        assert payload["model"] == THINKING_MODEL and payload["think"]
        assert payload["options"]["num_ctx"] == 4096
        return httpx.Response(200, json={"message": {"content": "ok", "thinking": "private text"},
                                         "prompt_eval_count": 800, "eval_count": 1050})

    transport(monkeypatch, handle)
    monkeypatch.setenv("AIVAR_THINK", "1")
    monkeypatch.delenv("AIVAR_NEO4J_PASSWORD", raising=False)
    settings = replace(config.load_settings(tmp_path).settings, context_budget_tokens=4096)
    runner = FactoryRunner(Workspace.validate(str(tmp_path)), settings, confirm=lambda _: "no", session_allow=set())
    assert runner.run("Answer briefly.").outcome == "answered"
    summary = json.loads((runner.store.path / "summary.json").read_text())
    assert summary["model"] == THINKING_MODEL and summary["tokens"] == 1850
    budget, = summary["budgets"]
    assert budget["thinking"] and 1050 < budget["reply_limit"] < 4096
    assert "private text" not in str(summary)


@pytest.mark.parametrize("code,data", [(404, {}), (500, {}), (200, {"message": {}}),
                                      (200, {"done_reason": "length"}), (200, {"message": {"tool_calls": [None]}})])
def test_ollama_errors(monkeypatch, code, data):
    transport(monkeypatch, lambda req: httpx.Response(code, json=data))
    with pytest.raises(ProviderError):
        OllamaProvider().complete([], [])


def test_vector_and_python_symbols():
    assert _vector("read_file") == _vector("readFile")
    parts, imports = _parts("a.py", "from app import run\nasync def readFile(): pass")
    assert imports == ["app"] and parts[0]["name"] == "readFile" and parts[0]["line"] == 2
    assert len(parts[0]["vector"]) == 512
    assert _parts("a.py", "") == ([], [])
    assert _parts("a.py", "def broken(")[0][0]["name"] == ""


def test_search_indexes_owner_and_docs_without_copying_string_literals():
    rows, _ = _parts("shop/cart.py", '''class Basket:
    def total_price(self, discount):
        """Calculate the subtotal after tax."""
        return "private_literal"
''')
    owner, method, chunk = rows
    assert owner["top"] and not method["top"] and "search" not in chunk
    assert {"shop", "basket", "total", "subtotal", "discount"} <= set(owner["search"].split())
    assert "subtotal" in method["search"] and "literal" not in owner["search"]


def test_description_fuses_current_hits_and_shares_excerpt_space(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    hits = []
    for n in range(4):
        path, name = f"part{n}.py", f"entry{n}"
        (tmp_path / path).write_text(f"def {name}():\n" + "    pass\n" * 300)
        hits.append([path, _source(graph.ws, path)[0], 1, name, True, 4 - n, 2.0, 40, 1])
    hits[0][1] = "stale"
    seen = []

    def query(statement, **params):
        if "db.index.fulltext" in statement:
            assert params["index"] == "aivar_text_" + graph.key
            assert "order" not in statement and params["query"] == '"order" OR "ship"'
            seen.append(params)
            return hits + [[*hits[1][:-1], None]]
        return [[*hits[2][:4], [], 0.9]]

    monkeypatch.setattr(graph, "_query", query)
    lookup = graph.tool().run
    result = lookup({"query": 'ship +order:* "OR"'}, None)
    assert result.ok and len(result.content) <= 2800 and result.content.count("related: candidate") == 3
    assert result.content.startswith("part1.py:1") and "part0" not in result.content
    assert len(graph.last_candidates) == 3
    assert lookup({"query": "entry2"}, None).ok and len(seen) == 1
    assert not lookup({"query": ""}, None).ok and not graph.last_candidates


def test_reference_resolution_requires_unambiguous_uses():
    code = """from .billing import invoice as create, unused
import app.price as pricing
from app.other import hidden
def run(hidden):
    return create(pricing.rate(), hidden())
"""
    assert _references("app/handler.py", code)[1] == {("app/billing", "invoice"), ("app/price", "rate")}
    assert _references("app/a.py", "from a import x\nfrom b import x\nx()")[1] == set()
    assert _references("a.py", "def invalid(") == ({}, set())


def test_reference_ranking_and_expansion_verify_sources(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop/__init__.py").write_text("from .prices import total as calc")
    (tmp_path / "shop/prices.py").write_text("def total(): pass")
    digest = _source(graph.ws, "shop/prices.py")[0]
    gate = _source(graph.ws, "shop/__init__.py")[0]
    files, ranked = {}, []
    for i in range(4):
        path = f"caller{i}.py"
        (tmp_path / path).write_text("from shop import calc\ncalc()")
        current, source = _source(graph.ws, path)
        files[path] = current, source.splitlines()
        ranked.append((1 / (i + 1), path, 1, "entry", [], files[path][1]))

    def query(statement, **params):
        assert "ws:$ws" in statement and "digest:ref[3]" in statement
        assert params["targets"] == [["shop/prices.py", "total", "shop/__init__.py", gate, "shop", "calc"]]
        return [["shop/prices.py", digest, 1, "total", 2, 1, "shop", "calc"]]

    monkeypatch.setattr(graph, "_query", query)
    result = graph._rerank("calculate price", ranked, files.copy())
    assert result[0][1] == "caller0.py" and result[1][3] == "total"
    existing = ranked + [result[1]]
    files["shop/prices.py"] = digest, result[1][-1]
    reranked = graph._rerank("calculate price", existing, files)
    assert len(reranked) == 5 and reranked[1][3] == "total"
    files.pop("shop/prices.py")
    (tmp_path / "shop/prices.py").write_text("def replacement(): pass")
    assert len(graph._rerank("calculate price", ranked, files.copy())) == 4

    def offline(*args, **kwargs):
        raise ValueError("reference lookup failed")

    monkeypatch.setattr(graph, "_rerank", offline)
    path, (current, _) = next(iter(files.items()))
    monkeypatch.setattr(graph, "_query", lambda statement, **params:
                        [[path, current, 1, "entry", True, 1, 2.0, 4, 1]] if "fulltext" in statement else [])
    assert graph.tool().run({"query": "calculate price"}, None).content.startswith(path)


def test_scoped_search_checks_current_content(tmp_path, monkeypatch):
    ws = Workspace.validate(str(tmp_path))
    graph = KnowledgeGraph(ws)
    code = tmp_path / "a.py"
    code.write_text("def foo(): pass")
    (tmp_path / "link.py").symlink_to(code)
    assert not _source(ws, "link.py") and not _source(ws, "../a.py")
    digest, _ = _source(ws, "a.py")
    monkeypatch.setenv("AIVAR_NEO4J_PASSWORD", "fixture")
    def handle(request):
        data = json.loads(request.content)
        assert data["parameters"]["ws"] == graph.key
        assert data["parameters"]["index"] == graph.index
        return httpx.Response(202, json={"data": {"values": [["a.py", digest, 1, "foo", ["b.py"], 0.9]]}})
    transport(monkeypatch, handle)
    tool = graph.tool()
    assert not tool.run({"query": ""}, None).ok
    assert "a.py:1 foo | related: b.py" in tool.run({"query": "foo"}, None).content
    code.write_text("unindexed")
    assert "No current matches" in tool.run({"query": "foo"}, None).content
    monkeypatch.delenv("AIVAR_NEO4J_PASSWORD")
    assert not tool.run({"query": "foo"}, None).ok


def test_incremental_sync_and_failure(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    (tmp_path / "app.py").write_text("import utils")
    (tmp_path / ".env").write_text("ignore")
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "x.py").write_text("ignore")
    (tmp_path / "secrets.py").write_text("ignore")
    with pytest.raises(ValueError):
        graph.sync()
    monkeypatch.setenv("AIVAR_NEO4J_PASSWORD", "fixture")
    queries = []
    def handle(request):
        data = json.loads(request.content)
        queries.append(data)
        rows = [["missing.py", "old", "missing", [], None]] if "RETURN f.path,f.digest" in data["statement"] else []
        return httpx.Response(202, json={"data": {"values": rows}})
    transport(monkeypatch, handle)
    assert graph.sync() == (1, 1)
    assert any(f"CREATE FULLTEXT INDEX {graph.text_index}" in q["statement"] and
               graph.label in q["statement"] for q in queries)
    assert [q["parameters"]["path"] for q in queries if "path" in q["parameters"]] == ["app.py"]
    transport(monkeypatch, lambda req: httpx.Response(202, json={"errors": [{"message": "do not echo"}]}))
    with pytest.raises(ValueError, match="Neo4j query failed"):
        graph.sync()


def test_hybrid_lookup_pins_exact_names_and_reranks_lexical_hits(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    rows = []
    for name, score in [("unrelated", .99), ("load_config", .01), ("load_config_file", .9)]:
        path = name + ".py"
        (tmp_path / path).write_text(f"def {name}(): pass")
        rows.append([path, _source(graph.ws, path)[0], 1, name, [], score])

    def query(statement, **params):
        if "db.index.fulltext" in statement:
            assert params["index"] == graph.text_index
            raise ValueError("old index")
        assert "UNION ALL" in statement and "load_config" not in statement
        assert len(params["vector"]) == 512
        return rows

    monkeypatch.setattr(graph, "_query", query)
    tool = graph.tool()
    assert tool.run({"query": "App.load_config"}, None).content.startswith("load_config.py:1")
    assert tool.run({"query": "load config file"}, None).content.startswith("load_config_file.py:1")
    assert tool.run({"query": "xyz"}, None).content.startswith("unrelated.py:1")
    for invalid in (None, " ", "☀", "a" * 301):
        assert not tool.run({"query": invalid}, None).ok
    rows[0] = ["invalid"]
    assert not tool.run({"query": "load_config"}, None).ok


def test_knowledge_supplies_method_and_its_own_helper(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    (tmp_path / "a.py").write_text(
        "class A:\n    def check(self): return False\n"
        "class B:\n    def run(self):\n        return self.check()\n"
        "    def check(self):\n        return True\n")
    digest = _source(graph.ws, "a.py")[0]
    monkeypatch.setattr(graph, "_query", lambda *a, **kw: [["a.py", digest, 4, "run", [], 1]])
    text = graph.tool().run({"query": "B.run"}, None).content
    assert "5\t        return self.check()" in text and "7\t        return True" in text
    assert "return False" not in text


def test_method_lookup_checks_the_actual_class(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    (tmp_path / "store.py").write_text(
        "class Base:\n    def open(self): return 'default'\n"
        "class Derived(Base):\n    def open(self): return 'custom'\n")
    digest = _source(graph.ws, "store.py")[0]
    rows = [["store.py", digest, 2, "open", [], 1.0], ["store.py", digest, 4, "open", [], 0.0]]
    monkeypatch.setattr(graph, "_query", lambda *a, **kw: rows)
    tool = graph.tool()
    assert tool.run({"query": "pkg.Derived.open"}, None).content.startswith("store.py:4 open")
    assert tool.run({"query": "Base.open"}, None).content.startswith("store.py:2 open")
    assert tool.run({"query": "open"}, None).content.startswith("store.py:2 open")


def test_exception_note_covers_only_visible_try_body(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    source = ["def load(value):", "    try:", "        return first(value)",
              "    except ValueError:", "        return second(value)"]
    monkeypatch.setattr(graph, "_ranked", lambda *a: [(1, "a.py", 1, "load", [], source)])
    text = graph.tool().run({"query": "load"}, None).content
    assert "handlers starting at 4 cover the try body at 3-3 only" in text
    source[2:2] = ["        value += 1"] * 200
    partial = graph.tool().run({"query": "load"}, None).content
    assert "partial" in partial and "Exception scope" not in partial
    source[:] = ["def load():", "    try:", "        return 3", "    finally:", "        close()"]
    assert "Exception scope" not in graph.tool().run({"query": "load"}, None).content


def test_larger_window_recovers_the_end_of_a_long_function(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from agent.tools import ToolContext

    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    source = ["def load(value):", "    try:", *(["        value += 1"] * 120),
              "        return int(value)", "    except ValueError:", "        return None"]
    monkeypatch.setattr(graph, "_ranked", lambda *a: [(1, "a.py", 1, "load", [], source)])
    settings = SimpleNamespace(context_budget_tokens=4096, output_limit_chars=8000)
    ctx = ToolContext(graph.ws, settings)
    query = {"query": "load"}
    assert "[partial," in graph.tool().run(query, ctx).content
    settings.context_budget_tokens = WINDOW
    text = graph.tool().run(query, ctx).content
    assert "return None" in text and "Exception scope" in text
    settings.output_limit_chars = 500
    assert "[partial," in graph.tool().run(query, ctx).content


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("gap", ["", "  ", "hidden = True"])
def test_method_separators_are_observed_only_if_blank(tmp_path, monkeypatch, first, gap):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    caller, callee = "def run(): return check()", "def check(): return 1"
    rows = [caller, gap, callee] if first else [callee, gap, caller]
    (tmp_path / "a.py").write_text("\n".join(rows))
    digest = _source(graph.ws, "a.py")[0]
    monkeypatch.setattr(graph, "_query", lambda *a, **kw: [["a.py", digest, 1 if first else 3, "run", [], 1]])
    text = graph.tool().run({"query": "run"}, None).content
    assert caller in text and callee in text
    assert ("2\t" in text) == (not gap.strip())
    assert "hidden" not in text


def test_knowledge_import_alias_and_stale_dependency(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    (tmp_path / "a.py").write_text("from pkg import ops as api\ndef run(): return api.work()")
    (tmp_path / "pkg").mkdir()
    helper = tmp_path / "pkg" / "ops.py"
    helper.write_text("def work(): return 42")
    digest = _source(graph.ws, "pkg/ops.py")[0]

    def query(statement, **params):
        if "paths" in params:
            assert "pkg/ops.py" in params["paths"] and params["name"] == "work"
            return [["pkg/ops.py", digest, 1]]
        return [["a.py", _source(graph.ws, "a.py")[0], 2, "run", [], 1]]

    monkeypatch.setattr(graph, "_query", query)
    assert "return 42" in graph.tool().run({"query": "run"}, None).content
    helper.write_text("def work(): return 43")
    assert "pkg/ops.py" not in graph.tool().run({"query": "run"}, None).content
    (tmp_path / "a.py").write_text("import pkg\ndef run():\n" + "    x = 1\n" * 600)
    text = graph.tool().run({"query": "run"}, None).content
    assert len(text) <= 2800 and "[partial, read_file lines" in text


def test_lookup_includes_only_current_importing_exception_example(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    source = ["def read_value(s):", "    try: return int(s)", "    except ValueError: return None"]
    monkeypatch.setattr(graph, "_ranked", lambda *a: [(1, "parser.py", 1, "read_value", [], source)])
    test = tmp_path / "test_parser.py"
    text = "from parser import read_value as parse\ndef test_read_value():\n    assert parse('') is None"
    test.write_text(text)
    digest = _source(graph.ws, test.name)[0]

    def query(statement, **params):
        assert "IMPORTS" in statement and params == {"path": "parser.py", "test": "test_read_value"}
        return [[test.name, digest, 2]]

    monkeypatch.setattr(graph, "_query", query)
    lookup = graph.tool().run
    result = lookup({"query": "read_value"}, None).content
    assert "test_parser.py:2 test_read_value | related: test example (not run)" in result
    assert "3\t    assert parse('') is None" in result
    for modified in (text + "\n# changed", text.replace("parser import", "another import"),
                     text.replace("parse('')", "other('')"), text + "\n    " + "x" * 2000):
        test.write_text(modified)
        if "changed" not in modified:
            digest = _source(graph.ws, test.name)[0]
        assert "test_parser.py" not in lookup({"query": "read_value"}, None).content

    def unavailable(*args, **kwargs):
        raise ValueError("offline")

    monkeypatch.setattr(graph, "_query", unavailable)
    assert "return int(s)" in lookup({"query": "read_value"}, None).content


def test_sync_only_rewires_affected_files_and_late_targets(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    (tmp_path / "a.py").write_text("import b")
    files = {}
    writes = []

    def query(statement, **params):
        if "RETURN f.path,f.digest" in statement:
            return list(files.values())
        if "path" in params:
            files[params["path"]] = [params[k] for k in ("path", "digest", "module", "imports", "version")]
            writes.append((statement, params))
        else:
            assert "IMPORTS" not in statement
        return []

    monkeypatch.setattr(graph, "_query", query)
    assert graph.sync() == (1, 0)
    assert graph.sync() == (0, 0) and len(writes) == 1
    files["a.py"][-1] = None  # An unchanged file from before full-text indexing.
    assert graph.sync() == (1, 0) and graph.sync() == (0, 0)
    (tmp_path / "b.py").write_text("import a")
    assert graph.sync() == (1, 0)
    assert writes[-1][1]["incoming"] == writes[-1][1]["outgoing"] == ["a.py"]
    (tmp_path / "a.py").write_text("import b\nx = 1")
    assert graph.sync() == (1, 0) and "IMPORTS" not in writes[-1][0]
    (tmp_path / "a.py").write_text("x = 2")
    assert graph.sync() == (1, 0)
    assert "DELETE r" in writes[-1][0] and writes[-1][1]["outgoing"] == []


def test_usage_context_preserves_annotations_and_only_current_calls(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    source = ["def read_value(s: str) -> int:", "    return int(s)"]
    files = {"test_api.py": "from api import read_value as parse\nassert parse('1') == 1",
             "app.py": "import api as lib\nvalue: int = lib.read_value('3')",
             "other.py": "from api import read_value\ndef demo(read_value): return read_value('wrong')",
             "stale.py": "from api import read_value\nassert read_value('old')"}
    for path, text in files.items():
        (tmp_path / path).write_text(text)
    rows = [[path, _source(graph.ws, path)[0]] for path in files]
    (tmp_path / "stale.py").write_text("from api import read_value\nassert read_value('new')")
    monkeypatch.setattr(graph, "_ranked", lambda *a: [(1, "api.py", 1, "read_value", list(files), source)])

    def query(statement, **params):
        assert "<-[:IMPORTS]" in statement and params == {"path": "api.py"}
        return rows

    monkeypatch.setattr(graph, "_query", query)
    result = graph.tool().run({"query": "read_value"}, None).content
    assert "called as parse" in result and "called as lib.read_value" in result
    assert "s: str) -> int" in result and "test example (not run)" in result
    assert "2\tassert parse('1') == 1" in result and "2\tvalue: int = lib.read_value('3')" in result
    assert "wrong" not in result and "'new'" not in result and len(result) <= 2800
    monkeypatch.setattr(graph, "_query", lambda *a, **kw: (_ for _ in ()).throw(ValueError()))
    assert "return int(s)" in graph.tool().run({"query": "read_value"}, None).content


def test_same_module_caller_without_imports(tmp_path, monkeypatch):
    graph = KnowledgeGraph(Workspace.validate(str(tmp_path)))
    source = ["def add_one(x): return x+1", "def run():", "    return add_one(4)"]
    monkeypatch.setattr(graph, "_ranked", lambda *a: [(1, "api.py", 1, "add_one", [], source)])
    result = graph.tool().run({"query": "add_one"}, None).content
    assert "3\t    return add_one(4)" in result and "usage (not run)" in result
