"""Black-box stub factory runs for every stack (scripts/blackbox_factory.py). Offline, about 6 s per stack."""
import importlib.util
import sys
import shutil
from pathlib import Path
import pytest
SPEC = importlib.util.spec_from_file_location("blackbox_factory", Path(__file__).resolve().parent.parent / "scripts/blackbox_factory.py")
bb = importlib.util.module_from_spec(SPEC)
sys.modules["blackbox_factory"] = bb
SPEC.loader.exec_module(bb)
@pytest.mark.blackbox
@pytest.mark.parametrize("stack", bb.STACKS)
def test_blackbox_factory_stack(stack):
    if stack in ("node", "static-web") and shutil.which("node") is None:
        pytest.skip("node is not installed")
    rep = bb.run_stack(stack)
    assert rep.checks and not rep.failed, "\n".join(f"{c.name}: {c.detail}" for c in rep.failed)


@pytest.mark.blackbox
def test_blackbox_msh_subsystems():
    rep = bb.run_msh()
    assert rep.checks and not rep.failed, "\n".join(f"{c.name}: {c.detail}" for c in rep.failed)
