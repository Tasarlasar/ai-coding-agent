"""Offline CLI verification with a fresh workspace per permission decision."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def run_goal(allow):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        work = root / "work"
        work.mkdir()
        env = dict(os.environ, AGENT_CONFIG_DIR=str(root / "config"))
        result = subprocess.run(
            [sys.executable, "-m", "agent", "factory", "demo", "--workspace", str(work), "--stub"],
            cwd=Path(__file__).resolve().parents[1], env=env, timeout=45,
            input="a\n" if allow else "n\nn\n", capture_output=True, text=True, check=False)
        summaries = list(work.glob(".factory/runs/*/summary.json"))
        assert len(summaries) == 1, (result.stdout, result.stderr)
        summary = json.loads(summaries[0].read_text())
        assert result.returncode == 1 and summary["calls"] == (9 if allow else 8), summary
        assert summary["outcome"] == ("unverified" if allow else "unresolved")
        assert (work / "demo.py").exists() is allow and (work / "test_demo.py").exists() is allow
        assert not (work / "spec.md").exists()
        assert any("explorer" in line for line in summary["trace"])


if __name__ == "__main__":
    for decision in (True, False):
        run_goal(decision)
        print("PASS", "allow writes" if decision else "deny writes")
