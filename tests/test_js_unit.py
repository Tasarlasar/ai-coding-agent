"""Run the frontend unit tests (pure JS modules) with node's built-in test runner. Skipped without node >= 18."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC_JS = ROOT / "agent" / "ide" / "static" / "js"
def _node():
    node = shutil.which("node")
    if node is None:
        return None
    out = subprocess.run([node, "--version"], capture_output=True, text=True, check=False).stdout.strip().lstrip("v")
    try:
        return node if int(out.split(".")[0]) >= 18 else None
    except ValueError:
        return None
@pytest.mark.skipif(_node() is None, reason="node >= 18 is not installed")
def test_frontend_unit_tests(tmp_path):
    js = tmp_path / "js"
    shutil.copytree(STATIC_JS, js)
    (js / "package.json").write_text('{"type": "module"}')   # the shipped files are plain ES modules
    env = {**os.environ, "IDE_JS": str(js)}
    res = subprocess.run([_node(), "--test", *map(str, sorted((ROOT / "tests" / "js").glob("*.test.mjs")))], capture_output=True, text=True, env=env, timeout=120, check=False)
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-1500:]
