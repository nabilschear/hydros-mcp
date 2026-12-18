"""Device keys that go unused are switched off: a warning email five days
before, a link that keeps the key on only for the person who signs in, and
the key's use still counted for its quarter after it is gone."""

from __future__ import annotations

import json
import time

import httpx2 as httpx
import pytest
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient
from test_key_use import Clock, at
from test_multiuser import BASE, FRIEND, OWNER, csrf_of, net, settings, sign_in
from test_server import FRIEND_DEVICE

from hydros_mcp.access import UsageLog
from hydros_mcp.config import Settings
from hydros_mcp.idle_keys import DAY, IdleKeys, day_text
from hydros_mcp.mailer import Mailer, key_off_mail, key_warning_mail
from hydros_mcp.server import create_server
from hydros_mcp.tenants import DeviceKeyStore, Tenants

OTHER_DEVICE = "device_OTHER_TESTONLY"


class FakeMail:
    on = True

    def __init__(self, result: str = "sent") -> None:
        self.sent: list[tuple] = []
        self.result = result

    async def key_warning(self, to: str, off_day: str, days: int) -> str:
        self.sent.append(("warning", to, off_day, days))
        return self.result

    async def key_off(self, to: str, days: int) -> str:
        self.sent.append(("off", to, days))
        return self.result


class People:
    def __init__(self, *emails: str) -> None:
        self.emails = list(emails)

    async def everyone(self) -> list[str]:
        return list(self.emails)


def parts(clock: Clock, mail=None, days: int = 30):
    keys = DeviceKeyStore(MemoryStore(), "s" * 48)
    usage = UsageLog(MemoryStore(), keys.user_id, clock=clock)
    idle = IdleKeys(keys, usage, People(FRIEND), mail, days, clock=clock)
    return keys, usage, idle


async def save(keys: DeviceKeyStore, usage: UsageLog, email: str, key: str, when: float) -> None:
    await keys._store.put(key=keys.user_id(email), collection="hydros_device_keys",
                          value={"deviceKey": key, "deviceName": "Tank", "savedAt": int(when)})
    await usage.checked(email, key)


async def test_an_unused_key_is_warned_once_then_switched_off():
    clock = Clock(at(2027, 1, 1))
    mail = FakeMail()
    keys, usage, idle = parts(clock, mail)
    await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)

    clock.now = at(2027, 1, 24)
    assert await idle.check(FRIEND) == "ok" and mail.sent == []
    clock.now = at(2027, 1, 27)  # inside the last five days
    assert await idle.check(FRIEND) == "warned"
    assert mail.sent == [("warning", FRIEND, "Jan 31", 30)]
    assert await idle.check(FRIEND) == "ok" and len(mail.sent) == 1  # once only
    found = await idle.status(FRIEND, await keys.get(FRIEND))
    assert found["warned_at"] == int(at(2027, 1, 27))

    clock.now = at(2027, 1, 31) + 1
    assert await idle.check(FRIEND) == "off"
    assert await keys.get(FRIEND) is None
    assert mail.sent[-1] == ("off", FRIEND, 30)
    assert await usage.switched_off_at(FRIEND) == int(clock.now)
    # Gone from the server, still counted for its quarter, as CoralVue counts it.
    assert await usage.keys_used([(FRIEND, None)], "2027Q1") == 1
    assert await idle.check(FRIEND) == "none"


async def test_using_the_key_starts_the_count_again():
    clock = Clock(at(2027, 1, 1))
    mail = FakeMail()
    keys, usage, idle = parts(clock, mail)
    await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
    clock.now = at(2027, 1, 20)
    await usage.touch(FRIEND, FRIEND_DEVICE)
    clock.now = at(2027, 2, 5)
    assert await idle.check(FRIEND) == "ok" and mail.sent == []
    assert (await idle.status(FRIEND, await keys.get(FRIEND)))["off_at"] == int(at(2027, 1, 20)) + 30 * DAY
    # A warning sent before a use doesn't count for the next stretch.
    clock.now = at(2027, 2, 15)
    assert await idle.check(FRIEND) == "warned"
    clock.now = at(2027, 2, 16)
    await usage.touch(FRIEND, FRIEND_DEVICE)
    clock.now = at(2027, 3, 14)
    assert await idle.check(FRIEND) == "warned" and len(mail.sent) == 2


