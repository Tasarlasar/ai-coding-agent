"""Opt-in local Neo4j index. Store search terms and vectors, read excerpts from disk."""
from __future__ import annotations

import ast
import hashlib
import os
import re
from collections import defaultdict
from pathlib import Path

import httpx

from agent import config
from agent.providers.ollama import WINDOW
from agent.tools import Tool, ToolResult
from agent.workspace import WorkspaceError

_SKIP = {"node_modules", "vendor", "dist", "build", "generated", "__pycache__", "venv"}
_SOURCE = {".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".java", ".rs", ".cpp", ".c", ".h"}
_DIM = 512
_SEARCH_VERSION = 2
_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_DEFINITION = (*_FUNCTION, ast.ClassDef)
_COMMON = {"and", "are", "can", "does", "for", "from", "how", "into", "its", "not",
           "the", "this", "that", "what", "when", "where", "which", "with"}


def _words(text):
    return re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower())


def _terms(text):
    # Light inflection handling without changing the vectors of existing workspaces.
    return {re.sub(r"(?<=\w\w\w\w)(?:ing|ed|s)$", "", word)
            for word in _words(text) if len(word) > 2 and word not in _COMMON}


def _vocabulary(text):
    return {re.sub(r"(?<=\w\w\w\w)(?:ionally|ion|ly|er|or|es|e)$", "", term)
            for term in _terms(text) if term.isalpha() and len(term) <= 24}


def _description(query):
    if re.search(r"\w[_.]\w|[a-z][A-Z]|\w\(", query):
        return []
    words = sorted(_vocabulary(query))
    return words[:16] if len(words) > 1 else []


def _vector(text):
    # Split snake_case and camelCase for code lookup without a second resident model.
    vector = [0] * _DIM
    for word in _words(text):
        slot = int.from_bytes(hashlib.blake2s(word.encode(), digest_size=4).digest(), "big") % _DIM
        vector[slot] += 1
    return vector


def _tree(text):
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


def _references(path, text):
    """Collect module-level imports and loaded names without running the source."""
    tree = _tree(text)
    if not tree:
        return {}, set()
    bindings = {}
    ambiguous = set()
    for node in tree.body:
        if not isinstance(node, (ast.ImportFrom, ast.Import)):
            continue
        for alias in node.names:
            if alias.name == "*":
                continue
            if isinstance(node, ast.ImportFrom):
                base = path.split("/")[:-node.level] if node.level else []
                if node.level > path.count("/"):
                    continue
                module = "/".join([*base, *(node.module or "").split(".")]).rstrip("/")
                name = alias.asname or alias.name
                target = module, alias.name
            else:
                name = alias.asname or alias.name.split(".")[0]
                target = (alias.name.replace(".", "/") if alias.asname else name), ""
            if name in bindings and bindings[name] != target:
                ambiguous.add(name)
            bindings[name] = target
    used = set()
    for item in ast.walk(tree):
        if isinstance(item, ast.Name):
            if not isinstance(item.ctx, ast.Load):
                ambiguous.add(item.id)
            elif item.id in bindings and bindings[item.id][1]:
                used.add((item.id, ""))
        elif isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name):
            if item.value.id in bindings and isinstance(item.ctx, ast.Load):
                used.add((item.value.id, item.attr))
        elif isinstance(item, ast.arg):
            ambiguous.add(item.arg)
        elif isinstance(item, _DEFINITION):
            ambiguous.add(item.name)
    for name in ambiguous:
        bindings.pop(name, None)
    refs = set()
    for name, attr in used:
        if name in bindings:
            module, symbol = bindings[name]
            if attr and symbol:
                module += "/" + symbol
            refs.add((module, attr or symbol))
    return bindings, refs


