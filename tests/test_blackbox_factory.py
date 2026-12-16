"""Verify real CLI permission handling with scripted model responses."""
import pytest

from scripts.blackbox_factory import run_goal


@pytest.mark.blackbox
@pytest.mark.parametrize("allow", [True, False])
def test_goal_cli(allow):
    run_goal(allow)
