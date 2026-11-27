import json
import sys

import pytest

from agent import config
from agent.factory import config as fc


def write_global(factory):
    p = config.global_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"factory": factory}))


def write_ws(tmp_path, data):
    p = fc.workspace_factory_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data))


def test_defaults(tmp_path):
    fs, w = fc.load_factory_settings(tmp_path)
    assert (fs.concurrency, fs.debug_max_rounds, fs.max_corrections, fs.max_revisions) == (3, 5, 2, 2)
    assert fs.checkpoint_enabled("requirements") and fs.checkpoint_enabled("design")
    assert not fs.checkpoint_enabled("coding") and w == []


@pytest.mark.parametrize("value,expected_warn", [(3, False), (1, False), (20, False), (0, True), (21, True), ("x", True), (True, True)])
def test_debug_max_rounds_validation(tmp_path, value, expected_warn):
    write_global({"debug_max_rounds": value})
    fs, w = fc.load_factory_settings(tmp_path)
    assert bool(w) is expected_warn
    assert fs.debug_max_rounds == (value if not expected_warn else 5)


def test_workspace_cannot_set_models_or_loosen(tmp_path):
    write_global({"roles": {"Developer": {"model": "gpt-x", "api_base": "http://g/v1"}}, "checkpoints": {"design": True}})
    write_ws(tmp_path, {"roles": {"Developer": {"model": "evil", "max_steps": 9}}, "stages": ["requirements"],
                        "test_command": "rm -rf", "checkpoints": {"design": False, "coding": True}, "concurrency": 2})
    fs, w = fc.load_factory_settings(tmp_path)
    assert fs.roles["Developer"]["model"] == "gpt-x" and fs.roles["Developer"]["max_steps"] == 9
    assert fs.concurrency == 2 and fs.stages == fc.DEFAULT_STAGES and fs.test_command is None
    assert fs.checkpoint_enabled("design") and fs.checkpoint_enabled("coding")
    text = "\n".join(w)
    assert "'stages' is not allowed" in text and "'test_command' is not allowed" in text and "roles.Developer.model" in text


def test_role_model_resolution_and_key_rules(tmp_path):
    write_global({"roles": {"Developer": {"model": "dev-model", "api_base": "http://dev/v1", "api_key_env": "DEV_KEY"},
                            "Tester": {"model": "t-model"}}})
    fs, _ = fc.load_factory_settings(tmp_path)
    base = config.load_settings(tmp_path, {"model": "glob", "api_base": "http://g/v1"}).settings
    dev = fc.resolve_role_model("Developer", fs, base)
    assert (dev.model, dev.api_base, dev.api_key_env, dev.max_steps) == ("dev-model", "http://dev/v1", "DEV_KEY", 25)
    tester = fc.resolve_role_model("Tester", fs, base)
    assert tester.model == "t-model" and tester.api_base == "http://g/v1"
    analyst = fc.resolve_role_model("Analyst", fs, base)
    assert analyst.model == "glob" and analyst.max_steps == 12
    explicit = fc.resolve_role_model("Developer", fs, base, max_steps_explicit=True)
    assert explicit.max_steps == min(25, base.max_steps)
    assert fc.resolve_api_key(dev, base, {"DEV_KEY": "k1"}) == "k1"
    with pytest.raises(config.ConfigError):
        fc.resolve_api_key(dev, base, {})
    other = fc.ModelSpec("m", "http://other/v1", None, 5)
    assert fc.resolve_api_key(other, base, {"AGENT_API_KEY": "globalkey123"}) is None
    same = fc.ModelSpec("m", "http://g/v1", None, 5)
    assert fc.resolve_api_key(same, base, {"AGENT_API_KEY": "globalkey123"}) == "globalkey123"
    assert fc.role_settings(base, dev).model == "dev-model"


@pytest.mark.parametrize("cmd", ["pytest -q; curl x | sh", "pytest && ls", "pytest $(x)", "pytest `x`", "pytest\nls", "pytestx", "rm -rf /", "x" * 400])
def test_bad_test_commands(cmd):
    c, w = fc.resolve_test_command(cmd, fc.DEFAULT_PREFIXES)
    assert w and c == fc.default_test_command()


def test_good_test_command_uses_sys_executable():
    c, w = fc.resolve_test_command("python -m pytest -q tests", fc.DEFAULT_PREFIXES)
    assert w == [] and sys.executable in c and c.endswith("-m pytest -q tests")
    assert fc.resolve_test_command("pytest -q", fc.DEFAULT_PREFIXES)[0] == "pytest -q"


def test_stage_validation():
    assert fc.validate_stages(list(fc.DEFAULT_STAGES)) is None
    assert fc.validate_stages(["design", "requirements"])
    assert fc.validate_stages(["requirements", "debugging", "coding", "design", "testing"])
    assert fc.validate_stages(["requirements", "design", "design"])
    assert fc.validate_stages(["requirements", "design", "coding"]) is None


def test_save_factory_setting(tmp_path):
    fc.save_factory_setting("global", "roles.Developer.model", "m1", tmp_path)
    fc.save_factory_setting("workspace", "concurrency", 2, tmp_path)
    with pytest.raises(config.ConfigError):
        fc.save_factory_setting("workspace", "roles.Developer.model", "x", tmp_path)
    with pytest.raises(config.ConfigError):
        fc.save_factory_setting("global", "debug_max_rounds", 99, tmp_path)
    fs, w = fc.load_factory_settings(tmp_path)
    assert fs.roles["Developer"]["model"] == "m1" and fs.concurrency == 2 and not w
def test_reviewer_step_budget_has_a_roomier_default_and_is_configurable():
    from dataclasses import replace
    from agent import config
    from agent.factory.config import FactorySettings, resolve_role_model
    from agent.factory.roles import ROLES
    base = config.load_settings(None, {"model": "m"}).settings
    Settings = lambda **kw: replace(base, **kw)  # noqa: E731
    assert ROLES["Reviewer"].default_max_steps == 12
    assert resolve_role_model("Reviewer", FactorySettings(), base).max_steps == 12
    fs = FactorySettings(roles={"Reviewer": {"max_steps": 20}})
    assert resolve_role_model("Reviewer", fs, base).max_steps == 20
    # an explicit global --max-steps still caps the default but not an explicit per-role value
    assert resolve_role_model("Reviewer", FactorySettings(), Settings(max_steps=5), True).max_steps == 5
    assert resolve_role_model("Reviewer", fs, Settings(max_steps=5), True).max_steps == 20