def _parts(path, text):
    lines = text.splitlines()
    parts, imports = [], set()
    search = {}
    if path.endswith(".py"):
        tree = _tree(text)
        top = set(tree.body) if tree else set()
        location = sorted(_vocabulary(path))
        for node in ast.walk(tree) if tree else ():
            if isinstance(node, _DEFINITION):
                parts.append((node.lineno, node.name))
                # Keep a bounded, unordered vocabulary, never whole docstrings or bodies.
                doc = _vocabulary((ast.get_docstring(node, clean=False) or "")[:800])
                fields = sorted(_vocabulary(node.name)) * 2 + location + sorted(doc) * 2
                if node in top:
                    # Let a class match a description of its methods. Count each
                    # identifier once so repetitive bodies don't dominate results.
                    identifiers, members = set(), set()
                    for child in ast.walk(node):
                        if isinstance(child, _DEFINITION) and child is not node:
                            members.update(_vocabulary(child.name))
                            members.update(_vocabulary((ast.get_docstring(child, clean=False) or "")[:500]))
                        elif isinstance(child, (ast.Name, ast.Attribute, ast.arg)):
                            identifiers.add(child.id if isinstance(child, ast.Name) else
                                            child.attr if isinstance(child, ast.Attribute) else child.arg)
                    fields += sorted(members)[:256] + sorted(_vocabulary(" ".join(identifiers)))[:256]
                search[node.lineno, node.name] = {"search": " ".join(fields), "top": node in top}
            elif isinstance(node, ast.Import):
                imports.update(n.name for n in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                imports.add(node.module)
    for start in range(1, len(lines) + 1, 40):
        parts.append((start, ""))
    rows = []
    for line, name in parts:
        snippet = "\n".join(lines[line-1:line + (6 if name else 39)])[:2000]
        vec = _vector(f"{path} " + (name + " ") * 6 + snippet)
        if any(vec):
            rows.append({"line": line, "name": name, "vector": vec, **search.get((line, name), {})})
    return rows, sorted(imports)


def _definition(lines, start, name):
    tree = _tree("\n".join(lines)) if name else None
    if tree:
        for node in ast.walk(tree):
            if isinstance(node, _DEFINITION) and node.lineno == start and node.name == name:
                return tree, node
    return None, None


def _excerpt(lines, start, end, budget):
    # Leave incomplete lines out so they cannot masquerade as evidence.
    out = []
    for n in range(start, end + 1):
        row = f"{n}\t{lines[n-1]}\n"
        if len(row) + 45 > budget:
            out.append(f"[partial, read_file lines {n}-{end}]")
            break
        out.append(row)
        budget -= len(row)
    return "".join(out).rstrip("\n")


def _exception_scope(node):
    """Show the boundary of a try statement without predicting the outcome of a call."""
    for statement in node.body:
        if isinstance(statement, ast.Try) and statement.handlers:
            first, last = statement.body[0].lineno, statement.body[-1].end_lineno
            handler = statement.handlers[0].lineno
            return (f"\nException scope: handlers starting at {handler} cover the try body at "
                    f"{first}-{last} only. A new exception inside a handler escapes this try. "
                    "Check the function's documented outcomes.")
    return ""


def _callee(tree, function):
    """Resolve one local method, module function or explicit import, without executing code."""
    imports = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and not node.level and node.module:
            for alias in node.names:
                imports[alias.asname or alias.name] = node.module + "." + alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0])
    owner = next((c for c in ast.walk(tree) if isinstance(c, ast.ClassDef) and function in c.body), None)
    calls = sorted((n for n in ast.walk(function) if isinstance(n, ast.Call)), key=lambda n: n.lineno)
    for call in calls:
        target = call.func
        attrs = []
        while isinstance(target, ast.Attribute):
            attrs.insert(0, target.attr)
            target = target.value
        if not isinstance(target, ast.Name):
            continue
        if target.id in imports:
            return ".".join([imports[target.id], *attrs])
        if owner and target.id in ("self", "cls") and len(attrs) == 1:
            body, name = owner.body, attrs[0]
        elif not attrs:
            body, name = tree.body, target.id
        else:
            continue
        for node in body:
            if isinstance(node, _FUNCTION) and node.name == name and node is not function:
                return node
    return None


