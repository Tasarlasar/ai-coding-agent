from tests.ide_helpers import connect, is_event, run, running, send, until

ROLE_LINE = "2026-12-01T10:00:0{n} | write | {path} | {reason} | role={role} | task={task}\n"


def test_activity_filters_by_role_and_run(tmp_path):
    ws = tmp_path / "ws"
    rid = "20261201-101500-ab12"
    changes = ws / ".factory" / "runs" / rid / "changes"
    changes.mkdir(parents=True)
    (changes / "TASK-1.log").write_text(ROLE_LINE.format(n=1, path="a.py", reason="impl", role="Developer", task="TASK-1"))
    (changes / "testing_author.log").write_text(ROLE_LINE.format(n=2, path="tests/t.py", reason="tests", role="Tester", task="testing:author"))
    (ws / ".agent").mkdir()
    (ws / ".agent" / "changelog.log").write_text(
        "# task 1 | fix\n2026-12-01T09:00:00 | edit | b.py | manual | \n#> Task done\n# end 1 done | 1 changes\n")

    async def go():
        async with running(tmp_path) as (_server, s, base):
            async with s.get(base + "/api/activity") as r:
                body = await r.json()
            paths = [e["path"] for e in body["entries"]]
            assert paths == ["tests/t.py", "a.py", "b.py"]  # newest first
            assert body["runs"][0]["run_id"] == rid
            async with s.get(base + "/api/activity", params={"role": "Developer"}) as r:
                assert [e["path"] for e in (await r.json())["entries"]] == ["a.py"]
            async with s.get(base + "/api/activity", params={"run": rid}) as r:
                assert len((await r.json())["entries"]) == 2
            for params in ({"run": "../../x"}, {"role": "Hacker"}, {"limit": "0"}, {"limit": "501"}, {"limit": "x"}):
                async with s.get(base + "/api/activity", params=params) as r:
                    assert r.status == 400, params
    run(go())


def test_activity_after_stub_factory_has_roles(tmp_path):
    async def go():
        async with running(tmp_path) as (server, s, base):
            ws = await connect(s, base)
            server.services.session_allow.add("write")
            await send(ws, "factory.start", {"idea": "demo"})
            await until(ws, is_event("factory_idle"))
            async with s.get(base + "/api/activity") as r:
                entries = (await r.json())["entries"]
            roles = {e["role"] for e in entries}
            assert {"primary", "coder"} <= roles
            async with s.get(base + "/api/activity", params={"role": "coder"}) as r:
                assert {e["role"] for e in (await r.json())["entries"]} == {"coder"}
    run(go())
