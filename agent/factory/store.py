"""The per-run `.factory/runs/<id>/` directory: atomic writes, ownership, status, audit."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import random
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from agent.factory.formats import Document, parse_document, stamp_updated
from agent.factory.testrun import TestRun

RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
RUNTIME = "runtime"
STAGE_AUTHORS = {"requirements": "Analyst", "design": "Architect", "testing": "Tester", "documentation": "Writer",
                 "quality": "Reviewer", "security": "SecurityAuditor", "release": "DevOps",
                 "acceptance": "Integrator"}
FIXED_OWNERS = {"spec.md": "Analyst", "design.md": "Architect", "tasks.md": "Architect",
                "tests.md": "Tester", "docs.md": "Writer", "code-review.md": "Reviewer",
                "security.md": "SecurityAuditor", "release.md": "DevOps", "acceptance.md": "Integrator"}
EXTRAS_KEYS = ("revisions", "corrections", "author_runs", "debug_rounds", "pending_checkpoint",
               "last_test_exit", "last_test_pass_rate", "metrics", "state", "segments", "approved", "reviewed",
               "iterate_of", "cr")
MERGED_KEYS = ("revisions", "corrections", "author_runs", "reviewed")


class OwnershipError(Exception):
    """Raised when a role writes an artifact it does not own."""


def valid_run_id(value: str) -> bool:
    """True if value is a well-formed run id (no path separators, no `..`)."""
    return isinstance(value, str) and bool(RUN_ID_RE.match(value))


def owner_of(name: str) -> str:
    """Return the role allowed to write an artifact name (relative to the run dir)."""
    if name in FIXED_OWNERS:
        return FIXED_OWNERS[name]
    m = re.match(r"^handoffs/([a-z]+)\.md$", name)
    if m and m.group(1) in STAGE_AUTHORS:
        return STAGE_AUTHORS[m.group(1)]
    if re.match(r"^reviews/[a-z]+\.md$", name):
        return "Reviewer"
    return RUNTIME


class UserTouched:
    """Thread-safe set of workspace-relative paths the human changed during a run."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._paths: set[str] = set()

    def add(self, path: str) -> None:
        """Record a path."""
        with self._lock:
            self._paths.add(path)

    def contains(self, path: str) -> bool:
        """True if the path (or a parent directory) was recorded."""
        with self._lock:
            return any(path == p or path.startswith(p.rstrip("/") + "/") for p in self._paths)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def snapshot_hashes(root: Path, ignore: Callable[[str], bool], max_files: int = 20000,
                    max_seconds: float = 10.0, now: Callable[[], float] = time.monotonic) -> dict[str, str] | None:
    """Map relative path to SHA-256 for the workspace, or None when a bound is hit."""
    start, out = now(), {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        dirnames[:] = sorted(d for d in dirnames
                             if not ignore(d if rel_dir == "." else f"{rel_dir}/{d}"))
        for name in sorted(filenames):
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if ignore(rel):
                continue
            if len(out) >= max_files or now() - start > max_seconds:
                return None
            p = Path(dirpath) / name
            try:
                st = p.lstat()
                if p.is_symlink():
                    out[rel] = "link:" + os.readlink(p)
                elif st.st_size > 1_000_000:
                    out[rel] = f"{st.st_size}:{st.st_mtime_ns}"
                else:
                    out[rel] = _sha(p.read_bytes())
            except OSError:
                continue
    return out


class RunStore:
    """Owns one run directory. Every artifact write is atomic and ownership-checked."""

    def __init__(self, workspace_root: Path, run_id: str, now: Callable[[], str] = _utc_now) -> None:
        self.workspace_root = Path(workspace_root)
        self.run_id = run_id
        self.dir = self.workspace_root / ".factory" / "runs" / run_id
        self._now = now
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._expected: dict[str, str] = {}
        self._status_lock = threading.RLock()
        self._extras: dict[str, Any] = {}
        self._snapshot: tuple = ()
        self._front: dict[str, Any] = {}
        self.last_test_run: TestRun | None = None
        self.approved_hash: dict[str, str] = {}

    # ---- creation ----
    @classmethod
    def create(cls, workspace_root: Path, now: Callable[[], str] = _utc_now) -> "RunStore":
        """Create a fresh run directory; regenerate the id on collision."""
        base = Path(workspace_root) / ".factory" / "runs"
        base.mkdir(parents=True, exist_ok=True)
        while True:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            run_id = f"{stamp}-{random.randrange(16 ** 4):04x}"
            try:
                (base / run_id).mkdir()
                break
            except FileExistsError:
                continue
        store = cls(workspace_root, run_id, now)
        for sub in ("handoffs", "reviews", "history", "changes"):
            (store.dir / sub).mkdir()
        return store

    @classmethod
    def open(cls, workspace_root: Path, run_id: str) -> "RunStore":
        """Open an existing run. Raises ValueError for a malformed id and FileNotFoundError if absent."""
        if not valid_run_id(run_id):
            raise ValueError("invalid run id")
        store = cls(workspace_root, run_id)
        if not store.dir.is_dir():
            raise FileNotFoundError("no such run")
        for f in store.dir.rglob("*"):  # trust what is on disk when a run is resumed
            rel = f.relative_to(store.dir).as_posix()
            if f.is_file() and rel != "status.md" and ".tmp." not in f.name and not rel.startswith("changes/"):
                store._expected[rel] = _sha(f.read_bytes())
        return store

    # ---- helpers ----
    def _lock_for(self, name: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(name, threading.Lock())

    def path(self, name: str) -> Path:
        """Path of an artifact inside the run directory (rejects traversal)."""
        if not name or name.startswith("/") or ".." in name.split("/") or "\0" in name:
            raise ValueError(f"bad artifact name: {name!r}")
        return self.dir / name

    def check_owner(self, role: str, name: str) -> None:
        """Raise OwnershipError unless the role owns the artifact (runtime may write anything)."""
        if role != RUNTIME and owner_of(name) != role:
            raise OwnershipError(f"{role} does not own {name}")

    def run_relative(self, workspace_rel: str) -> str | None:
        """Return the run-dir-relative name for a workspace-relative path, or None if outside the run dir."""
        prefix = f".factory/runs/{self.run_id}/"
        return workspace_rel[len(prefix):] if workspace_rel.startswith(prefix) else None

    # ---- artifacts ----
    def write_artifact(self, name: str, text: str, writer_role: str) -> Path:
        """Atomically write an artifact, stamping `updated:` in the same replace."""
        self.check_owner(writer_role, name)
        path = self.path(name)
        with self._lock_for(name):
            data = stamp_updated(text, self._now()).encode("utf-8") if name.endswith(".md") else text.encode("utf-8")
            _atomic_write(path, data)
            self._expected[name] = _sha(data)
        return path

    def read(self, name: str) -> str | None:
        """Return artifact text, or None when absent."""
        try:
            return self.path(name).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None

    def parse(self, name: str) -> Document | None:
        """Parse an artifact, or None when absent."""
        text = self.read(name)
        return parse_document(text) if text is not None else None

    def parse_all(self) -> dict[str, Document]:
        """Parse every ground-truth artifact that exists."""
        out: dict[str, Document] = {}
        for name in ("spec.md", "design.md", "tasks.md", "tests.md", "docs.md", "code-review.md", "security.md",
                     "release.md", "acceptance.md"):
            doc = self.parse(name)
            if doc is not None:
                out[name] = doc
        return out

    def write_runtime(self, name: str, text: str) -> Path:
        """Write a runtime-owned file (status, trace, summary, idea)."""
        return self.write_artifact(name, text, RUNTIME)

    def save_history(self, name: str) -> None:
        """Copy the current version of an artifact into history/ before a rerun."""
        text = self.read(name)
        if text is None:
            return
        base = name.replace("/", "_")
        k = 1
        while (self.dir / "history" / f"{base}.v{k}.md").exists():
            k += 1
        self.write_runtime(f"history/{base}.v{k}.md", text)

    def write_handoff(self, stage: str, text: str) -> None:
        """Write a handoff summary (at most 1500 chars) as the runtime."""
        body = f"---\nid: handoff-{stage}\nstage: {stage}\nauthor: runtime\nstatus: final\n---\n## Summary\n{text[:1500]}\n"
        self.write_runtime(f"handoffs/{stage}.md", body)

    def read_handoff(self, stage: str) -> str | None:
        """Return the Summary text of a handoff, or None."""
        text = self.read(f"handoffs/{stage}.md")
        if text is None:
            return None
        return text.split("## Summary", 1)[-1].strip()[:1500]

    def add_unknown(self, question: str, default: str, asked_by: str) -> str:
        """Append an UNKNOWN entry under the questions lock and return its ID."""
        with self._lock_for("questions.md"):
            existing = self.read("questions.md") or ("---\nid: questions\nstage: all\nauthor: runtime\n"
                                                     "status: draft\n---\n")
            n = len(re.findall(r"(?m)^### UNKNOWN-\d+:", existing)) + 1
            q = " ".join(question.split())
            d = " ".join(default.split())
            entry = f"\n### UNKNOWN-{n}: {q}\ndefault: {d}\nasked_by: {asked_by}\n"
            data = stamp_updated(existing + entry, self._now()).encode("utf-8")
            _atomic_write(self.path("questions.md"), data)
            self._expected["questions.md"] = _sha(data)
        return f"UNKNOWN-{n}"

    def open_unknowns(self) -> list[tuple[str, str, str]]:
        """Return (id, question, default) for UNKNOWN entries without an answer."""
        doc = self.parse("questions.md")
        if doc is None:
            return []
        return [(e.id, e.title, str(e.fields.get("default", ""))) for e in doc.entries if not e.fields.get("answer")]

    def answer_unknowns(self, note: str) -> None:
        """Write the human's note as `answer:` on every open UNKNOWN."""
        with self._lock_for("questions.md"):
            text = self.read("questions.md")
            if text is None or not note.strip():
                return
            out, in_open = [], False
            lines = text.splitlines()
            doc = parse_document(text)
            open_ids = {e.id for e in doc.entries if not e.fields.get("answer")}
            for ln in lines:
                out.append(ln)
                m = re.match(r"^### (UNKNOWN-\d+):", ln)
                if m and m.group(1) in open_ids:
                    out.append(f"answer: {' '.join(note.split())}")
            data = ("\n".join(out) + "\n").encode("utf-8")
            _atomic_write(self.path("questions.md"), data)
            self._expected["questions.md"] = _sha(data)

    # ---- test runs ----
    def write_test_run(self, run: TestRun) -> None:
        """Persist the newest test run as tests-last.md and keep it in memory."""
        def n(v: Any) -> str:
            return "none" if v is None else str(v)
        text = (f"---\nid: tests-last\nstage: testing\nauthor: runtime\nstatus: final\n"
                f"exit_code: {n(run.exit_code)}\npassed: {n(run.passed_n)}\nfailed: {n(run.failed_n)}\n"
                f"total: {n(run.total)}\nskipped: {'yes' if run.skipped else 'no'}\nok: {'yes' if run.passed else 'no'}\ncommand: {run.command}\n---\n{run.output}\n")
        self.write_runtime("tests-last.md", text)
        self.last_test_run = run

    def clear_test_run(self) -> None:
        """Forget the current test run (used when tests are about to re-run)."""
        self.last_test_run = None
        try:
            self.path("tests-last.md").unlink()
        except FileNotFoundError:
            pass
        self._expected.pop("tests-last.md", None)

    def read_test_run(self) -> TestRun | None:
        """Restore the newest test run from disk (resume)."""
        text = self.read("tests-last.md")
        if text is None:
            return None
        doc = parse_document(text)
        f = doc.front

        def i(key: str) -> int | None:
            v = f.get(key, "none")
            return int(v) if isinstance(v, str) and v.lstrip("-").isdigit() else None
        body = text.split("\n---\n", 1)[-1] if "\n---\n" in text else ""
        run = TestRun(f.get("ok") == "yes", i("exit_code"), body.strip("\n"), i("total"), i("failed"),
                      i("passed"), str(f.get("command", "")), f.get("skipped") == "yes")
        self.last_test_run = run
        return run

    # ---- status ----
    def update_extras(self, **kv: Any) -> None:
        """Merge worker-owned status fields and flush status.md."""
        for key in kv:
            if key not in EXTRAS_KEYS:
                raise ValueError(f"unknown status key: {key}")
        with self._status_lock:
            for key, value in kv.items():
                if key in MERGED_KEYS and isinstance(value, dict):
                    self._extras.setdefault(key, {}).update(value)
                else:
                    self._extras[key] = value
            self.flush_status()

    def extras(self) -> dict[str, Any]:
        """Return a copy of the extras."""
        with self._status_lock:
            return json.loads(json.dumps(self._extras, default=str))

    def set_snapshot(self, snapshot: Sequence[tuple]) -> None:
        """Coordinator only: replace the node table and flush status.md."""
        with self._status_lock:
            self._snapshot = tuple(snapshot)
            self.flush_status()

    def snapshot_copy(self) -> tuple:
        """Return the last published node snapshot."""
        with self._status_lock:
            return self._snapshot

    def set_front(self, **kv: Any) -> None:
        """Set static front matter keys (run id, settings hash, test command)."""
        with self._status_lock:
            self._front.update(kv)

    def flush_status(self) -> None:
        """Render and atomically write status.md while holding the status lock."""
        with self._status_lock:
            text = render_status(self.run_id, self._front, self._extras, self._snapshot)
            data = text.encode("utf-8")
            _atomic_write(self.dir / "status.md", data)
            self._expected["status.md"] = _sha(data)

    def read_status(self) -> dict[str, Any]:
        """Parse status.md front matter written by a previous process (resume)."""
        text = self.read("status.md")
        if text is None:
            return {}
        doc = parse_document(text)
        out: dict[str, Any] = {}
        for k, v in doc.front.items():
            if isinstance(v, str) and v[:1] in "{[":
                try:
                    out[k] = json.loads(v)
                    continue
                except ValueError:
                    pass
            out[k] = v
        rows = []
        for line in text.splitlines():
            if line.startswith("| ") and not line.startswith("| node") and not line.startswith("|---"):
                rows.append([c.strip() for c in line.strip("|").split("|")])
        out["_rows"] = rows
        return out

    # ---- audit ----
    def audit_run_dir(self) -> list[str]:
        """Return run-dir paths that are unrecorded, tampered with, or missing."""
        bad: list[str] = []
        seen: set[str] = set()
        for p in sorted(self.dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(self.dir).as_posix()
            seen.add(rel)
            if rel.startswith("changes/") or ".tmp." in p.name or rel == "status.md":
                continue
            with self._lock_for(rel):
                want = self._expected.get(rel)
                try:
                    have = _sha(p.read_bytes())
                except OSError:
                    continue
                if want is None or want != have:
                    bad.append(rel)
        for rel in self._expected:
            # a file written after the scan above (parallel stages) is not a missing file
            if rel not in seen and rel != "status.md" and not (self.dir / rel).exists():
                bad.append(rel)
        return sorted(set(bad))


def render_status(run_id: str, front: dict, extras: dict, snapshot: Sequence[tuple]) -> str:
    """Render status.md from the static front matter, extras and the node table."""
    def j(v: Any) -> str:
        return json.dumps(v, sort_keys=True, default=str)
    lines = ["---", f"run_id: {run_id}"]
    for k in sorted(front):
        lines.append(f"{k}: {front[k]}")
    for k in sorted(extras):
        v = extras[k]
        lines.append(f"{k}: {v if isinstance(v, (str, int, float)) or v is None else j(v)}")
    lines += ["---", "", "| node | stage | role | status | attempts | started | ended |",
              "|---|---|---|---|---|---|---|"]
    for node, status, attempts, started, ended in snapshot:
        lines.append(f"| {node.id} | {node.stage} | {node.role or '-'} | {getattr(status, 'value', status)} | "
                     f"{attempts} | {started or '-'} | {ended or '-'} |")
    return "\n".join(lines) + "\n"
