"""Read-only, local Django 5.2.3 benchmark. Answer correctness requires source review."""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import replace
from statistics import median
from time import perf_counter

from agent import config
from agent.factory.knowledge import KnowledgeGraph
from agent.factory.runner import FactoryRunner
from agent.providers.ollama import MODEL, OllamaProvider
from agent.workspace import Workspace, WorkspaceError

_TARGETS = """django/core/paginator.py Paginator split a collection of results into numbered pages
django/template/loader.py render_to_string turn a template name and context into text
django/shortcuts.py get_object_or_404 fetch a database row or return an HTTP not found error
django/utils/text.py slugify convert text to a URL friendly lowercase string
django/db/models/query.py QuerySet chain filters and evaluate database rows lazily
django/test/client.py Client simulate HTTP requests in unit tests
django/forms/forms.py BaseForm shared logic for validating submitted fields
django/urls/resolvers.py ResolverMatch store the matched view and arguments for a URL
django/core/cache/backends/base.py BaseCache common interface for caching backends
django/core/management/base.py BaseCommand parent class for custom management commands
django/db/migrations/executor.py MigrationExecutor plan and apply database schema changes
django/template/response.py TemplateResponse defer rendering an HTTP response until later
django/core/files/storage/filesystem.py FileSystemStorage save uploaded files on the local disk
django/urls/resolvers.py URLResolver resolve paths against nested URL patterns
django/forms/models.py ModelFormMetaclass generate form fields from model metadata"""

_FRESH = """django/core/mail/message.py EmailMessage compose an outgoing message with attachments and recipients
django/http/request.py QueryDict keep repeated values for the same query parameter
django/utils/html.py escape prevent special characters from becoming HTML markup
django/db/transaction.py Atomic wrap a block in a database transaction with rollback on exceptions
django/contrib/auth/hashers.py check_password verify a supplied password against the stored hash
django/urls/base.py reverse build a URL from a named view and keyword arguments
django/core/signing.py TimestampSigner attach a timestamp to signed data and enforce expiration
django/template/base.py Lexer split a template into text variables and tags
django/views/generic/base.py View dispatch incoming requests by HTTP method
django/utils/encoding.py force_str convert byte sequences to strings with an encoding
django/middleware/csrf.py CsrfViewMiddleware reject requests with a missing or incorrect cross site forgery token
django/db/models/deletion.py Collector gather related objects before cascading a delete
django/core/validators.py EmailValidator validate an email address and its domain
django/core/files/uploadhandler.py MemoryFileUploadHandler keep small uploaded files in memory
django/utils/functional.py cached_property compute an attribute once and reuse the cached result"""

_QUESTIONS = {
    "page": "Inspect the source. In Django's Paginator.get_page, what happens for a non-integer page number and a number below 1? Cite the implementation file and exact lines. Keep it under 60 words. Read only.",
    "render": "Trace Django's render() shortcut into render_to_string(). Which loader function is used for a list of template names versus a single name? Cite both implementation files with lines. Under 70 words. Read only.",
    "migration": "Inspect Django's MigrationExecutor.migration_plan. What does clean_start change about the initial applied migrations? Cite the implementation file and lines. Under 55 words. Read only.",
    "slug": "Where does Django turn text into a lowercase URL slug? Find the underlying utility, not its template filter. Which Unicode normalization forms are used with and without Unicode enabled? Cite the file and lines. Under 55 words. Read only.",
}
_BRANCHES = {
    "date": ("Inspect Django's parse_date. What happens for 'not-a-date' versus '2024-02-31'? "
             "Cite the implementation file and lines. Under 60 words. Read only."),
    "etags": ("Inspect Django's parse_etags. What does it return for a whitespace-padded wildcard "
              "and for a comma-separated header with valid and invalid entries? Cite the file and lines. "
              "Under 60 words. Read only."),
    "timezone": ("Inspect Django's timezone.localtime. Which defaults are used when neither argument "
                 "is supplied? What happens for a naive datetime? Cite the file and lines. "
                 "Under 60 words. Read only."),
    "storage": ("Trace FileSystemStorage.is_name_available. When overwriting is enabled, what happens "
                "to an existing name within the length limit and one exceeding it? Where does the method "
                "delegate otherwise? Cite the implementation file and lines. Under 65 words. Read only."),
}
_TRANSFER = {
    "filename": ("Inspect Django's get_valid_filename. What happens for '  my file.txt  ' and '..'? "
                 "Cite the implementation file and lines. Under 60 words. Read only."),
    "aware": ("Inspect Django's make_aware. Which timezone is used by default, and what happens "
              "if the value is already aware? Cite the file and lines. Under 60 words. Read only."),
    "http_date": ("Inspect Django's parse_http_date_safe. Which function does it call and what does "
                  "it return when that call raises ValueError? Cite the file and lines. Under 60 words. Read only."),
    "domain": ("Inspect Django's is_same_domain. What happens for an empty pattern? Does '.example.com' "
               "match both 'example.com' and 'app.example.com'? Cite the file and lines. Under 60 words. Read only."),
}
_GUIDE = "Start with the knowledge tool using a short identifier, then read the relevant source lines before answering. "


