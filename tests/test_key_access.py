"""The device key decides read or write. The server has no switch of its own;
it only remembers what HYDROS showed a key to be, and never sends a change to
find out."""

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
from test_multiuser import BASE, FRIEND, FRIEND_DEVICE, OWNER, as_user, csrf_of, net, settings, sign_in  # noqa: F401
from test_server import AWC_KEY, DEVICE, OVERRIDES, reset_fake, writes


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


def tool(mcp, name: str, args: dict | None = None) -> dict:
    async def go():
        async with Client(mcp) as c:
            res = await c.call_tool(name, args or {}, raise_on_error=False)
        return json.loads(res.content[0].text)
    return asyncio.run(go())


def build(**over):
    mcp = create_server(settings(**over), transport=httpx.MockTransport(net))
    return mcp, mcp.http_app(path="/mcp", stateless_http=True)


def save_key(tc: TestClient, email: str, key: str = DEVICE) -> None:
    sign_in(tc, email)
    saved = tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": key},
                    follow_redirects=False)
    assert saved.status_code == 303


def setup_page(app, email: str) -> str:
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, email)
        return tc.get("/setup").text


SET = ("hydros_set_override", {"output": "AWC", "value": True})
UNKNOWN, WRITE, READ = "access set by the key", "can make changes", "<span class=pill>read only</span>"


def test_a_write_key_works_as_soon_as_it_is_saved_with_no_second_switch(as_user):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)  # DEVICE is a write key
        page = tc.get("/setup").text
    assert UNKNOWN in page and "Allow changes" not in page and "allow_changes" not in page
    as_user["email"] = OWNER
    assert tool(mcp, *SET)["confirmedByController"] is True
    assert OVERRIDES[AWC_KEY]["desired"] is True


def test_saving_and_reading_send_nothing_to_find_out_what_a_key_can_do(as_user):  # noqa: F811
    mcp, app = build()
    writes.clear()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)
        save_key(tc, FRIEND, FRIEND_DEVICE)
        assert admin_sign_in(tc, OWNER).status_code == 303
        tc.get("/admin")
    for email in (OWNER, FRIEND):
        as_user["email"] = email
        assert "error" not in tool(mcp, "hydros_controls")
        assert "error" not in tool(mcp, "hydros_overrides")
        assert UNKNOWN in setup_page(app, email)
    assert writes == []  # no change, not even an empty one, was sent


def test_an_accepted_change_shows_the_key_as_a_write_key(as_user):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)
    as_user["email"] = OWNER
    assert "error" not in tool(mcp, *SET)
    page = setup_page(app, OWNER)
    assert WRITE in page and UNKNOWN not in page and READ not in page


def test_a_read_only_key_is_learned_from_the_first_refusal_and_not_asked_again(as_user, caplog):  # noqa: F811
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, FRIEND, FRIEND_DEVICE)  # a Read only key
    as_user["email"] = FRIEND
    writes.clear()

    first = tool(mcp, *SET)
    assert "read-only" in first["error"] and first["status"] == 403
    assert len(writes) == 1  # HYDROS was asked once, and said no
    assert READ in setup_page(app, FRIEND)

    # From now on the server answers by itself: nothing more reaches HYDROS.
    for name, args in (SET, ("hydros_clear_override", {"output": "AWC"}),
                       ("hydros_send_command", {"output": "Alk Tester", "command": "abort"}),
                       ("hydros_set_mode", {"mode": "Feeding"})):
        out = tool(mcp, name, args)
        assert "read-only" in out["error"] and "write access" in out["error"], name
        assert out["status"] is None
    assert len(writes) == 1
    outcomes = [r.fields["outcome"] for r in caplog.records if r.msg == "write"]
    assert outcomes == ["refused"] + ["read_only_key"] * 4
    # Reading is untouched.
    assert "error" not in tool(mcp, "hydros_controls")


def test_a_refusal_for_another_reason_teaches_nothing(as_user):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)
    as_user["email"] = OWNER
    # Fails the server's own check, so it is never sent.
    assert "error" in tool(mcp, "hydros_set_override", {"output": "No such output", "value": True})
    assert UNKNOWN in setup_page(app, OWNER)


def test_saving_a_replacement_key_forgets_what_was_learned(as_user):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER, FRIEND_DEVICE)  # first a Read only key
    as_user["email"] = OWNER
    assert "read-only" in tool(mcp, *SET)["error"]
    assert READ in setup_page(app, OWNER)

    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER, DEVICE)  # replaced by a write key
        assert UNKNOWN in tc.get("/setup").text
    assert tool(mcp, *SET)["confirmedByController"] is True
    assert WRITE in setup_page(app, OWNER)


def test_what_is_learned_about_one_key_says_nothing_about_another(as_user):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, FRIEND, FRIEND_DEVICE)
    as_user["email"] = FRIEND
    assert "read-only" in tool(mcp, *SET)["error"]
    as_user["email"] = OWNER
    assert UNKNOWN in setup_page(app, OWNER)
    assert "error" not in tool(mcp, *SET)


def test_a_key_swapped_while_a_change_was_in_flight_is_not_labelled():
    from hydros_mcp.tenants import DeviceKeyStore, known_access
    from key_value.aio.stores.memory import MemoryStore

    async def go():
        keys = DeviceKeyStore(MemoryStore(), "s" * 48)
        await keys.put(OWNER, "new-key-12345", "Tank")
        await keys.note_access(OWNER, "old-key-12345", "write")  # answer for the key that was replaced
        assert known_access(await keys.get(OWNER)) is None
        await keys.note_access(OWNER, "new-key-12345", "anything else")
        assert known_access(await keys.get(OWNER)) is None
        await keys.note_access(OWNER, "new-key-12345", "read")
        assert known_access(await keys.get(OWNER)) == "read"
    asyncio.run(go())


def test_a_record_from_the_old_switch_is_read_as_not_known(as_user):  # noqa: F811
    from hydros_mcp.tenants import known_access
    assert known_access({"deviceKey": "k", "allowChanges": False}) is None
    assert known_access({"deviceKey": "k", "allowChanges": True}) is None
    assert known_access(None) is None


def test_the_old_switch_address_is_gone(as_user):  # noqa: F811
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)
        token = csrf_of(tc.get("/setup").text)
        assert tc.post("/setup/changes", data={"csrf": token, "allow": "on"}).status_code in (404, 405)


def test_a_read_only_server_says_nothing_about_access(as_user):  # noqa: F811
    _, app = build(write_tools=False)
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)
        page = tc.get("/setup").text
    assert UNKNOWN not in page and WRITE not in page and READ not in page


def test_no_key_yet_gets_the_usual_pointer_to_the_setup_page(as_user):  # noqa: F811
    mcp, _ = build()
    as_user["email"] = OWNER
    out = tool(mcp, *SET)
    assert "No HYDROS device key is saved" in out["error"]


def test_the_admin_page_shows_which_kind_each_key_turned_out_to_be(as_user):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, OWNER)
    with TestClient(app, base_url=BASE) as tc:
        save_key(tc, FRIEND, FRIEND_DEVICE)
        assert admin_sign_in(tc, OWNER).status_code == 303
        assert ">can make changes<" not in tc.get("/admin").text and ">read only<" not in tc.get("/admin").text
    for email in (OWNER, FRIEND):
        as_user["email"] = email
        tool(mcp, *SET)
    with TestClient(app, base_url=BASE) as tc:
        assert admin_sign_in(tc, OWNER).status_code == 303
        page = tc.get("/admin").text
    assert page.count(">can make changes<") == 1 and page.count(">read only<") == 1