async def test_signing_in_to_the_setup_page_keeps_it_on_until_its_date():
    clock = Clock(at(2027, 1, 1))
    keys, usage, idle = parts(clock, FakeMail())
    await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
    clock.now = at(2027, 1, 28)
    assert await idle.keep_on(FRIEND) == "ok"
    assert (await keys.get(FRIEND))["keptAt"] == int(clock.now)
    clock.now = at(2027, 2, 20)
    assert await idle.check(FRIEND) == "ok"
    # Past the date it can't be kept on: it is switched off instead.
    clock.now = at(2027, 3, 30)
    assert await idle.keep_on(FRIEND) == "off" and await keys.get(FRIEND) is None


async def test_with_mail_off_keys_are_still_switched_off():
    clock = Clock(at(2027, 1, 1))
    keys, usage, idle = parts(clock, None)
    await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
    clock.now = at(2027, 1, 28)
    assert await idle.check(FRIEND) == "ok"
    clock.now = at(2027, 2, 1)
    assert await idle.check(FRIEND) == "off"


async def test_a_failed_warning_is_tried_again():
    clock = Clock(at(2027, 1, 1))
    mail = FakeMail("failed")
    keys, usage, idle = parts(clock, mail)
    await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
    clock.now = at(2027, 1, 27)
    assert await idle.check(FRIEND) == "ok"
    mail.result = "sent"
    assert await idle.check(FRIEND) == "warned" and len(mail.sent) == 2


async def test_a_new_key_starts_fresh_and_zero_days_means_never():
    clock = Clock(at(2027, 1, 1))
    keys, usage, idle = parts(clock, FakeMail())
    await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
    clock.now = at(2027, 1, 29)
    await save(keys, usage, FRIEND, OTHER_DEVICE, clock.now)
    clock.now = at(2027, 2, 10)
    assert await idle.check(FRIEND) == "ok"

    keys, usage, never = parts(clock, FakeMail(), days=0)
    await save(keys, usage, FRIEND, FRIEND_DEVICE, at(2026, 1, 1))
    assert not never.on and await never.check(FRIEND) == "ok"
    assert await keys.get(FRIEND) is not None


async def test_a_sweep_checks_everyone_at_most_every_few_hours():
    clock = Clock(at(2027, 1, 1))
    mail = FakeMail()
    keys, usage, idle = parts(clock, mail)
    await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
    clock.now = at(2027, 1, 27)
    await idle.sweep()
    assert len(mail.sent) == 1
    clock.now = at(2027, 2, 1)
    await idle.sweep()
    clock.now += 3600  # an hour later: not due yet
    await idle.sweep()
    assert [m[0] for m in mail.sent] == ["warning", "off"]
    assert await keys.get(FRIEND) is None


async def test_a_tool_call_with_a_key_past_its_date_is_refused():
    clock = Clock(at(2027, 1, 1))
    mail = FakeMail()
    keys, usage, idle = parts(clock, mail)
    tenants = Tenants(settings(), keys, None, usage=usage, idle=idle)
    await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
    clock.now = at(2027, 1, 15)
    assert await tenants.device_key_for(FRIEND) == (FRIEND_DEVICE, "saved")
    clock.now = at(2027, 3, 1)
    assert await tenants.device_key_for(FRIEND) == (None, "none")
    assert await keys.get(FRIEND) is None
    with pytest.raises(Exception) as err:
        await tenants.client_for(FRIEND)
    assert "30 days without use" in str(err.value)


