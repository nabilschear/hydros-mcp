"""The limit on how many changes one person can send, and the record of each change."""

from __future__ import annotations

import asyncio
import json
import logging

import httpx2 as httpx
import pytest
from fastmcp import Client
from starlette.testclient import TestClient

from hydros_mcp import logs
from hydros_mcp.config import Settings
from hydros_mcp.hydros import HydrosClient
from hydros_mcp.server import create_server
from hydros_mcp.write_guard import WriteLimiter, wait_words

from test_admin import admin_sign_in
from test_multiuser import BASE, FRIEND, OWNER, as_user, csrf_of, net, settings, sign_in  # noqa: F401
from test_server import (
    AWC_KEY, DEVICE, FAKE, FRIEND_DEVICE, PROVIDER, RETURN_KEY, TESTER_KEY, handler, make_server, reset_fake, writes,
)


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


async def call(server, name: str, args: dict | None = None) -> dict:
    async with Client(server) as c:
        res = await c.call_tool(name, args or {})
    return json.loads(res.content[0].text)


def records(caplog) -> list[dict]:
    return [r.fields for r in caplog.records if r.name == "hydros_mcp" and r.msg == "write"]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# ------------------------------------------------------------------ limiter

def test_limit_per_minute_then_room_again():
    clock = Clock()
    limiter = WriteLimiter(2, 0, clock)
    assert limiter.take("a") is None
    clock.now += 10
    assert limiter.take("a") is None
    clock.now += 10
    wait = limiter.take("a")
    assert wait == pytest.approx(40)  # the first one leaves the last minute in 40 s
    assert limiter.take("b") is None  # someone else has their own count
    clock.now += 41
    assert limiter.take("a") is None


def test_limit_per_hour_outlasts_the_minute():
    clock = Clock()
    limiter = WriteLimiter(0, 3, clock)
    for _ in range(3):
        assert limiter.take("a") is None
        clock.now += 120
    assert limiter.take("a") == pytest.approx(3600 - 360)
    clock.now += 3600 - 360 + 1
    assert limiter.take("a") is None


def test_a_refused_take_is_not_counted_and_a_take_can_be_given_back():
    clock = Clock()
    limiter = WriteLimiter(1, 0, clock)
    assert limiter.take("a") is None
    assert limiter.take("a") is not None and limiter.take("a") is not None
    limiter.give_back("a")
    assert limiter.take("a") is None
    limiter.give_back("nobody")  # nothing to give back: no error


def test_zero_means_no_limit():
    limiter = WriteLimiter(0, 0, Clock())
    assert all(limiter.take("a") is None for _ in range(500))


def test_wait_is_said_in_plain_words():
    assert wait_words(0.2) == "about 1 seconds"
    assert wait_words(40) == "about 40 seconds"
    assert wait_words(700) == "about 12 minutes"


