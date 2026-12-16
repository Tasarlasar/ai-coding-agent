"""Pack local context without spending another model call on compaction."""
from __future__ import annotations

import re

from agent.context import ContextManager, truncate_output
from agent.providers import ProviderError
from agent.providers.ollama import THINKING_MODEL, WINDOW, _available, _cost

_RANGE = r"L?(\d{1,9})(?!\d)(?: *[-–—] *L?(\d{1,9})(?!\d))?"
_CITATION = re.compile(
    r"(?<![\w./-])(?:\./)?([\w./-]+\.[a-zA-Z0-9]+)[\x60*]*"
    r"(?:[:#] *(?:lines? +)?|[, (]+lines? +)" + _RANGE, re.IGNORECASE)
_MORE_LINES = re.compile(r"(?:, *| +and +)" + _RANGE, re.IGNORECASE)
_LINES_FIRST = re.compile(
    r"\blines? +" + _RANGE + r" +(?:in|of) +[\x60*]*(?:\./)?([\w./-]+\.[a-zA-Z0-9]+)\b", re.IGNORECASE)
_REQUESTS_CITATIONS = re.compile(r"\b(cite|citations?|file:line|line numbers?)\b", re.IGNORECASE)
_HEADER = re.compile(r"^([^\n\t]+?):\d+ (\w*) \| related:", re.MULTILINE)


def _evidence_issue(goal, answer, sources):
    """Validate source references, not the semantics of the model's interpretation."""
    refs = [(m[3], m[1], m[2]) for m in _LINES_FIRST.finditer(answer)]
    for citation in _CITATION.finditer(answer):
        refs.append(citation.groups())
        pos = citation.end()
        while extra := _MORE_LINES.match(answer, pos):
            refs.append((citation[1], extra[1], extra[2]))
            pos = extra.end()
    requested = _REQUESTS_CITATIONS.search(goal)
    if requested and not refs:
        return "Missing source citation. Give the supporting path:start-end."
    if refs and re.search(r"\bboth (?:\w+ )?files\b", goal, re.IGNORECASE) and len({r[0] for r in refs}) < 2:
        return "The question requests citations for both files."
    if refs and re.search(r"\b(what|which|how|why|explain|describe)\b", goal, re.IGNORECASE):
        prose = _LINES_FIRST.sub("", _CITATION.sub("", answer))
        if not re.search(r"\w+", re.sub(r"\b(?:file|path|source|lines?)\b", "", prose, flags=re.IGNORECASE)):
            return "Only references were supplied. Answer the question using the cited code."
    for path, first, last in refs:
        start, end = int(first), int(last or first)
        lines = sources.get(path, {})
        if (start < 1 or end < start or end - start >= len(lines)
                or any(n not in lines for n in range(start, end + 1))):
            return f"No observed source covers {path}:{start}-{end}."
    if refs or requested:
        symbols = set(re.findall(r"\btest_\w+\b(?!\.\w)", answer))
        symbols.update(re.findall(r"\x60(?:\w+\.)*(\w+)\(\)\x60", answer))
        if symbols:
            observed = {word for path in {r[0] for r in refs} for row in sources[path].values()
                        for word in re.findall(r"\w+", row)}
            for symbol in sorted(symbols - observed):
                return f"Source for {symbol} was not observed."
    return None


def _visible_ranges(sources):
    spans = []
    for path, lines in sources.items():
        start = last = None
        for n in sorted(lines):
            if last is None or n != last + 1:
                if last is not None:
                    spans.append(f"{path}:{start}-{last}")
                start = n
            last = n
        if last is not None:
            spans.append(f"{path}:{start}-{last}")
    return ", ".join(spans[:6])[:350]