def test_the_mails_name_the_date_and_the_setup_link_and_never_a_key():
    mail = key_warning_mail(BASE, FRIEND, "Jan 31", 30)
    assert "Jan 31" in mail.subject and f"Keep my key on: {BASE}/" in mail.text
    assert FRIEND in mail.text and "30 days" in mail.text
    assert f"{BASE}/setup" not in mail.text  # the app page is at the root now
    assert f"href='{BASE}/'" in mail.html and "Keep my key on" in mail.html
    mail = key_off_mail(BASE, FRIEND, 30)
    assert "switched off" in mail.subject and f"Add a key again: {BASE}/" in mail.text
    assert "still have access" in mail.text and "still have access" in mail.html
    assert day_text(at(2027, 1, 31), "America/Los_Angeles") == "Jan 31"


def test_app_page_keeps_the_key_on_and_says_until_when(monkeypatch):
    sent: list = []
    monkeypatch.setattr(Mailer, "_send_now", lambda self, msg: sent.append(msg))
    mcp = create_server(settings(key_idle_days=30), transport=httpx.MockTransport(net))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        token = csrf_of(tc.get("/").text)
        tc.post("/setup/key", data={"csrf": token, "device_key": FRIEND_DEVICE}, follow_redirects=False)
        page = tc.get("/?step=key").text
        assert "unused for 30 days switch off" in page and "Stays on until" in page
        # The same note sits beside the saved key on the connect step.
        assert "Stays on until" in tc.get("/").text
        off = day_text(time.time() + 30 * DAY)
        assert off in page
        assert FRIEND_DEVICE not in page and sent == []


def test_the_log_lines_hold_no_address_or_key(caplog):
    import asyncio
    import logging

    caplog.set_level(logging.INFO)

    async def run():
        clock = Clock(at(2027, 1, 1))
        keys, usage, idle = parts(clock, FakeMail())
        await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
        clock.now = at(2027, 1, 27)
        await idle.check(FRIEND)
        clock.now = at(2027, 2, 2)
        await idle.check(FRIEND)

    asyncio.run(run())
    text = json.dumps([r.getMessage() for r in caplog.records]) + repr([r.__dict__ for r in caplog.records])
    assert "key_warned" in text and "key_switched_off" in text
    assert FRIEND not in text and FRIEND_DEVICE not in text and OWNER not in text


def test_admin_people_table_shows_the_switch_off_date():
    from test_admin import admin_sign_in

    mcp = create_server(settings(key_idle_days=30), transport=httpx.MockTransport(net))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": FRIEND_DEVICE})
        admin_sign_in(tc, OWNER)
        page = tc.get("/admin").text
        assert "<th>Switches off</th>" in page
        friend_row = page.split(FRIEND)[1].split("</tr>")[0]
        assert day_text(time.time() + 30 * DAY) in friend_row and "Kept on" in friend_row
        assert FRIEND_DEVICE not in page
    off = create_server(settings(key_idle_days=0), transport=httpx.MockTransport(net))
    with TestClient(off.http_app(path="/mcp", stateless_http=True), base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        assert "Switches off" not in tc.get("/admin").text


def test_keys_are_kept_unless_the_owner_sets_the_days(monkeypatch):
    # Off by default: CoralVue counts only keys that make a request, so an unused saved key costs nothing.
    assert settings().key_idle_days == 0
    monkeypatch.delenv("KEY_IDLE_DAYS", raising=False)
    assert Settings.from_env().key_idle_days == 0
    monkeypatch.setenv("KEY_IDLE_DAYS", "30")
    assert Settings.from_env().key_idle_days == 30
    mcp = create_server(settings(), transport=httpx.MockTransport(net))
    with TestClient(mcp.http_app(path="/mcp", stateless_http=True), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/").text), "device_key": FRIEND_DEVICE},
                follow_redirects=False)
        for path in ("/", "/?step=key", "/privacy", "/security"):
            page = tc.get(path).text
            assert "Stays on until" not in page and "switch off" not in page and "switched off" not in page, path
            assert "without use" not in page, path