def test_limits_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("HYDROS_PROVIDER_KEY", PROVIDER)
    monkeypatch.delenv("WRITE_LIMIT_PER_MINUTE", raising=False)
    monkeypatch.delenv("WRITE_LIMIT_PER_HOUR", raising=False)
    st = Settings.from_env()
    assert (st.write_limit_per_minute, st.write_limit_per_hour) == (6, 30)
    monkeypatch.setenv("WRITE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("WRITE_LIMIT_PER_HOUR", "0")
    st = Settings.from_env()
    assert (st.write_limit_per_minute, st.write_limit_per_hour) == (2, 0)
    monkeypatch.setenv("WRITE_LIMIT_PER_MINUTE", "lots")
    with pytest.raises(SystemExit):
        Settings.from_env()


# -------------------------------------------------------- limit on the tools

async def test_changes_past_the_limit_are_refused_without_calling_hydros():
    server = make_server(write_limit_per_minute=2)
    assert (await call(server, "hydros_set_override", {"output": "AWC", "value": True}))["confirmedByController"]
    assert (await call(server, "hydros_set_override", {"output": "Return", "value": 5000}))["confirmedByController"]
    sent = len(writes)
    out = await call(server, "hydros_set_override", {"output": "AWC", "value": False})
    assert "Too many changes" in out["error"] and "2 a minute" in out["error"] and "30 an hour" in out["error"]
    assert "hydros_clear_override" in out["error"]
    assert len(writes) == sent  # nothing reached HYDROS
    # Commands and mode switches share the same count.
    assert "Too many changes" in (await call(server, "hydros_set_mode", {"mode": "Feeding"}))["error"]
    assert "Too many changes" in (await call(server, "hydros_send_command",
                                             {"output": "Alk Tester", "command": "start"}))["error"]
    assert len(writes) == sent


async def test_clearing_an_override_is_never_limited():
    server = make_server(write_limit_per_minute=1)
    await call(server, "hydros_set_override", {"output": "AWC", "value": True})
    assert "Too many changes" in (await call(server, "hydros_set_override", {"output": "Return", "value": 1}))["error"]
    for _ in range(5):
        out = await call(server, "hydros_clear_override", {"output": "AWC"})
        assert "error" not in out
    # ...and clearing does not use up the count either.
    fresh_server = make_server(write_limit_per_minute=1)
    for _ in range(3):
        await call(fresh_server, "hydros_clear_override", {"output": "AWC"})
    assert (await call(fresh_server, "hydros_set_override", {"output": "AWC", "value": True}))["confirmedByController"]


async def test_a_request_that_was_never_sent_does_not_use_up_the_limit():
    server = make_server(write_limit_per_minute=1)
    for _ in range(4):
        out = await call(server, "hydros_set_override", {"output": "No Such Pump", "value": True})
        assert "no controllable output" in out["error"]
        out = await call(server, "hydros_set_override", {"output": "Return", "value": 999999})
        assert "error" in out and "Too many" not in out["error"]
    assert writes == []
    assert (await call(server, "hydros_set_override", {"output": "AWC", "value": True}))["confirmedByController"]


async def test_a_change_hydros_refused_still_counts():
    FAKE["write_error"] = 503
    server = make_server(write_limit_per_minute=1)
    assert (await call(server, "hydros_set_override", {"output": "AWC", "value": True}))["status"] == 503
    FAKE["write_error"] = None
    assert "Too many changes" in (await call(server, "hydros_set_override", {"output": "AWC", "value": True}))["error"]


async def test_with_the_limits_off_nothing_is_refused():
    server = make_server(write_limit_per_minute=0, write_limit_per_hour=0)
    for _ in range(40):
        assert "error" not in await call(server, "hydros_set_override", {"output": "AWC", "value": True})


# ------------------------------------------------------- record of changes

async def test_every_change_is_recorded_with_what_was_asked_and_how_it_ended(caplog):
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    server = make_server()
    await call(server, "hydros_set_override", {"output": "Return", "value": 5000})
    await call(server, "hydros_clear_override", {"output": "Return"})
    await call(server, "hydros_send_command", {"output": "Alk Tester", "command": "START_KH"})
    await call(server, "hydros_set_mode", {"mode": "feeding"})
    a, b, c, d = records(caplog)
    assert (a["tool"], a["user"], a["key"], a["value"], a["outcome"]) == (
        "hydros_set_override", "local", RETURN_KEY, 5000, "confirmed")
    assert (b["tool"], b["key"], b["outcome"]) == ("hydros_clear_override", RETURN_KEY, "confirmed")
    assert "value" not in b or b["value"] is None
    # The command and the mode are recorded as the controller spells them.
    assert (c["tool"], c["key"], c["outcome"]) == ("hydros_send_command", TESTER_KEY, "confirmed")
    assert c["command"] == "start_kh"
    assert (d["tool"], d["key"], d["command"], d["outcome"]) == ("hydros_set_mode", "mode", "Feeding", "confirmed")
    for record in caplog.records:
        if record.msg == "write":
            assert record.levelno == logs.NOTICE and record.levelname == "NOTICE"
            line = json.loads(logs.JsonFormatter().format(record))
            assert line["severity"] == "NOTICE" and line["message"] == "write"
    # The output's name is not in the record, only its ID on the controller.
    assert "Return" not in json.dumps(records(caplog)) and "Alk Tester" not in json.dumps(records(caplog))


async def test_the_record_tells_confirmed_from_not_confirmed_refused_and_unknown(caplog):
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    FAKE["offline"] = True
    await call(make_server(), "hydros_set_override", {"output": "AWC", "value": True})
    FAKE["offline"] = False
    await call(make_server(FRIEND_DEVICE), "hydros_set_override", {"output": "AWC", "value": True})  # read-only key
    FAKE["write_error"] = 429
    await call(make_server(), "hydros_set_override", {"output": "AWC", "value": True})
    FAKE["write_error"] = None

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            raise httpx.ReadTimeout("no answer", request=request)
        return handler(request)

    st = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                  host="127.0.0.1", storage="memory")
    lost = create_server(st, hydros=HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(flaky)))
    out = await call(lost, "hydros_set_override", {"output": "AWC", "value": True})
    assert "error" in out

    a, b, c, d = records(caplog)
    assert (a["outcome"], a["status"]) == ("not_confirmed", None)
    assert (b["outcome"], b["status"]) == ("refused", 403)
    assert (c["outcome"], c["status"]) == ("refused", 429)
    # Sent, no answer: nobody knows whether it was applied, and the record says so.
    assert (d["outcome"], d["status"], d["key"], d["value"]) == ("unknown", None, AWC_KEY, True)