def _retrieval(graph, targets=None):
    lookup = graph.tool()
    rows = []
    for entry in (_TARGETS if targets is None else targets).splitlines():
        path, name, description = entry.split(" ", 2)
        source = graph.ws.resolve(path).read_text(encoding="utf-8")
        match = re.search(r"^(?:class|def) " + re.escape(name) + r"\b", source, re.MULTILINE)
        if not match:
            raise ValueError(f"Expected {name} in {path}. Check the Django version.")
        expected = (path, str(source.count("\n", 0, match.start()) + 1), name)
        for kind, query in (("name", name), ("description", description)):
            start = perf_counter()
            result = lookup.run({"query": query}, None)
            elapsed = round(1000 * (perf_counter() - start), 2)
            if not result.ok:
                raise ValueError(result.content)
            hits = re.findall(r"^(\S+):(\d+) (\w*) \| related:", result.content, re.MULTILINE)[:3]
            rows.append({"kind": kind, "name": name, "query": query, "ms": elapsed, "hits": hits,
                         "first": hits[:1] == [expected], "candidate": expected in graph.last_candidates,
                         "definition": expected in hits, "file": any(p == path for p, _, _ in hits)})
    summary = {}
    for kind in ("name", "description"):
        subset = [r for r in rows if r["kind"] == kind]
        summary[kind] = {k: sum(r[k] for r in subset) for k in ("first", "definition", "file", "candidate")}
        summary[kind]["median_ms"] = round(median(r["ms"] for r in subset), 2)
    return {"median_ms": round(median(r["ms"] for r in rows), 2), "queries": rows, "summary": summary}


def _trial(ws, settings, graph, condition, case, question, seed):
    prompt = (_GUIDE if condition == "guided" else "") + question
    provider = OllamaProvider() if seed is None else OllamaProvider(seed=seed)
    runner = FactoryRunner(ws, settings, provider, confirm=lambda _: "no", session_allow=set(),
                           graph=None if condition == "off" else graph)
    runner.run(prompt)
    summary = runner.summary
    if summary["changes"]:
        raise RuntimeError("An unexpected write invalidated this trial.")
    return dict(summary, case=case, condition=condition, model=MODEL, prompt=prompt, seed=seed,
                graph_calls=sum(" · knowledge · " in entry for entry in summary["trace"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, help="Disposable Django 5.2.3 source checkout")
    parser.add_argument("--condition", choices=("all", "retrieval", "off", "on", "guided"), default="all")
    parser.add_argument("--fresh", action="store_true", help="Use the separate retrieval set (retrieval only)")
    parser.add_argument("--suite", choices=("original", "branches", "both", "transfer"), default="original")
    parser.add_argument("--seed", type=int, help="Optional fixed Ollama sampling seed for matched comparisons")
    args = parser.parse_args(argv)
    if args.fresh and args.condition != "retrieval":
        parser.error("--fresh requires --condition retrieval")
    try:
        ws = Workspace.validate(args.workspace)
        settings = config.load_settings(ws.root, {"max_steps": 7}).settings
        if settings.permissions["read"] != "allow":
            raise ValueError("The benchmark needs read permission for this workspace.")
        settings = replace(settings, permissions={k: "allow" if k == "read" else "deny" for k in config.CATEGORIES})
        version = ws.resolve("django/__init__.py").read_text(encoding="utf-8")
        if not re.search(r"^VERSION = \(5, 2, 3,", version, re.MULTILINE):
            raise ValueError("Use the Django 5.2.3 source tree.")
        graph = KnowledgeGraph(ws)
        if args.condition in ("all", "retrieval"):
            report = _retrieval(graph, _FRESH) if args.fresh else _retrieval(graph)
            print(json.dumps(report), flush=True)
            if not any(r["hits"] for r in report["queries"]):
                raise ValueError("No current graph hits. Refresh the workspace index.")
            if args.condition == "retrieval":
                return 0
        conditions = ["off", "on", "guided"] if args.condition == "all" else [args.condition]
        failed = False
        questions = {"original": _QUESTIONS, "branches": _BRANCHES,
                     "both": _QUESTIONS | _BRANCHES, "transfer": _TRANSFER}[args.suite]
        for i, (case, question) in enumerate(questions.items()):
            for condition in conditions if i % 2 == 0 else reversed(conditions):
                result = _trial(ws, settings, graph, condition, case, question, args.seed)
                print(json.dumps(result), flush=True)
                failed |= result["outcome"] in ("provider_error", "internal_error", "context_limit")
        return int(failed)
    except (WorkspaceError, ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
