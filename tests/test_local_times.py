"""Times on the pages follow the viewer's browser, and a person's time zone is
remembered so a mail to them gives dates in their own time. The server's own
zone (DISPLAY_TZ) is only the fallback."""

from __future__ import annotations

import asyncio
import re

import httpx2 as httpx
import pytest
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient
from test_admin import admin_sign_in
from test_idle_keys import FakeMail, parts, save
from test_key_use import Clock, at
from test_multiuser import BASE, FRIEND, OWNER, csrf_of, net, settings, sign_in
from test_requests import ask, google_says  # noqa: F401 - the fixture is used by name
from test_server import FRIEND_DEVICE, reset_fake

from hydros_mcp import setup_page
from hydros_mcp.access import UsageLog, clean_zone
from hydros_mcp.server import create_server
from hydros_mcp.setup_page import SCRIPT_TAG, ZONE_COOKIE, local_time
from hydros_mcp.tenants import DeviceKeyStore

STRANGER = "stranger@example.com"
MOMENT = at(2026, 12, 18) - 12 * 3600 + 40 * 60  # 00:40 UTC (at() is noon), still Dec 17 in California


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


@pytest.fixture
def usage_logs(monkeypatch):
    """Every UsageLog a server makes, so a test can read what was kept."""
    made: list[UsageLog] = []
    real = UsageLog.__init__

    def init(self, *args, **kwargs):
        real(self, *args, **kwargs)
        made.append(self)

    monkeypatch.setattr(UsageLog, "__init__", init)
    return made


def app_for(**over):
    mcp = create_server(settings(**over), transport=httpx.MockTransport(net))
    return mcp.http_app(path="/mcp", stateless_http=True)


def test_a_page_time_carries_the_moment_and_the_servers_wording():
    full = local_time(MOMENT, "America/Los_Angeles")
    assert full == "<time datetime='2026-12-18T00:40:00Z' data-local=full>Dec 17, 2026 4:40 PM</time>"
    assert local_time(MOMENT, "America/Los_Angeles", "day") == (
        "<time datetime='2026-12-18T00:40:00Z' data-local=day>Dec 17</time>")
    assert ">Dec 17, 2026<" in local_time(MOMENT, "America/Los_Angeles", "dayyear")
    # Words of its own stay; only the hover title is a time.
    ago = local_time(MOMENT, "America/Los_Angeles", tip=True, text="3 hours ago")
    assert "data-local" not in ago and ">3 hours ago<" in ago and "title='Dec 17, 2026 4:40 PM'" in ago
    # No time is "never", and a zone the server doesn't know still gives a page.
    assert local_time(None) == local_time(0) == "never"
    assert "Dec 18, 2026 12:40 AM" in local_time(MOMENT, "Not/AZone")


def test_the_script_rewrites_times_and_notes_the_zone_without_sending_anything():
    js = setup_page.COPY_SCRIPT
    assert "time[datetime]" in js and "toLocaleDateString" in js and "data-local" in js
    assert f"document.cookie='{ZONE_COOKIE}='" in js and "samesite=lax;secure" in js
    for words in ("fetch(", "XMLHttpRequest", "sendBeacon", "http", "eval(", "innerHTML", "localStorage"):
        assert words not in js, words


def test_both_pages_mark_their_times_for_the_browser_and_carry_the_one_script():
    with TestClient(app_for(display_tz="America/Los_Angeles", key_idle_days=30), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/").text), "device_key": FRIEND_DEVICE},
                follow_redirects=False)
        mine = tc.get("/?step=key").text
        assert re.search(r"Saved <time datetime='[0-9T:-]+Z' data-local=dayyear>[A-Z][a-z]{2} \d+, \d{4}</time>", mine)
        assert re.search(r"Stays on until <time datetime='[0-9T:-]+Z' data-local=day>", mine)
        assert mine.count("<script") == 1 and SCRIPT_TAG in mine
        admin_sign_in(tc, OWNER)
        admin = tc.get("/admin").text
        row = admin.split(FRIEND)[1].split("</tr>")[0]
        assert re.search(r"<time datetime='[0-9T:-]+Z' data-local=full>[A-Z][a-z]{2} \d+, \d{4} \d+:\d\d [AP]M</time>", row)
        assert re.search(r"<time datetime='[0-9T:-]+Z' data-local=day title='[^']+ [AP]M'>", row)
        assert admin.count("<script") == 1 and SCRIPT_TAG in admin
        assert not re.search(r"javascript:|\son[a-z]+=", admin)
    # Signed out, no page carries the script, so nobody gets the cookie before signing in.
    with TestClient(app_for(), base_url=BASE) as tc:
        for path in ("/", "/admin", "/privacy", "/security", "/terms"):
            got = tc.get(path)
            assert "<script" not in got.text and "set-cookie" not in got.headers, path


def test_zone_names_are_checked_before_anything_uses_them():
    assert clean_zone("America/Los_Angeles") == "America/Los_Angeles"
    assert clean_zone(" Asia/Kolkata ") == "Asia/Kolkata"
    assert clean_zone("America/Argentina/Buenos_Aires") and clean_zone("Etc/GMT+8")
    for bad in (None, "", "Nope/Zone", "../../etc/passwd", "/etc/passwd", "America", "x" * 70,
                "America/Los_Angeles\r\nX: y", "<b>", "America/Los Angeles"):
        assert clean_zone(bad) is None, bad