def _usage(tree, module, name, *, local=False):
    """Prefer an assertion or annotated assignment over a bare call."""
    targets = {name} if local else set()
    top_level = set(tree.body)
    bindings = defaultdict(int)
    calls = []
    for item in ast.walk(tree):
        if isinstance(item, (ast.Import, ast.ImportFrom)):
            for alias in item.names:
                if alias.name == "*":
                    return None
                bound = alias.asname or alias.name.split(".")[0]
                bindings[bound] += 1
                if item not in top_level or local:
                    continue
                if isinstance(item, ast.Import) and alias.name == module:
                    targets.add(f"{alias.asname or module}.{name}")
                elif (isinstance(item, ast.ImportFrom) and not item.level
                      and item.module == module and alias.name == name):
                    targets.add(bound)
        elif isinstance(item, (*_DEFINITION, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and item.name:
            bindings[item.name] += 1
        elif isinstance(item, ast.arg):
            bindings[item.arg] += 1
        elif isinstance(item, ast.Name) and isinstance(item.ctx, (ast.Store, ast.Del)):
            bindings[item.id] += 1
        elif isinstance(item, ast.Call):
            calls.append(item)
    # Skip ambiguous bindings rather than attributing a shadowed name to this module.
    targets = {t for t in targets if bindings[t.split(".")[0]] == 1}
    if not targets:
        return None
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    best = None
    for call in calls:
        target, attrs = call.func, []
        while isinstance(target, ast.Attribute):
            attrs.append(target.attr)
            target = target.value
        if not isinstance(target, ast.Name):
            continue
        spelling = ".".join([target.id, *reversed(attrs)])
        if spelling not in targets:
            continue
        statement = call
        while not isinstance(statement, ast.stmt):
            statement = parents[statement]
        if not isinstance(statement, (ast.Assert, ast.AnnAssign, ast.Assign, ast.Expr, ast.Return)):
            continue
        example = isinstance(statement, ast.Assert)
        rank = (0 if example else 1 if isinstance(statement, ast.AnnAssign) else 2, statement.lineno)
        if best is None or rank < best[0]:
            best = rank, statement, example, spelling
    return best


def _source(ws, rel):
    p = Path(rel)
    if (p.is_absolute() or p.suffix not in _SOURCE or
            any(part.startswith(".") or part in _SKIP for part in p.parts) or
            any(word in p.name.lower() for word in ("secret", "credential", ".min.", ".gen."))):
        return None
    try:
        real = ws.resolve(rel)
        if real != ws.root / p or not real.is_file() or real.stat().st_size > 256_000:
            return None
        raw = real.read_bytes()
        if b"\0" in raw:
            return None
        return hashlib.sha256(raw).hexdigest(), raw.decode("utf-8")
    except (WorkspaceError, UnicodeError, OSError):
        return None


class KnowledgeGraph:
    """Workspace-specific label/index names come exclusively from a hex digest."""

    def __init__(self, workspace):
        self.ws = workspace
        self.key = hashlib.sha256(str(workspace.root).encode()).hexdigest()[:24]
        # Preserve the on-disk namespace so existing indexes remain usable.
        self.label = "AivarPart_" + self.key
        self.index = "aivar_vec_" + self.key
        self.text_index = "aivar_text_" + self.key
        self.last_candidates = set()
        self._reference_cache = {}

    def _query(self, statement, **params):
        password = config._local_env("NEO4J_PASSWORD")
        port = config._local_env("NEO4J_PORT", "7474")
        if not password or not port or not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            raise ValueError("Set CIRO_NEO4J_PASSWORD and a valid local Neo4j port.")
        try:
            with httpx.Client(trust_env=False, timeout=20, auth=("neo4j", password)) as client:
                reply = client.post(f"http://127.0.0.1:{port}/db/neo4j/query/v2",
                                    json={"statement": statement, "parameters": {"ws": self.key, **params}})
            reply.raise_for_status()
            body = reply.json()
            if body.get("errors"):
                raise ValueError
            rows = body["data"]["values"]
            if not isinstance(rows, list):
                raise TypeError
            return rows
        except (httpx.HTTPError, ValueError, AttributeError, KeyError, TypeError):
            raise ValueError("Neo4j query failed. Check local service, credentials and workspace index.") from None

    def sync(self):
        """Explicit, incremental sync. Replace only changed files and their owned parts."""
        self._query("CREATE CONSTRAINT aivar_file IF NOT EXISTS FOR (f:AivarFile) "
                    "REQUIRE (f.ws, f.path) IS UNIQUE")
        self._query(f"CREATE VECTOR INDEX {self.index} IF NOT EXISTS FOR (p:{self.label}) ON (p.vector) "
                    "OPTIONS {indexConfig: {`vector.dimensions`: 512, "
                    "`vector.similarity_function`: 'cosine'}}")
        self._query(f"CREATE FULLTEXT INDEX {self.text_index} IF NOT EXISTS "
                    f"FOR (p:{self.label}) ON EACH [p.search]")
        known = {}
        modules, importers = defaultdict(set), defaultdict(set)
        for path, digest, module, imports, version in self._query(
                "MATCH (f:AivarFile {ws:$ws}) RETURN f.path,f.digest,f.module,f.imports,f.searchVersion"):
            known[path] = (digest, imports, version)
            if module:
                modules[module].add(path)
            for name in imports:
                importers[name].add(path)
        updated = 0
        for base, dirs, names in os.walk(self.ws.root, onerror=_raise_io):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in _SKIP
                             and not (Path(base) / d).is_symlink())
            for filename in sorted(names):
                rel = (Path(base) / filename).relative_to(self.ws.root).as_posix()
                source = _source(self.ws, rel)
                if not source:
                    continue
                digest, text = source
                previous = known.pop(rel, None)
                if previous and previous[0] == digest and previous[2] == _SEARCH_VERSION:
                    continue
                parts, imports = _parts(rel, text)
                module = rel[:-3].replace("/", ".").removesuffix(".__init__") if rel.endswith(".py") else ""
                old_imports = previous[1] if previous else []
                for name in old_imports:
                    importers[name].discard(rel)
                for name in imports:
                    importers[name].add(rel)
                if module:
                    modules[module].add(rel)
                # Resolve both directions as files arrive. Keep the digest, parts and
                # affected edges in one transaction so retrying a failed sync is safe.
                incoming = sorted(importers[module]) if module and not previous else []
                outgoing = sorted({p for name in imports for p in modules[name]}) if old_imports != imports else []
                edges = ""
                if old_imports != imports:
                    edges += """
                    CALL (f) { MATCH (f)-[r:IMPORTS]->(:AivarFile {ws:$ws}) DELETE r }
                    CALL (f) {
                        UNWIND $outgoing AS dest
                        MATCH (g:AivarFile {ws:$ws,path:dest}) MERGE (f)-[:IMPORTS]->(g)
                    }"""
                if incoming:
                    edges += """
                    CALL (f) {
                        UNWIND $incoming AS src
                        MATCH (g:AivarFile {ws:$ws,path:src}) MERGE (g)-[:IMPORTS]->(f)
                    }"""
                self._query("""
                    MERGE (f:AivarFile {ws:$ws,path:$path})
                    SET f.digest=$digest, f.module=$module, f.imports=$imports, f.searchVersion=$version
                    WITH f
                    """ + edges + """
                    WITH f OPTIONAL MATCH (f)-[:DEFINES]->(old:""" + self.label + """)
                    DETACH DELETE old
                    WITH DISTINCT f UNWIND $parts AS row
                    CREATE (f)-[:DEFINES]->(p:""" + self.label + """)
                    SET p = row""", path=rel, digest=digest, module=module, imports=imports, parts=parts,
                    incoming=incoming, outgoing=outgoing, version=_SEARCH_VERSION)
                updated += 1
        if known:
            self._query("MATCH (f:AivarFile {ws:$ws}) WHERE f.path IN $removed "
                        f"OPTIONAL MATCH (f)-[:DEFINES]->(p:{self.label}) DETACH DELETE p,f",
                        removed=list(known))
        return updated, len(known)

    def _ranked(self, query, vec):
        terms = _terms(query)
        identifiers = re.findall(r"[A-Za-z_]\w*", query)
        names = {s for s in identifiers if len(identifiers) == 1 or "_" in s
                 or any(c.isupper() for c in s[1:]) or s + "(" in query}
        qualified = re.findall(r"\b(\w+)\.(?=(\w+))", query)
        members = {member for _, member in qualified}
        names.update(members)
        # Union before ranking so a vector miss cannot hide an exact identifier.
        rows = self._query("""
            CALL () {
                CALL db.index.vector.queryNodes($index,32,$vector) YIELD node,score
                RETURN node,score
                UNION ALL
                MATCH (node:""" + self.label + """)
                WHERE node.name <> ''
                WITH node, toLower(node.name) AS name
                WITH node, CASE WHEN node.name IN $names THEN ['=']
                    ELSE [t IN $terms WHERE name CONTAINS t] END AS hits
                UNWIND hits AS term
                WITH term,node ORDER BY size(hits) DESC, node.name STARTS WITH 'test_', size(node.name),node.name
                WITH term,collect(node) AS candidates
                UNWIND CASE WHEN term='=' THEN candidates[..48] ELSE candidates[..8] END AS node
                RETURN node,0.0 AS score
            }
            WITH node,max(score) AS score
            MATCH (f:AivarFile {ws:$ws})-[:DEFINES]->(node)
            OPTIONAL MATCH (f)-[:IMPORTS]-(other:AivarFile {ws:$ws})
            RETURN f.path,f.digest,node.line,node.name,collect(other.path)[..3],score""",
            index=self.index, vector=vec, names=sorted(names), terms=sorted(terms)[:16])
        # Keep identifier lookups independent of the optional full-text index.
        words = _description(query)
        text_hits = {}
        present = set()
        if words:
            try:
                matches = self._query("""
                    CALL db.index.fulltext.queryNodes($index,$query,{limit:8192}) YIELD node,score
                    MATCH (f:AivarFile {ws:$ws})-[:DEFINES]->(node)
                    WITH f,node,score,split(node.search,' ') AS tokens
                    WITH f,node,score,size(tokens) AS length, size([w IN $words WHERE w IN tokens]) AS coverage
                    ORDER BY coverage DESC, node.top DESC, score DESC, f.path,node.line LIMIT 96
                    RETURN f.path,f.digest,node.line,node.name,node.top,coverage,score,length,
                           COUNT { (f)<-[:IMPORTS]-(:AivarFile {ws:$ws}) }""",
                    index=self.text_index, words=words, query=" OR ".join(f'"{w}"' for w in words))
            except ValueError:
                matches = []  # Older workspaces still support identifier and vector search.
            present = {(p, line, n) for p, _, line, n, _, _ in rows}
            for path, digest, line, name, top, coverage, bm25, length, inbound in matches:
                if not (isinstance(path, str) and isinstance(name, str) and isinstance(top, bool)
                        and isinstance(bm25, (float, int))
                        and all(isinstance(v, int) and v >= 0 for v in (line, coverage, length, inbound))):
                    continue
                key = path, line, name
                # Counter the length penalty on classes with many member terms.
                weight = 4 * coverage + 0.4 * bm25 * (1 + (length / 50) ** 0.5)
                weight += 3 * top + min(2, inbound.bit_length() / 3)
                if re.search(r"(^|/)(tests?/|test_)", path) and not {"test", "tests"} & terms:
                    weight -= 6
                text_hits[key] = weight
                if key not in present:
                    rows.append([path, digest, line, name, [], 0.0])
        files = {}
        ranked = []
        for path, digest, line, name, related, similarity in rows:
            if not isinstance(line, int) or line < 1:
                continue
            if path not in files:
                source = _source(self.ws, path)
                files[path] = (source[0], source[1].splitlines()) if source else ("", [])
            current, lines = files[path]
            if current != digest or line > len(lines):
                continue
            if text_hits and (path, line, name) not in present:
                ranked.append((0.0, path, line, name, related, lines))
                continue
            context = "\n".join(lines[line-1:line+10])[:1600]
            score = float(similarity)
            score += 20 * (name in names) + 8 * (name in members)
            if name in members and path.endswith(".py"):
                # A subclass and its base can define the very same method. Prefer
                # the requested owner over token overlap in the file or body.
                tree, method = _definition(lines, line, name)
                if tree and any(isinstance(cls, ast.ClassDef) and (cls.name, name) in qualified
                                and method in cls.body for cls in ast.walk(tree)):
                    score += 24
            words, location, snippet = _terms(name), _terms(path), _terms(context)
            prefixes = {t for t in terms - words if len(t) >= 4 and any(w.startswith(t) for w in words)}
            score += 2 * len(terms & words) + len(terms & location)
            score += 1.5 * (len(prefixes) + len(terms & snippet))
            # Reward distinct query terms instead of repeating one token in every field.
            score += len(terms & (words | location | snippet | prefixes))
            if re.search(r"(^|/)(tests?/|test_)", path) and not {"test", "tests"} & terms:
                score -= 3
            ranked.append((score, path, line, name, related, lines))
        ranked.sort(key=lambda hit: (-hit[0], hit[1], hit[2]))
        if text_hits:
            # Reciprocal rank fusion keeps cosine and Lucene score scales separate.
            valid = {hit[1:4] for hit in ranked}
            lexical = {key: rank for rank, key in enumerate(
                sorted(valid & text_hits.keys(), key=lambda k: (-text_hits[k], k)), 1)}
            previous = (hit[1:4] for hit in ranked if hit[1:4] in present)
            original = {key: i for i, key in enumerate(previous, 1)}
            for i, hit in enumerate(ranked):
                key = hit[1:4]
                fused = 3 / (2 + lexical[key]) if key in lexical else 0
                if key in original:
                    fused += 1 / (5 + original[key])
                ranked[i] = (fused, *hit[1:])
            ranked.sort(key=lambda hit: (-hit[0], hit[1], hit[2]))
            try:
                return self._rerank(query, ranked, files)
            except (ValueError, TypeError, KeyError):
                pass  # Reference expansion is optional, preserve the verified hits.
        return ranked

    def _rerank(self, query, ranked, files):
        """Use each distinct source file once, even if several of its methods matched."""
        seen, votes = set(), defaultdict(set)
        for _, path, _, _, _, lines in ranked[:48]:
            if not path.endswith(".py") or path in seen:
                continue
            seen.add(path)
            key = path, files[path][0]
            if key not in self._reference_cache:
                if len(self._reference_cache) >= 128:
                    self._reference_cache.pop(next(iter(self._reference_cache)))
                self._reference_cache[key] = sorted(_references(path, "\n".join(lines))[1])[:128]
            for ref in self._reference_cache[key]:
                votes[ref].add(path)
        if not votes:
            return ranked

        # Follow at most one explicit package re-export. Check its digest in the
        # same database query as the definition so stale aliases cannot vote.
        packages, targets = {}, []
        for module, name in sorted(votes, key=lambda k: (-len(votes[k]), k))[:256]:
            if module not in packages and len(packages) < 128:
                init = module + "/__init__.py"
                source = _source(self.ws, init)
                packages[module] = (init, source[0], _references(init, source[1])[0]) if source else None
            package = packages.get(module)
            dest, symbol, gate, digest = module + ".py", name, None, None
            if package:
                gate, digest, exports = package
                dest = gate
                if name in exports and exports[name][1]:
                    target, symbol = exports[name]
                    dest = target + ".py"
            targets.append([dest, symbol, gate, digest, module, name])
        matches = self._query("""
            UNWIND $targets AS ref
            MATCH (f:AivarFile {ws:$ws,path:ref[0]})-[:DEFINES]->(n)
            WHERE n.name=ref[1] AND n.top AND (ref[2] IS NULL OR EXISTS {
                MATCH (:AivarFile {ws:$ws,path:ref[2],digest:ref[3]}) })
            WITH f,n,ref,split(n.search,' ') AS tokens
            WITH f,n,ref,size([w IN $words WHERE w IN tokens]) AS coverage
            WHERE coverage > 0
            RETURN f.path,f.digest,n.line,n.name,coverage,
                   COUNT { (f)<-[:IMPORTS]-(:AivarFile {ws:$ws}) },ref[4],ref[5]
            ORDER BY coverage DESC,f.path,n.line LIMIT 128""",
            targets=targets, words=_description(query))
        if not matches:
            return ranked
        supported, evidence = defaultdict(set), {}
        for path, digest, line, name, coverage, inbound, module, symbol in matches:
            if (not isinstance(line, int) or line < 1 or (module, symbol) not in votes
                    or not isinstance(path, str) or not isinstance(name, str)
                    or not isinstance(coverage, int) or coverage < 1
                    or not isinstance(inbound, int) or inbound < 0):
                continue
            key = path, line, name
            supported[key].update(votes[module, symbol] - {path})
            evidence[key] = digest, coverage, inbound
        original = {hit[1:4]: hit for hit in ranked}
        scores = {key: 1 / (5 + rank) for rank, key in enumerate(original, 1)}
        extras = []
        for key, sources in supported.items():
            path, line, name = key
            digest, coverage, inbound = evidence[key]
            count = sum(2 if re.search(r"(^|/)(tests?/|test_)", p) else 1 for p in sources)
            if not count or (path in files and files[path][0] != digest):
                continue
            # Discount generic modules and bound the influence of popular helpers.
            signal = count ** 0.65 / (inbound + 2) ** 0.3 * min(1, coverage / 2)
            bonus = 0.1 * min(1.5, signal)
            if key in original:
                if count >= 3:
                    scores[key] += bonus * (1 if inbound else 0.5)
            else:
                extras.append((bonus if count >= 3 else bonus / 2, key, digest))
        for score, key, digest in sorted(extras, key=lambda e: (-e[0], e[1]))[:16]:
            path, line, name = key
            if path not in files:
                source = _source(self.ws, path)
                if not source or source[0] != digest:
                    continue
                files[path] = digest, source[1].splitlines()
            if line <= len(files[path][1]) and files[path][0] == digest:
                original[key] = (score, path, line, name, [], files[path][1])
                scores[key] = score
        # Protect the best direct match from even the maximum reference bonus.
        scores[ranked[0][1:4]] += 0.15
        return [(scores[k], *original[k][1:]) for k in sorted(scores, key=lambda k: (-scores[k], k))]

    def _dependency(self, path, lines, tree, node):
        target = _callee(tree, node)
        if isinstance(target, _FUNCTION):
            return path, lines, target, False
        if isinstance(target, str):
            module, _, name = target.rpartition(".")
            paths = [module.replace(".", "/") + suffix for suffix in (".py", "/__init__.py")]
            rows = self._query("""
                MATCH (f:AivarFile {ws:$ws})-[:DEFINES]->(p)
                WHERE f.path IN $paths AND p.name=$name
                RETURN f.path,f.digest,p.line LIMIT 4""", paths=paths, name=name)
            for rel, digest, line in rows:
                source = _source(self.ws, rel)
                if rel in paths and source and source[0] == digest:
                    other = source[1].splitlines()
                    module_tree, fn = _definition(other, line, name)
                    if isinstance(fn, _FUNCTION) and fn in module_tree.body:
                        return rel, other, fn, False
        # If a handler calls into an external library, an importing test may
        # illustrate its contract. Never execute workspace code during lookup.
        if node in tree.body and any(isinstance(s, ast.Try) and s.handlers for s in node.body):
            test_name = "test_" + node.name
            rows = self._query("""
                MATCH (:AivarFile {ws:$ws,path:$path})<-[:IMPORTS]-(t:AivarFile {ws:$ws})
                      -[:DEFINES]->(p {name:$test})
                RETURN t.path,t.digest,p.line ORDER BY t.path,p.line LIMIT 4""", path=path, test=test_name)
            module = path[:-3].replace("/", ".").removesuffix(".__init__")
            for rel, digest, line in rows:
                source = _source(self.ws, rel)
                if not source or source[0] != digest:
                    continue
                other = source[1].splitlines()
                test_tree, fn = _definition(other, line, test_name)
                if not isinstance(fn, _FUNCTION):
                    continue
                imported = {a.asname or a.name for stmt in test_tree.body
                            if isinstance(stmt, ast.ImportFrom) and not stmt.level and stmt.module == module
                            for a in stmt.names if a.name == node.name}
                if any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                       and c.func.id in imported for c in ast.walk(fn)):
                    return rel, other, fn, True
        return None

    def _callers(self, path, lines, tree, node, related, budget):
        module = path[:-3].replace("/", ".").removesuffix(".__init__")
        rows = []
        if related:
            try:
                rows = self._query("""
                    MATCH (:AivarFile {ws:$ws,path:$path})<-[:IMPORTS]-(t:AivarFile {ws:$ws})
                    RETURN t.path,t.digest ORDER BY CASE WHEN t.path CONTAINS 'test' THEN 0 ELSE 1 END,
                           t.path LIMIT 6""", path=path)
            except ValueError:
                rows = []
        examples = {}
        for row in [[path, None], *rows[:6]]:
            if not isinstance(row, list) or len(row) != 2 or not isinstance(row[0], str):
                continue
            rel, digest = row
            if rel == path:
                source_lines, parsed = lines, tree
            else:
                source = _source(self.ws, rel)
                if not source or source[0] != digest:
                    continue
                parsed = _tree(source[1])
                if not parsed:
                    continue
                source_lines = source[1].splitlines()
            usage = _usage(parsed, module, node.name, local=rel == path)
            if not usage:
                continue
            rank, stmt, assertion, spelling = usage
            test = assertion or bool(re.search(r"(^|/)(tests?/|test_)|_test\.py$", rel))
            label = "test example (not run)" if test else "usage (not run)"
            if spelling != node.name:
                label += f", called as {spelling}"
            header = f"\n{rel}:{stmt.lineno} {node.name} | related: {label}\n"
            text = _excerpt(source_lines, stmt.lineno, stmt.end_lineno, min(400, budget - len(header)))
            if "[partial," not in text and (test not in examples or rank < examples[test][0]):
                examples[test] = rank, header + text
        result = ""
        for _, snippet in sorted(examples.values()):
            if len(result) + len(snippet) <= budget:
                result += snippet
        return result

    def _lookup(self, args, ctx):
        self.last_candidates = set()
        query = args.get("query")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 300 or not any(vec := _vector(query)):
            return ToolResult(False, "ERROR: provide a short symbol or topic")
        try:
            results, seen = [], set()
            remaining = 2800
            if ctx:
                window = min(WINDOW, ctx.setting("context_budget_tokens", 4096))
                remaining = min(2800 * window // 4096, ctx.setting("output_limit_chars", 1600) * 2)
            # Spend extra space on the implementation and its dependency, not more matches.
            extra = max(0, remaining - 2800)
            ranked = self._ranked(query, vec)
            self.last_candidates = {(p, str(line), name) for _, p, line, name, _, _ in ranked}
            discovery = bool(_description(query))
            for score, path, line, name, related, lines in ranked:
                # Drop unrelated matches when an exact symbol dominates the ranking.
                if results and ranked[0][0] - score > 14:
                    break
                if (path, line) in seen:
                    continue
                seen.add((path, line))
                tree, node = _definition(lines, line, name)
                end = node.end_lineno if node else min(len(lines), line + 39)
                links = "candidate" if discovery else ", ".join(related)[:120]
                header = f"{path}:{line} {name} | related: {links}\n"
                room = remaining // (3 - len(results) if discovery else 1) - len(header) - 2
                if room < 60:
                    break
                block = header + _excerpt(lines, line, end, min(room, 1550 + extra if not results else 600))
                if not discovery and isinstance(node, _FUNCTION) and "[partial," not in block:
                    note = _exception_scope(node)
                    if len(block) + len(note) <= remaining - 2:
                        block += note
                if not discovery and not results and isinstance(node, _FUNCTION) and room - len(block) > 380:
                    try:
                        helper = self._dependency(path, lines, tree, node)
                    except ValueError:
                        helper = None  # A missing dependency must not discard the primary hit.
                    if helper:
                        rel, other, fn, example = helper
                        relation = "test example (not run)" if example else f"called by {name}"
                        label = f"\n{rel}:{fn.lineno} {fn.name} | related: {relation}\n"
                        size = min(1050 + extra, remaining - len(block) - len(label) - 300)
                        if size > 100:
                            start, stop = fn.lineno, fn.end_lineno
                            # Include the actual separator when adjacent methods can be
                            # cited as one span. Never infer an unseen line from a gap.
                            if rel == path:
                                if 1 < line - stop <= 3 and not any(s.strip() for s in lines[stop:line-1]):
                                    stop = line - 1
                                if 1 < start - end <= 3 and not any(s.strip() for s in lines[end:start-1]):
                                    start = end + 1
                            excerpt = _excerpt(other, start, stop, size)
                            note = _exception_scope(fn)
                            if "[partial," not in excerpt and len(excerpt) + len(note) <= size:
                                excerpt += note
                            if not example or "[partial," not in excerpt:
                                block += label + excerpt
                                seen.add((rel, fn.lineno))
                    if node in tree.body and not (helper and helper[3]) and remaining - len(block) > 160:
                        block += self._callers(path, lines, tree, node, related, remaining - len(block) - 2)
                remaining -= len(block) + 2
                results.append(block)
                if len(seen) >= 3:
                    break
            return ToolResult(True, "\n\n".join(results) or "No current matches. Try search or refresh the index.")
        except (ValueError, TypeError, KeyError):
            return ToolResult(False, "ERROR: knowledge index unavailable. Use search or read_file.")

    def tool(self):
        return Tool("knowledge", "read", {"type": "function", "function": {
            "name": "knowledge", "description": "Locate definitions and imports. Prefer a short exact symbol like Class.method or a few topic words.",
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}},
                           "required": ["query"]}}}, self._lookup)


def _raise_io(error):
    raise error
