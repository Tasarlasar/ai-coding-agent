"""Iterate (maintenance) mode: change requests, the affected set, version and changelog helpers.

Everything here is deterministic. The runner decides when to call it; no model is involved.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from agent.factory.formats import Document, Entry, parse_document
from agent.factory.store import valid_run_id

MAX_CR = 4000
# ground truth the new run starts from (the base run stays untouched)
COPY_DOCS = ("spec.md", "design.md", "tasks.md", "tests.md", "docs.md", "release.md")
CR_FILE = ".factory/changerequests.md"
NO_FACTORY = ("no .factory directory in {root}: iterate works on a project built by the factory. "
              "Build it first with: agent factory \"<idea>\" --workspace {root}")
_LOCK = threading.Lock()
_CR_HEAD = re.compile(r"(?m)^### CR-(\d+):")
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


# ---- change request file ----
def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def next_cr_number(text: str) -> int:
    """Next CR number for the text of changerequests.md (1 when empty)."""
    nums = [int(n) for n in _CR_HEAD.findall(text or "")]
    return max(nums, default=0) + 1


def peek_next_cr(root: Path) -> str:
    """The id the next change request of this workspace will get."""
    try:
        text = (Path(root) / CR_FILE).read_text(encoding="utf-8")
    except OSError:
        text = ""
    return f"CR-{next_cr_number(text)}"


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def append_cr(root: Path, base_run: str, run_id: str, text: str, now: str | None = None) -> str:
    """Append the next CR entry to `.factory/changerequests.md` and return its id (for example CR-2)."""
    path = Path(root) / CR_FILE
    with _LOCK:
        try:
            existing = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            existing = "---\nid: changerequests\nstage: all\nauthor: runtime\nstatus: draft\n---\n"
        cr = f"CR-{next_cr_number(existing)}"
        summary = " ".join(text.split())[:200]
        body = "\n".join("> " + ln for ln in text.strip().splitlines())  # quoted so it can never forge a heading
        entry = (f"\n### {cr}: {summary}\nstatus: open\nbase_run: {base_run}\nrun: {run_id}\ncreated: {now or _now()}\n\n"
                 f"{body}\n")
        _write_atomic(path, existing.rstrip("\n") + "\n" + entry)
    return cr


def set_cr_status(root: Path, cr: str, status: str) -> bool:
    """Change the `status:` line of one CR entry (the only edit ever made to an existing entry)."""
    path = Path(root) / CR_FILE
    with _LOCK:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return False
        parts = re.split(r"(?m)^(?=### CR-\d+:)", text)
        done = False
        for i, part in enumerate(parts):
            if part.startswith(f"### {cr}:"):
                parts[i] = re.sub(r"(?m)^status:.*$", f"status: {status}", part, count=1)
                done = True
        if done:
            _write_atomic(path, "".join(parts))
        return done


def read_cr_status(root: Path, cr: str) -> str | None:
    """Return the status of a CR entry, or None."""
    try:
        text = (Path(root) / CR_FILE).read_text(encoding="utf-8")
    except OSError:
        return None
    for part in re.split(r"(?m)^(?=### CR-\d+:)", text):
        if part.startswith(f"### {cr}:"):
            m = re.search(r"(?m)^status:\s*(\S+)", part)
            return m.group(1) if m else None
    return None


# ---- choosing the base run ----
def _state_of(run_dir: Path) -> str:
    try:
        text = (run_dir / "status.md").read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    m = re.search(r"(?m)^state:\s*(\S+)", text)
    return m.group(1) if m else "unknown"


def pick_base(root: Path, run_id: str | None = None, force: bool = False) -> tuple[str | None, str | None]:
    """Return (base run id, None) or (None, clear error). Default: the latest finished (passed) run."""
    runs = Path(root) / ".factory" / "runs"
    if not (Path(root) / ".factory").is_dir():
        return None, NO_FACTORY.format(root=root)
    if run_id is not None:
        if not valid_run_id(run_id) or not (runs / run_id).is_dir():
            return None, f"no such run: {run_id}"
        state = _state_of(runs / run_id)
        if state != "passed" and not force:
            return None, (f"base run {run_id} did not finish (state: {state}); resume it, pick another run with "
                          "--run, or pass --force-base")
        return run_id, None
    ids = sorted((p.name for p in runs.iterdir() if p.is_dir() and valid_run_id(p.name)), reverse=True) \
        if runs.is_dir() else []
    if not ids:
        return None, f"no factory runs found in {Path(root) / '.factory' / 'runs'}; build the project first"
    for rid in ids:
        if _state_of(runs / rid) == "passed":
            return rid, None
    if force:
        return ids[0], None
    return None, ("no finished factory run to iterate on (latest: " + ids[0] + ", state: "
                  + _state_of(runs / ids[0]) + "); finish it or pass --force-base")


def load_docs(run_dir: Path) -> dict[str, Document]:
    """Parse the ground-truth documents of a run directory."""
    out: dict[str, Document] = {}
    for name in COPY_DOCS:
        try:
            out[name] = parse_document((Path(run_dir) / name).read_text(encoding="utf-8"))
        except OSError:
            continue
    return out


# ---- affected set ----
@dataclass
class Affected:
    """IDs touched by a change request, by type, plus how the requirements changed."""
    reqs: set = field(default_factory=set)
    des: set = field(default_factory=set)
    tasks: set = field(default_factory=set)
    tests: set = field(default_factory=set)
    docs: set = field(default_factory=set)
    added_reqs: list = field(default_factory=list)
    changed_reqs: list = field(default_factory=list)
    dropped_reqs: list = field(default_factory=list)

    @property
    def empty(self) -> bool:
        """True when the request changed no requirement, design entry or task."""
        return not (self.reqs or self.des or self.tasks)

    def describe(self) -> dict:
        """JSON friendly, sorted view."""
        def s(v: set) -> list:
            return sorted(v, key=_idkey)
        return {"reqs": s(self.reqs), "des": s(self.des), "tasks": s(self.tasks), "tests": s(self.tests),
                "docs": s(self.docs)}


def _idkey(i: str) -> tuple:
    kind, _, n = i.partition("-")
    return (kind, int(n) if n.isdigit() else 0)


def entry_hash(e: Entry) -> str:
    """Hash of an entry's content. The `cr` field is traceability metadata and does not count as a change."""
    fields = {k: v for k, v in e.fields.items() if k != "cr"}
    blob = json.dumps([e.title, sorted(fields.items()), e.body.strip()], sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _entries(docs: Mapping[str, Document], type_: str) -> dict[str, Entry]:
    return {e.id: e for d in docs.values() for e in d.entries if e.type == type_}


def _changed(old: Mapping[str, Entry], new: Mapping[str, Entry]) -> set:
    return {i for i, e in new.items() if i not in old or entry_hash(old[i]) != entry_hash(e)}


def affected(old_docs: Mapping[str, Document], new_docs: Mapping[str, Document]) -> Affected:
    """Compare entry hashes and follow the links: REQ -> DES -> TASK (and its dependents) -> TEST -> DOC."""
    o = {t: _entries(old_docs, t) for t in ("REQ", "DES", "TASK", "TEST", "DOC")}
    n = {t: _entries(new_docs, t) for t in ("REQ", "DES", "TASK", "TEST", "DOC")}
    out = Affected()
    out.reqs = _changed(o["REQ"], n["REQ"])
    out.added_reqs = sorted((i for i in out.reqs if i not in o["REQ"]), key=_idkey)
    out.dropped_reqs = sorted((i for i in out.reqs if i in o["REQ"] and n["REQ"][i].fields.get("status") == "dropped"
                               and o["REQ"][i].fields.get("status") != "dropped"), key=_idkey)
    out.changed_reqs = sorted((i for i in out.reqs if i in o["REQ"] and i not in out.dropped_reqs), key=_idkey)
    out.des = _changed(o["DES"], n["DES"]) | {i for i, e in n["DES"].items() if out.reqs & set(e.list_field("covers"))}
    out.tasks = _changed(o["TASK"], n["TASK"]) | {
        i for i, e in n["TASK"].items()
        if out.des & set(e.list_field("implements")) or out.reqs & set(e.list_field("reqs"))}
    grew = True
    while grew:  # a task that depends on an affected task is affected too
        grew = False
        for i, e in n["TASK"].items():
            if i not in out.tasks and out.tasks & set(e.list_field("depends")):
                out.tasks.add(i)
                grew = True
    out.tests = _changed(o["TEST"], n["TEST"]) | {
        i for i, e in n["TEST"].items() if out.reqs & set(e.list_field("verifies"))}
    out.docs = _changed(o["DOC"], n["DOC"]) | {
        i for i, e in n["DOC"].items() if out.des & set(e.list_field("describes"))}
    return out


# ---- version and changelog ----
def bump_minor(version: str) -> str:
    """1.2.3 -> 1.3.0. Anything else becomes 0.2.0."""
    m = _VERSION.match(version or "")
    return f"{m.group(1)}.{int(m.group(2)) + 1}.0" if m else "0.2.0"


def base_version(docs: Mapping[str, Document], root: Path | None = None) -> str:
    """Highest release version in release.md, else the VERSION file, else 0.1.0."""
    found = []
    doc = docs.get("release.md")
    for e in (doc.entries if doc else []):
        v = e.fields.get("version")
        if isinstance(v, str) and _VERSION.match(v):
            found.append(tuple(int(x) for x in v.split(".")))
    if found:
        return ".".join(str(x) for x in max(found))
    if root is not None:
        try:
            v = (Path(root) / "VERSION").read_text(encoding="utf-8").strip()
            if _VERSION.match(v):
                return v
        except OSError:
            pass
    return "0.1.0"


def changelog_section(version: str, cr: str, summary: str, a: Affected, req_titles: Mapping[str, str],
                      date: str | None = None) -> str:
    """A Keep a Changelog section. Every item cites a requirement or design ID; nothing is invented."""
    day = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = [f"## [{version}] - {day}", "", f"Change request {cr}: {summary[:200]}", ""]
    def group(title: str, ids: list) -> None:
        if ids:
            lines.append(f"### {title}")
            lines.extend(f"- {req_titles.get(i, i)} ({i}, {cr})" for i in ids)
            lines.append("")
    group("Added", a.added_reqs)
    group("Changed", a.changed_reqs)
    group("Removed", a.dropped_reqs)
    if not (a.added_reqs or a.changed_reqs or a.dropped_reqs):
        others = sorted(a.des | a.tasks, key=_idkey)
        lines += ["### Changed", f"- Internal changes ({', '.join(others)}, {cr})" if others
                  else f"- No functional change ({cr})", ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def _sections(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"(?m)^(?=## \[)", text or "")[1:]]


def ensure_changelog(current: str | None, before: str | None, section: str, version: str) -> str:
    """Return the changelog with `section` added on top of the old entries, never rewriting them.

    `current` is what is on disk after the release agent ran, `before` what was there before it ran.
    """
    current = current or ""
    old = before if before is not None else ""
    if f"## [{version}]" in current and all(s in current for s in _sections(old)):
        return current if current.endswith("\n") else current + "\n"
    base = old if old.strip() else "# Changelog\n"
    idx = base.find("\n## [")
    if base.startswith("## [") or idx < 0:
        head, rest = ("", base) if base.startswith("## [") else (base.rstrip("\n") + "\n\n", "")
        return head + section + ("\n" + rest if rest else "")
    return base[:idx + 1] + section + "\n" + base[idx + 1:].lstrip("\n")


def bump_manifests(root: Path, old: str, new: str) -> list[str]:
    """Write VERSION and update `version` in pyproject.toml / package.json when they hold the old version."""
    root = Path(root)
    written = []
    (root / "VERSION").write_text(new + "\n", encoding="utf-8")
    written.append("VERSION")
    py = root / "pyproject.toml"
    if py.is_file():
        text = py.read_text(encoding="utf-8")
        fixed = re.sub(rf'(?m)^(version\s*=\s*"){re.escape(old)}(")', rf"\g<1>{new}\g<2>", text, count=1)
        if fixed != text:
            py.write_text(fixed, encoding="utf-8")
            written.append("pyproject.toml")
    pk = root / "package.json"
    if pk.is_file():
        text = pk.read_text(encoding="utf-8")
        fixed = re.sub(rf'("version"\s*:\s*"){re.escape(old)}(")', rf"\g<1>{new}\g<2>", text, count=1)
        if fixed != text:
            pk.write_text(fixed, encoding="utf-8")
            written.append("package.json")
    return written


def render_cr_section(cr: str, summary: str, base_run: str, a: Affected, kept_tasks: list, tests: str,
                      version: str) -> str:
    """The 'Change request' block appended to DELIVERY_REPORT.md."""
    d = a.describe()
    def j(v: list) -> str:
        return ", ".join(v) or "none"
    return "\n".join([
        "", f"## Change request {cr}", "", f"- Request: {summary[:300]}", f"- Base run: `{base_run}`",
        f"- Version: {version}", f"- Changed requirements: {j(d['reqs'])}", f"- Affected design: {j(d['des'])}",
        f"- Tasks re-run: {j(d['tasks'])}", f"- Tasks kept as they were: {j(sorted(kept_tasks, key=_idkey))}",
        f"- Tests affected: {j(d['tests'])}", f"- Documents regenerated: {j(d['docs'])}",
        f"- Regression run: {tests}", ""])