async def test_what_the_caller_typed_is_not_recorded_when_it_matched_nothing(caplog):
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    server = make_server(write_limit_per_minute=1)
    await call(server, "hydros_set_override", {"output": "My Secret Pump Name", "value": True})
    await call(server, "hydros_send_command", {"output": "Alk Tester", "command": "self destruct"})
    await call(server, "hydros_set_mode", {"mode": "Party"})
    await call(server, "hydros_set_override", {"output": "AWC", "value": True})
    await call(server, "hydros_set_override", {"output": "AWC", "value": False})
    a, b, c, d, e = records(caplog)
    assert [r["outcome"] for r in (a, b, c)] == ["not_sent"] * 3
    assert "key" not in a and "command" not in b and "command" not in c
    text = json.dumps(records(caplog))
    assert "Secret" not in text and "self destruct" not in text and "Party" not in text
    assert d["outcome"] == "confirmed"
    assert (e["outcome"], e["tool"]) == ("rate_limited", "hydros_set_override") and "key" not in e


async def test_a_bug_during_a_change_is_recorded_as_a_crash(caplog):
    caplog.set_level(logging.INFO, logger="hydros_mcp")

    def broken(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            raise LookupError("stands in for a bug")
        return handler(request)

    st = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                  host="127.0.0.1", storage="memory", write_limit_per_minute=1)
    server = create_server(st, hydros=HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(broken)))
    out = await call(server, "hydros_set_override", {"output": "AWC", "value": True})
    assert "unexpected problem" in out["error"]
    (record,) = records(caplog)
    assert (record["outcome"], record["key"]) == ("crash", AWC_KEY)
    # It may have been sent, so it counts against the limit.
    assert "Too many changes" in (await call(server, "hydros_set_override", {"output": "AWC", "value": True}))["error"]


# ------------------------------------------------------------ several people

def test_each_person_has_their_own_limit_and_their_own_log_id(as_user, caplog):  # noqa: F811
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    mcp = create_server(settings(write_limit_per_minute=1), transport=httpx.MockTransport(net))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        for email, key in ((OWNER, DEVICE), (FRIEND, FRIEND_DEVICE)):
            sign_in(tc, email)
            saved = tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": key,
                                                "allow_changes": "on"}, follow_redirects=False)
            assert saved.status_code == 303
        assert admin_sign_in(tc, OWNER).status_code == 303
        admin_page = tc.get("/admin").text

    def change(email: str) -> dict:
        as_user["email"] = email
        return asyncio.run(call(mcp, "hydros_set_override", {"output": "AWC", "value": True}))

    assert change(OWNER)["confirmedByController"] is True
    assert "Too many changes" in change(OWNER)["error"]
    # The friend's count is separate: their change is sent (and refused by
    # HYDROS, because the friend's key is read-only), not stopped by the limit.
    assert change(FRIEND)["status"] == 403

    first, second, third = records(caplog)
    assert [r["outcome"] for r in (first, second, third)] == ["confirmed", "rate_limited", "refused"]
    assert first["user"] == second["user"] != third["user"]
    # The record holds a short keyed hash, never the address, and the admin
    # page shows the operator whose hash is whose.
    assert len(first["user"]) == 12 and "@" not in json.dumps(records(caplog))
    assert "Log ID" in admin_page
    assert f"<code>{first['user']}</code>" in admin_page and f"<code>{third['user']}</code>" in admin_page
