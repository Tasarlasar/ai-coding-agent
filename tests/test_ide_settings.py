import json
import os
import stat

from agent import config
from tests.ide_helpers import run, running


def test_settings_view_has_no_key_value_and_key_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", "env-secret-value-1234")

    async def go():
        async with running(tmp_path) as (server, s, base):
            h = {"Origin": base}
            async with s.get(base + "/api/settings") as r:
                text = await r.text()
                body = json.loads(text)
            assert body["key_set"] is True and "env-secret-value-1234" not in text
            assert body["settings"]["permissions"]["write"] == "ask" and set(body["roles"]) >= {"Analyst", "Reviewer"}
            secret = "sk-test-0123456789abcdef"
            async with s.post(base + "/api/settings/api_key", json={"key": secret}, headers=h) as r:
                assert r.status == 200 and secret not in await r.text()
            async with s.get(base + "/api/settings") as r:
                assert secret not in await r.text()
            path = config.credentials_path()
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            monkeypatch.delenv("AGENT_API_KEY")
            assert config.resolve_api_key(os.environ) == secret
            async with s.post(base + "/api/settings/api_key", json={"key": "  "}, headers=h) as r:
                assert r.status == 400
    run(go())


def test_settings_save_scopes_and_validation(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            h = {"Origin": base}
            async def put(scope, key, value):
                async with s.put(base + "/api/settings", json={"scope": scope, "key": key, "value": value}, headers=h) as r:
                    return r.status, await r.json()
            assert (await put("global", "model", "gpt-test"))[0] == 200
            assert config.load_settings(None).settings.model == "gpt-test"
            for key in ("model", "api_base", "api_key"):
                status, body = await put("workspace", key, "x")
                assert (status, body["error"]) == (403, "global_only"), key
            assert not (server.config.workspace.root / ".agent" / "config.json").exists()
            assert (await put("workspace", "permissions.shell", "deny"))[0] == 200
            assert config.load_settings(server.config.workspace.root).settings.permissions["shell"] == "deny"
            assert (await put("workspace", "permissions.shell", None))[0] == 200
            assert (await put("global", "permissions.write", "maybe"))[0] == 400
            assert (await put("global", "max_steps", 0))[0] == 400
            assert (await put("bogus", "max_steps", 5))[0] == 400
            # factory keys
            assert (await put("global", "factory.concurrency", 4))[0] == 200
            assert (await put("global", "factory.roles.Developer.model", "dev-model"))[0] == 200
            assert (await put("workspace", "factory.roles.Developer.model", "x"))[0] == 403
            assert (await put("global", "factory.debug_max_rounds", 99))[0] == 400
            async with s.get(base + "/api/settings") as r:
                body = await r.json()
            assert body["factory"]["concurrency"] == 4 and body["roles"]["Developer"]["effective_model"] == "dev-model"
            assert body["factory"]["debug_max_rounds"] == 5
    run(go())


def test_workspace_loosening_is_ignored_until_honored(tmp_path):
    ws = tmp_path / "ws"
    (ws / ".agent").mkdir(parents=True)
    (ws / ".agent" / "config.json").write_text(json.dumps({"permissions": {"write": "allow"}}))

    async def go():
        async with running(tmp_path) as (server, s, base):
            async with s.get(base + "/api/settings") as r:
                body = await r.json()
            assert body["settings"]["permissions"]["write"] == "ask" and body["loosened"] == {"write": "ask"}
            assert any("write=allow" in w for w in body["warnings"])
            async with s.post(base + "/api/settings/honor_loosening", json={"honor": True}, headers={"Origin": base}) as r:
                assert r.status == 200
            async with s.get(base + "/api/settings") as r:
                assert (await r.json())["settings"]["permissions"]["write"] == "allow"
            async with s.post(base + "/api/settings/honor_loosening", json={"honor": "yes"}, headers={"Origin": base}) as r:
                assert r.status == 400
    run(go())
def test_per_role_and_numeric_fields_can_be_cleared_back_to_the_default(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            h = {"Origin": base}
            ws = server.config.workspace.root
            async def put(scope, key, value):
                async with s.put(base + "/api/settings", json={"scope": scope, "key": key, "value": value}, headers=h) as r:
                    return r.status, await r.json()
            async def view():
                async with s.get(base + "/api/settings") as r:
                    return await r.json()
            await put("global", "model", "global-model")
            await put("global", "api_base", "http://localhost:9/v1")
            for key, val in (("model", "dev-model"), ("api_base", "http://localhost:8/v1"), ("api_key_env", "DEV_KEY"),
                             ("max_steps", 30)):
                assert (await put("global", f"factory.roles.Developer.{key}", val))[0] == 200
            role = (await view())["roles"]["Developer"]
            assert role["model"] == "dev-model" and role["api_base"] == "http://localhost:8/v1" and role["max_steps"] == 30
            # clear each field: it falls back to the global value / role default
            for key in ("model", "api_base", "api_key_env", "max_steps"):
                assert (await put("global", f"factory.roles.Developer.{key}", None))[0] == 200, key
            body = await view()
            role = body["roles"]["Developer"]
            assert role["model"] is None and role["api_base"] is None and role["api_key_env"] is None and role["max_steps"] is None
            assert role["effective_model"] == "stub" and role["default_max_steps"] == 25  # the server override wins
            raw = json.loads(config.global_config_path().read_text())
            assert "roles" not in raw.get("factory", {}), raw          # empty containers are pruned
            # numeric factory field and a base setting
            await put("global", "factory.concurrency", 6)
            await put("global", "max_steps", 40)
            assert (await put("global", "factory.concurrency", None))[0] == 200
            assert (await put("global", "max_steps", None))[0] == 200
            body = await view()
            assert body["factory"]["concurrency"] == 3 and body["settings"]["max_steps"] == 25
            # workspace-level step limit can be cleared too, and unsetting something never set is fine
            assert (await put("workspace", "factory.roles.Reviewer.max_steps", 20))[0] == 200
            assert (await view())["roles"]["Reviewer"]["max_steps"] == 20
            assert (await put("workspace", "factory.roles.Reviewer.max_steps", None))[0] == 200
            assert (await view())["roles"]["Reviewer"]["max_steps"] is None
            assert (await put("global", "factory.roles.Tester.model", None))[0] == 200
            assert not (ws / ".agent" / "factory.json").read_text().strip().strip("{}").strip() if (ws / ".agent" / "factory.json").exists() else True
    run(go())
def test_clear_role_field_with_delete_and_persist(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            h = {"Origin": base}
            async with s.put(base + "/api/settings", json={"scope": "global", "key": "factory.roles.Developer.model", "value": "dev-model"}, headers=h) as r:
                assert r.status == 200
            async with s.delete(base + "/api/settings", params={"scope": "global", "key": "factory.roles.Developer.model"}, headers=h) as r:
                body = await r.json()
                assert r.status == 200 and body["settings"]["roles"]["Developer"]["model"] is None
            async with s.get(base + "/api/settings") as r:
                assert (await r.json())["roles"]["Developer"]["model"] is None
            assert "dev-model" not in config.global_config_path().read_text()
            async with s.delete(base + "/api/settings", params={"scope": "workspace", "key": "factory.roles.Developer.model"}, headers=h) as r:
                assert r.status == 403
            async with s.delete(base + "/api/settings", params={"scope": "global", "key": "bogus"}, headers=h) as r:
                assert r.status == 400
            async with s.delete(base + "/api/settings", params={"scope": "global"}, headers=h) as r:
                assert r.status == 400
    run(go())
def test_delete_requires_origin_and_auth(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            async with s.delete(base + "/api/settings", params={"scope": "global", "key": "max_steps"}, headers={"Origin": "http://evil.example"}) as r:
                assert r.status == 403
        async with running(tmp_path, authed=False) as (server, s, base):
            async with s.get(base + "/api/settings/raw", params={"scope": "global"}) as r:
                assert r.status in (401, 403)
    run(go())
def test_raw_json_view_masks_secrets_and_has_no_key_in_any_response(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", "env-secret-value-9999")
    async def go():
        async with running(tmp_path) as (server, s, base):
            h = {"Origin": base}
            secret = "sk-raw-view-secret-4242"
            async with s.post(base + "/api/settings/api_key", json={"key": secret}, headers=h) as r:
                assert r.status == 200
            # a hand-edited file with a secret-looking field must still be masked
            path = config.global_config_path()
            data = json.loads(path.read_text()) if path.exists() else {}
            data.update({"api_key": "sk-hand-edited-777", "factory": {"roles": {"Developer": {"model": "m", "api_key": "sk-role-888", "api_key_env": "MY_KEY_VAR"}}}})
            path.write_text(json.dumps(data))
            ws = server.config.workspace.root
            (ws / ".agent").mkdir(exist_ok=True)
            (ws / ".agent" / "config.json").write_text(json.dumps({"max_steps": 9, "token": "tok-999"}))
            seen = []
            for url in ("/api/settings", "/api/settings/raw?scope=global", "/api/settings/raw?scope=workspace"):
                async with s.get(base + url) as r:
                    assert r.status == 200
                    seen.append(await r.text())
            blob = "\n".join(seen)
            for leak in (secret, "env-secret-value-9999", "sk-hand-edited-777", "sk-role-888", "tok-999"):
                assert leak not in blob, leak
            assert "MY_KEY_VAR" in seen[1] and "********" in seen[1] and json.loads(json.loads(seen[2])["files"][0]["text"])["max_steps"] == 9
            async with s.get(base + "/api/settings/raw?scope=elsewhere") as r:
                assert r.status == 400
            async with s.get(base + "/api/settings") as r:
                body = await r.json()
            assert body["security"]["bind"].startswith("127.0.0.1") and ".agent" in body["security"]["protected_dirs"]
            assert body["key_set"] is True
    run(go())
def test_static_pages_reference_existing_icons_and_files():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "agent" / "ide" / "static"
    assert (root / "css" / "settings.css").exists() and "settings.css" in (root / "index.html").read_text()
