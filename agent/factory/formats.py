"""Markdown ground-truth format: front matter, sections, ID entries. Pure, no YAML dependency."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

ID_RE = re.compile(r"^(REQ|DES|TASK|TEST|DOC|CR|SEC|REV|UNKNOWN)-[1-9][0-9]*$")
ID_ANY_RE = re.compile(r"^([A-Za-z]+)-(\d+)$")
STATUSES = ("draft", "final", "dropped")
REQUIRED_FRONT = ("id", "stage", "author", "status")
_HEADING = re.compile(r"^###\s+([^:\s]+)\s*:\s*(.*)$")
_FIELD = re.compile(r"^([a-z_][a-z0-9_]*):[ \t]*(.*)$")
_FENCE = re.compile(r"^```\s*([A-Za-z0-9_+-]*)\s*$")

FieldValue = "str | list[str]"


@dataclass
class Section:
    """A level-2 heading."""
    name: str
    line: int


@dataclass
class Entry:
    """An `### ID: title` entry with its field lines and free text."""
    id: str
    title: str
    fields: dict
    body: str
    line: int
    field_lines: dict = field(default_factory=dict)

    @property
    def type(self) -> str:
        """Return the ID prefix, for example REQ."""
        return self.id.split("-")[0]

    @property
    def number(self) -> int:
        """Return the numeric part of the ID, or 0 when malformed."""
        m = ID_ANY_RE.match(self.id)
        return int(m.group(2)) if m else 0

    def list_field(self, key: str) -> list[str]:
        """Return a field as a list (a scalar becomes a one-item list, empty becomes [])."""
        v = self.fields.get(key, [])
        if isinstance(v, list):
            return v
        return [v] if v else []


@dataclass
class Document:
    """A parsed artifact. `errors` holds (line, message) pairs for malformed front matter."""
    front: dict = field(default_factory=dict)
    sections: list = field(default_factory=list)
    entries: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    text: str = ""

    def entry(self, id_: str) -> Entry | None:
        """Return the entry with this ID."""
        for e in self.entries:
            if e.id == id_:
                return e
        return None

    def section_names(self) -> list[str]:
        """Return the level-2 heading names."""
        return [s.name for s in self.sections]


def _parse_value(raw: str) -> tuple[object, bool]:
    """Parse a scalar or an inline list. Returns (value, ok)."""
    raw = raw.strip()
    if raw.startswith("["):
        if not raw.endswith("]"):
            return raw, False
        inner = raw[1:-1].strip()
        return ([p.strip() for p in inner.split(",") if p.strip()] if inner else []), True
    return raw, True


def split_front_matter(text: str) -> tuple[dict | None, int, list[tuple[int, str]]]:
    """Return (front dict or None, index of first body line, errors)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, 0, [(1, "front matter missing: first line must be ---")]
    front: dict = {}
    errors: list[tuple[int, str]] = []
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return front, i + 1, errors
        raw = lines[i]
        if not raw.strip():
            continue
        m = _FIELD.match(raw)
        if not m:
            errors.append((i + 1, f"bad front matter line: {raw[:60]!r}"))
            continue
        value, ok = _parse_value(m.group(2))
        if not ok:
            errors.append((i + 1, f"malformed list for '{m.group(1)}'"))
        front[m.group(1)] = value
    return None, len(lines), errors + [(len(lines), "front matter is not closed with ---")]


def stamp_updated(text: str, stamp: str) -> str:
    """Insert or replace `updated:` inside a parseable front matter block; otherwise return text unchanged."""
    front, body_start, errors = split_front_matter(text)
    if front is None or errors:
        return text
    lines = text.splitlines(keepends=True)
    end = body_start - 1  # index of closing ---
    for i in range(1, end):
        if re.match(r"^updated\s*:", lines[i]):
            lines[i] = f"updated: {stamp}\n"
            return "".join(lines)
    lines.insert(end, f"updated: {stamp}\n")
    return "".join(lines)


def fenced_blocks(body: str) -> list[tuple[str, str]]:
    """Return (language, content) for every fenced block in body."""
    blocks: list[tuple[str, str]] = []
    lang: str | None = None
    buf: list[str] = []
    for line in body.splitlines():
        m = _FENCE.match(line.strip())
        if m and lang is None:
            lang, buf = m.group(1), []
        elif line.strip() == "```" and lang is not None:
            blocks.append((lang, "\n".join(buf)))
            lang = None
        elif lang is not None:
            buf.append(line)
    if lang is not None:
        blocks.append((lang, "\n".join(buf)))
    return blocks


def parse_document(text: str) -> Document:
    """Parse an artifact. Never raises; problems are collected on the Document."""
    doc = Document(text=text)
    front, start, errors = split_front_matter(text)
    doc.errors = list(errors)
    doc.front = front or {}
    lines = text.splitlines()
    current: Entry | None = None
    body: list[str] = []
    in_fields = False
    in_fence = False

    def close() -> None:
        if current is not None:
            current.body = "\n".join(body).strip("\n")

    for idx in range(start, len(lines)):
        line = lines[idx]
        n = idx + 1
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        if not in_fence:
            if line.startswith("## "):
                close()
                current = None
                doc.sections.append(Section(line[3:].strip(), n))
                continue
            m = _HEADING.match(line)
            if m:
                close()
                body = []
                current = Entry(m.group(1), m.group(2).strip(), {}, "", n)
                doc.entries.append(current)
                in_fields = True
                continue
        if current is None:
            continue
        if in_fields and not in_fence:
            fm = _FIELD.match(line)
            if fm:
                value, ok = _parse_value(fm.group(2))
                if not ok:
                    doc.errors.append((n, f"malformed list for '{fm.group(1)}' in {current.id}"))
                current.fields[fm.group(1)] = value
                current.field_lines[fm.group(1)] = n
                continue
            if stripped:
                in_fields = False
            else:
                continue
        body.append(line)
    close()
    return doc