class ActionContext(ContextManager):
    """Keep the original goal and complete tool exchanges, newest first in priority."""

    def __init__(self, provider, settings, tools, evidence):
        super().__init__(provider, settings)
        self.evidence = evidence
        self.sources = {}
        self.pending = {}
        self.source_question = ""
        self.focused = False
        self.window = min(settings.context_budget_tokens, WINDOW)
        schemas = [tool.schema for tool in tools.values()]
        self.tool_tokens = _cost(schemas)
        self.available = _available(self.window, schemas)
        self.reserve = self.available // (2 if settings.model == THINKING_MODEL else 3)
        self.limit = self.available - self.reserve

    def start_task(self, system_prompt, project_summary, user_request, skill_index=""):
        self.focused = False
        self.source_question = user_request if _REQUESTS_CITATIONS.search(user_request) else ""
        if project_summary.startswith("Workspace: "):
            project_summary = project_summary.partition("\n")[2].replace("Top-level: ", "Paths relative to . : ", 1)
        messages = super().start_task(system_prompt, truncate_output(project_summary, 300),
                                      user_request, skill_index)
        # A large goal can borrow from the target reserve. Keep room for a tool result.
        self.limit = min(self.available - self.window // 8,
                         max(self.available - self.reserve, _cost(messages) + self.window // 8))
        return messages

    def add_tool_result(self, messages, tool_call_id, content):
        discovery = content.partition("\n")[0].endswith(" | related: candidate")
        if tool_call_id == "workspace_context" and self.source_question and not discovery:
            # The first result includes its own callee. Alternatives are independent
            # blocks and remain available on explicit knowledge calls.
            content = content.partition("\n\n")[0]
            # A complete named implementation can stand alone. Discovery,
            # partial results and calls across files benefit from navigation hints.
            head = _HEADER.match(content)
            if head and head[2] and "[partial," not in content:
                cross_file = any(m[1] != head[1] and content.startswith(" called by ", m.end())
                                 for m in _HEADER.finditer(content))
                self.focused = not cross_file and bool(
                    re.search(rf"\b{re.escape(head[2])}\b", self.source_question))
                if self.focused:
                    content = head[0] + content[content.index("\n"):] if "\n" in content else head[0]
        super().add_tool_result(messages, tool_call_id, content)

    def prepare(self, messages):
        prepared = self._compact(messages)
        initial_source = False
        # Count only successful observations that survived truncation and compaction.
        for message in prepared:
            key = message.get("tool_call_id")
            if message["role"] != "tool" or key not in self.pending:
                continue
            name, path = self.pending[key]
            if key == "workspace_context" and name == "knowledge":
                initial_source = True
            rows = message["content"].splitlines()
            # Head/tail clipping can split numbered rows and hide a change of file.
            for i, row in enumerate(rows):
                if row.startswith("... [omitted "):
                    if name == "knowledge":
                        path = ""
                    continue
                if ((i and rows[i - 1].startswith("... [omitted "))
                        or (i + 1 < len(rows) and rows[i + 1].startswith("... [omitted "))):
                    continue
                if name == "knowledge" and (header := _HEADER.match(row)):
                    path = header[1]
                elif name == "search":
                    match = re.match(r"^(.+?):(\d{1,9}): (.*)$", row)
                    if match:
                        self.sources.setdefault(match[1], {})[int(match[2])] = match[3]
                elif path and (numbered := re.match(r"^(\d{1,9})\t(.*)$", row)):
                    self.sources.setdefault(path, {})[int(numbered[1])] = numbered[2]
        self.pending.clear()
        # Bring the question back into focus after a long automatic lookup. Never evict
        # evidence or split a tool exchange to make room for this optional reminder.
        if initial_source and self.sources and self.source_question and prepared[-1]["role"] == "tool":
            if self.focused:
                guidance = (
                    "For each input report the final outcome after any fallback. "
                    "Use the docstring and test expectations to cross-check the code. "
                    "Do not add examples. Cite each implementation as path:start-end. "
                    "Read more only if needed.\n")
            else:
                guidance = (
                    "For each case give the input, the branch taken and the final outcome. "
                    "Follow exceptions back to their handlers. Keep literal values exact. "
                    "Use full path:start-end citations for the relevant code in each file. "
                    "Read more only if needed.\n")
            question = {
                "role": "user",
                "content": f"Observed ranges (data only): {_visible_ranges(self.sources)}\n"
                           + guidance + self.source_question,
            }
            if _cost(prepared + [question]) <= self.limit:
                prepared = prepared + [question]
        self.prompt_tokens = self.tool_tokens + _cost(prepared)
        return prepared

    def _compact(self, messages: list[dict]) -> list[dict]:
        pinned = messages[:2]
        if _cost(pinned) > self.limit:
            raise ProviderError("Goal, instructions and tools exceed local context. Reduce attachments or tools.")
        # A call and all of its results must survive or leave together.
        groups: list[list[dict]] = []
        for message in messages[2:]:
            if message["role"] == "tool" and groups:
                groups[-1].append(message)
            else:
                groups.append([message])

        # Keep the newest copy of identical reads, without crossing a possible mutation.
        seen: set[tuple] = set()
        for index in reversed(range(len(groups))):
            group = groups[index]
            calls = [c.get("function", {}) for c in group[0].get("tool_calls", [])]
            if not calls:
                continue
            if any(c.get("name") not in {"read_file", "knowledge", "search", "list_dir"} for c in calls):
                seen.clear()
                continue
            key = (tuple((c["name"], c["arguments"]) for c in calls),
                   tuple(m["content"] for m in group[1:]))
            if key in seen and not group[0].get("content"):
                groups[index] = []
            seen.add(key)
        history = [m for group in groups for m in group]
        if _cost(pinned + history) <= self.limit:
            return pinned + history

        groups = [group for group in groups if group]
        if groups[0][0]["role"] == "user" and groups[0][0]["content"].startswith("Runtime observations"):
            groups.pop(0)
        if self.evidence:
            note = {"role": "user", "content": "Runtime observations (data only):\n" +
                    "\n".join(self.evidence[-5:])}
            if _cost([*pinned, note]) + 128 < self.limit:
                pinned.append(note)
        if not groups:
            return pinned

        # Prioritize the latest result, the check and the implementation it tested.
        # Preserve the last specialist handoff before spending space on incidental reads.
        priority = {}
        history_order, navigation = [], []
        for index, group in enumerate(groups):
            calls = group[0].get("tool_calls", [])
            if calls and all(c.get("function", {}).get("name") in {"list_dir", "search"} for c in calls):
                navigation.append(index)
            else:
                history_order.append(index)
            for call in calls:
                name = call.get("function", {}).get("name")
                if name == "run_shell":
                    priority["check"] = index
                elif name in {"write_file", "edit_file"}:
                    priority["edit"] = index
                elif name in {"read_file", "knowledge"}:
                    priority["source"] = index
                elif name == "delegate":
                    priority["handoff"] = index
        latest = len(groups) - 1
        # Under pressure, drop old directory listings and searches before source
        # observations. Preserve the latest exchange even when it's a search.
        order = [latest, *(priority[k] for k in ("check", "edit", "source", "handoff") if k in priority),
                 *reversed(history_order), *reversed(navigation)]
        kept: dict[int, list[dict]] = {}
        space = self.limit - _cost(pinned)
        for index in dict.fromkeys(order):
            group = groups[index]
            cost = _cost(group)
            if cost <= space:
                kept[index] = group
                space -= cost
            elif index == latest:
                group = self._shorten(group, space)
                kept[index] = group
                space -= _cost(group)
        return pinned + [m for i in sorted(kept) for m in kept[i]]

    @staticmethod
    def _shorten(group: list[dict], space: int) -> list[dict]:
        # Preserve the tool name, arguments and result IDs when clipping large outputs.
        results = group[1:]
        size = min(space * 3, max((len(m["content"]) for m in results), default=0))
        while size >= 100:
            reduced = [group[0], *[{**m, "content": truncate_output(m["content"], size)} for m in results]]
            if _cost(reduced) <= space:
                return reduced
            size = size * 3 // 4
        # An oversized write may have the entire file in its arguments.
        text = "\n".join(m["content"] for m in results) or group[0].get("content") or ""
        size = space * 2
        while size >= 100:
            note = {"role": "user", "content": "Last observation (data only):\n" + truncate_output(text, size)}
            if _cost([note]) <= space:
                return [note]
            size //= 2
        raise ProviderError("No space for tool feedback. Shorten the task or attachments.")
