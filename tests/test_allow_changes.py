"""Each person switches changes on for their own controller; until then the server only reads."""

from __future__ import annotations

import asyncio
import json
import logging

import httpx2 as httpx
import pytest
from fastmcp import Client
from starlette.testclient import TestClient

from hydros_mcp.server import create_server

from test_admin import admin_sign_in
from test_multiuser import BASE, FRIEND, OWNER, as_user, csrf_of, net, settings, sign_in  # noqa: F401
from test_server import AWC_KEY, DEVICE, OVERRIDES, reset_fake, writes


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


def tool(mcp, name: str, args: dict | None = None) -> dict:
    async def go():
        async with Client(mcp) as c:
            res = await c.call_tool(name, args or {})
        return json.loads(res.content[0].text)
    return asyncio.run(go())


def build(**over):
    mcp = create_server(settings(**over), transport=httpx.MockTransport(net))
    return mcp, mcp.http_app(path="/mcp", stateless_http=True)


def save_key(tc: TestClient, email: str, key: str = DEVICE, **extra: str) -> None:
    sign_in(tc, email)
    saved = tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": key, **extra},
                    follow_redirects=False)
    assert saved.status_code == 303


SET = ("hydros_set_override", {"output": "AWC", "value": True})


def test_a_saved_write_key_still_only_reads_until_changes_are_switched_on(as_user, caplog):  # noqa: F811
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)  # DEVICE is a write key; the box was left unticked
        page = tc.get("/setup").text
        assert "Changes are off" in page and "Allow changes" in page
    as_user["email"] = OWNER

    # Reading works as before.
    assert "error" not in tool(mcp, "hydros_controls")
    writes.clear()
    for name, args in (SET, ("hydros_clear_override", {"output": "AWC"}),
                       ("hydros_send_command", {"output": "Alk Tester", "command": "abort"}),
                       ("hydros_set_mode", {"mode": "Feeding"})):
        out = tool(mcp, name, args)
        assert "Changes are switched off" in out["error"] and f"{BASE}/setup" in out["error"], name
        assert out["status"] is None
    assert writes == []  # nothing reached HYDROS
    outcomes = [r.fields["outcome"] for r in caplog.records if r.msg == "write"]
    assert outcomes == ["not_allowed"] * 4


def test_ticking_the_box_when_saving_switches_changes_on(as_user):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER, allow_changes="on")
        assert "Changes are on" in tc.get("/setup").text
    as_user["email"] = OWNER
    assert tool(mcp, *SET)["confirmedByController"] is True
    assert OVERRIDES[AWC_KEY]["desired"] is True


def test_the_switch_on_the_setup_page_works_both_ways_and_needs_the_form_token(as_user):  # noqa: F811
    mcp, app = build()
    as_user["email"] = OWNER
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)
        token = csrf_of(tc.get("/setup").text)
        # No token, a wrong token or another site's form: nothing changes.
        assert tc.post("/setup/changes", data={"allow": "on"}).status_code == 403
        assert tc.post("/setup/changes", data={"csrf": "x", "allow": "on"}).status_code == 403
        assert tc.post("/setup/changes", data={"csrf": token, "allow": "on"},
                       headers={"Origin": "https://evil.example.com"}).status_code == 403
        assert "Changes are switched off" in tool(mcp, *SET)["error"]

        on = tc.post("/setup/changes", data={"csrf": token, "allow": "on"}, follow_redirects=False)
        assert on.status_code == 303 and on.headers["location"] == "/setup?msg=changeson"
        assert "Changes are on" in tc.get("/setup").text
        assert tool(mcp, *SET)["confirmedByController"] is True

        off = tc.post("/setup/changes", data={"csrf": token, "allow": "off"}, follow_redirects=False)
        assert off.headers["location"] == "/setup?msg=changesoff"
        assert "Changes are off" in tc.get("/setup").text
        assert "Changes are switched off" in tool(mcp, "hydros_clear_override", {"output": "AWC"})["error"]

        # Anything but on or off is ignored.
        tc.post("/setup/changes", data={"csrf": token, "allow": "yes please"})
        assert "Changes are off" in tc.get("/setup").text


def test_replacing_the_key_switches_changes_off_again_unless_ticked(as_user):  # noqa: F811
    mcp, app = build()
    as_user["email"] = OWNER
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER, allow_changes="on")
        assert "error" not in tool(mcp, *SET)
        save_key(tc, OWNER)
        assert "Changes are off" in tc.get("/setup").text
    assert "Changes are switched off" in tool(mcp, *SET)["error"]


def test_one_persons_switch_does_not_open_anyone_elses_controller(as_user):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER, allow_changes="on")
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, FRIEND)
    as_user["email"] = FRIEND
    assert "Changes are switched off" in tool(mcp, *SET)["error"]
    as_user["email"] = OWNER
    assert "error" not in tool(mcp, *SET)


def test_a_key_saved_before_the_switch_existed_counts_as_off(as_user):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER, allow_changes="on")

    # Put the record back the way older versions wrote it: no answer at all.
    from hydros_mcp import tenants as tenants_mod
    original = tenants_mod.DeviceKeyStore.get

    async def old_style(self, email):
        saved = await original(self, email)
        return {k: v for k, v in saved.items() if k != "allowChanges"} if saved else saved

    tenants_mod.DeviceKeyStore.get = old_style
    try:
        as_user["email"] = OWNER
        assert "Changes are switched off" in tool(mcp, *SET)["error"]
        assert "error" not in tool(mcp, "hydros_device_info")
    finally:
        tenants_mod.DeviceKeyStore.get = original


def test_no_key_yet_gets_the_usual_pointer_to_the_setup_page(as_user):  # noqa: F811
    mcp, _ = build()
    as_user["email"] = OWNER
    out = tool(mcp, *SET)
    assert "No HYDROS device key is saved" in out["error"] and "switched off" not in out["error"]


def test_a_read_only_server_offers_no_switch(as_user):  # noqa: F811
    mcp, app = build(write_tools=False)
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER, allow_changes="on")
        page = tc.get("/setup").text
        assert "allow_changes" not in page and "Changes are" not in page
        token = csrf_of(page)
        r = tc.post("/setup/changes", data={"csrf": token, "allow": "on"}, follow_redirects=False)
        assert r.headers["location"] == "/setup"
        assert "Changes are" not in tc.get("/setup").text


def test_the_admin_page_shows_who_has_changes_on():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER, allow_changes="on")
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, FRIEND)
        assert admin_sign_in(tc, OWNER).status_code == 303
        page = tc.get("/admin").text
    assert page.count(", changes on") == 1 and page.count(", read only") == 1
