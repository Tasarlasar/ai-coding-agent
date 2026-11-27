import shutil
import subprocess
import threading

import pytest

from agent.factory.gitlock import GitGuard

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git(root, *a):
    return subprocess.run(["git", *a], cwd=root, capture_output=True, text=True)


def test_parallel_commits_serialized_and_repo_valid(tmp_path):
    git(tmp_path, "init", "-q")
    guard = GitGuard(tmp_path)

    def work(i):
        (tmp_path / f"f{i}.txt").write_text(str(i))
        guard.commit([f"f{i}.txt"], f"add {i}", "Developer")
    ts = [threading.Thread(target=work, args=(i,)) for i in range(3)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert guard.max_active == 1
    assert git(tmp_path, "fsck").returncode == 0
    assert len(git(tmp_path, "log", "--oneline").stdout.splitlines()) == 3


def test_not_own_repo_warns_and_skips(tmp_path):
    git(tmp_path, "init", "-q")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "a.txt").write_text("x")
    events = []

    class Bus:
        def publish(self, t, **k): events.append((t, k))
    assert GitGuard(sub, bus=Bus()).commit(["a.txt"], "m", "Developer") is None
    assert events and events[0][0] == "warning"
    assert git(tmp_path, "log").returncode != 0  # parent repo untouched


def test_disabled_and_escape(tmp_path):
    assert GitGuard(tmp_path, enabled=False).commit(["x"], "m", "R") is None
    git(tmp_path, "init", "-q")
    assert GitGuard(tmp_path).commit(["../x"], "m", "R") is None