def test_a_signed_in_visit_saves_the_browsers_zone_for_people_on_the_list(usage_logs, google_says):  # noqa: F811
    with TestClient(app_for(), base_url=BASE) as tc:
        usage = usage_logs[-1]
        tc.cookies.set(ZONE_COOKIE, "America/New_York")
        tc.get("/")  # signed out: nothing is kept
        assert asyncio.run(usage.zone(FRIEND)) is None
        sign_in(tc, FRIEND)
        assert tc.get("/").status_code == 200
        assert asyncio.run(usage.zone(FRIEND)) == "America/New_York"
        # A new zone replaces it; a name that isn't a zone changes nothing.
        tc.cookies.set(ZONE_COOKIE, "Asia/Tokyo")
        tc.get("/?step=key")
        assert asyncio.run(usage.zone(FRIEND)) == "Asia/Tokyo"
        tc.cookies.set(ZONE_COOKIE, "Nope/Zone")
        tc.get("/")
        assert asyncio.run(usage.zone(FRIEND)) == "Asia/Tokyo"
        # The admin page keeps the admin's own.
        tc.cookies.set(ZONE_COOKIE, "America/Los_Angeles")
        admin_sign_in(tc, OWNER)
        tc.get("/admin")
        assert asyncio.run(usage.zone(OWNER)) == "America/Los_Angeles"
        assert asyncio.run(usage.zone(FRIEND)) == "Asia/Tokyo"
    # Someone who only asked for access isn't on the list, so nothing is kept for them.
    with TestClient(app_for(), base_url=BASE) as tc:
        usage = usage_logs[-1]
        tc.cookies.set(ZONE_COOKIE, "Europe/Paris")
        assert ask(tc, STRANGER) in ("sent", "waiting")
        tc.get("/")
        assert asyncio.run(usage.zone(STRANGER)) is None
        assert asyncio.run(usage.record(STRANGER)) == {}


def test_leaving_deletes_the_saved_zone(usage_logs):
    with TestClient(app_for(), base_url=BASE) as tc:
        usage = usage_logs[-1]
        tc.cookies.set(ZONE_COOKIE, "America/Chicago")
        sign_in(tc, FRIEND)
        token = csrf_of(tc.get("/").text)
        assert asyncio.run(usage.zone(FRIEND)) == "America/Chicago"
        left = tc.post("/setup/leave", data={"csrf": token}, follow_redirects=False)
        assert left.status_code == 303
        # Leaving signs the browser out, and that takes the zone cookie with it.
        assert any(c.startswith(f"{ZONE_COOKIE}=") and "Max-Age=0" in c
                   for c in left.headers.get_list("set-cookie"))
        assert asyncio.run(usage.record(FRIEND)) == {}


async def test_the_zone_is_written_once_and_kept_through_other_notes():
    writes: list[str] = []

    class Counting(MemoryStore):
        async def put(self, key, value, **kwargs):
            writes.append(key)
            return await super().put(key=key, value=value, **kwargs)

    keys = DeviceKeyStore(MemoryStore(), "s" * 48)
    usage = UsageLog(Counting(), keys.user_id)
    await usage.note_zone(FRIEND, "America/Denver")
    await usage.note_zone(FRIEND, "America/Denver")
    await usage.note_zone(FRIEND, None)
    await usage.note_zone(FRIEND, "Nope/Zone")
    assert len(writes) == 1
    await usage.checked(FRIEND, FRIEND_DEVICE)
    await usage.touch(FRIEND, FRIEND_DEVICE)
    await usage.note_switched_off(FRIEND)
    assert await usage.zone(FRIEND) == "America/Denver"
    # The record holds the zone's name and nothing else new; the address is nowhere in it.
    record = await usage.record(FRIEND)
    assert record["tz"] == "America/Denver" and FRIEND not in repr(record)
    await usage.forget(FRIEND)
    assert await usage.zone(FRIEND) is None


async def test_the_warning_mail_gives_the_date_in_the_persons_own_zone():
    # Saved at 04:00 UTC on Jan 1: the key switches off at 04:00 UTC on Jan 31,
    # which is still Jan 30 in California and already Jan 31 in Tokyo.
    start = at(2027, 1, 1) - 8 * 3600  # at() is noon UTC
    for zone, day in (("America/Los_Angeles", "Jan 30"), ("Asia/Tokyo", "Jan 31")):
        clock = Clock(start)
        mail = FakeMail()
        keys, usage, idle = parts(clock, mail)
        await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
        await usage.note_zone(FRIEND, zone)
        clock.now = at(2027, 1, 27)
        assert await idle.check(FRIEND) == "warned"
        assert mail.sent == [("warning", FRIEND, day, 30)]
    # With no zone saved, the server's zone (DISPLAY_TZ) is used.
    clock = Clock(start)
    mail = FakeMail()
    keys, usage, idle = parts(clock, mail)
    idle.tz = "America/Los_Angeles"
    await save(keys, usage, FRIEND, FRIEND_DEVICE, clock.now)
    clock.now = at(2027, 1, 27)
    assert await idle.check(FRIEND) == "warned"
    assert mail.sent == [("warning", FRIEND, "Jan 30", 30)]
