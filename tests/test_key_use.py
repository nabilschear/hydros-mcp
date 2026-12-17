"""Which device keys were used, and when: what the admin page shows about each
key, and the count of keys used in a quarter, which is what CoralVue bills by.

A key is counted once it makes a request in a quarter, and it stays counted
for that quarter when it is replaced, deleted or removed with its owner. The
record holds a short fingerprint of a key, never the key."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx2 as httpx
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

from hydros_mcp.access import UsageLog, key_print, quarter_before, quarter_of, quarter_start
from hydros_mcp.server import create_server

from test_admin import admin_sign_in
from test_multiuser import (BASE, FRIEND, OWNER, as_user, csrf_of, device_name, net, settings,  # noqa: F401
                            sign_in)
from test_server import DEVICE, FRIEND_DEVICE

OTHER_DEVICE = "device_OTHER_TESTONLY"


def at(year: int, month: int, day: int) -> float:
    return datetime(year, month, day, 12, tzinfo=timezone.utc).timestamp()


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def log(clock: Clock, store: MemoryStore | None = None) -> UsageLog:
    return UsageLog(store or MemoryStore(), lambda e: f"id-{len(e)}", clock=clock)


def saved(key: str, when: float) -> dict:
    return {"deviceKey": key, "deviceName": "Tank", "savedAt": int(when)}


def test_quarters():
    assert quarter_of(at(2026, 12, 16)) == "2026Q4" and quarter_of(at(2027, 1, 1)) == "2027Q1"
    assert quarter_before("2027Q1") == "2026Q4" and quarter_before("2027Q3") == "2027Q2"
    assert quarter_start("2026Q4").strftime("%b %-d") == "Oct 1"


async def test_last_use_belongs_to_the_key_not_the_person():
    clock = Clock(at(2027, 1, 10))
    usage = log(clock)
    first = saved(DEVICE, clock.now)
    await usage.checked(FRIEND, DEVICE)
    # Saved and checked, but no tool has used it yet.
    assert await usage.key_last_used(FRIEND, first) is None
    clock.now = at(2027, 1, 11)
    await usage.touch(FRIEND, DEVICE)
    assert await usage.key_last_used(FRIEND, first) == int(at(2027, 1, 11))

    # A new key starts with no use of its own, though the person was here yesterday.
    clock.now = at(2027, 1, 12)
    second = saved(OTHER_DEVICE, clock.now)
    await usage.checked(FRIEND, OTHER_DEVICE)
    assert await usage.last_used(FRIEND) == int(at(2027, 1, 11))
    assert await usage.key_last_used(FRIEND, second) is None
    assert await usage.key_last_used(FRIEND, None) is None


async def test_a_replaced_key_still_counts_for_its_quarter():
    clock = Clock(at(2027, 1, 10))
    usage = log(clock)
    await usage.checked(FRIEND, DEVICE)
    await usage.touch(FRIEND, DEVICE)
    assert await usage.keys_used([(FRIEND, saved(DEVICE, clock.now))], "2027Q1") == 1
    await usage.checked(FRIEND, OTHER_DEVICE)
    people = [(FRIEND, saved(OTHER_DEVICE, clock.now))]
    assert await usage.keys_used(people, "2027Q1") == 2
    # Saving the same key again is still one key.
    await usage.checked(FRIEND, OTHER_DEVICE)
    assert await usage.keys_used(people, "2027Q1") == 2

    # Next quarter only the key still in use counts; last quarter keeps its two.
    clock.now = at(2027, 4, 2)
    await usage.touch(FRIEND, OTHER_DEVICE)
    assert await usage.keys_used(people, "2027Q2") == 1
    assert await usage.keys_used(people, "2027Q1") == 2
    # A key nobody used in a quarter is not counted in it.
    assert await usage.keys_used(people, "2027Q3") == 0


async def test_a_new_quarter_is_written_at_once():
    clock = Clock(datetime(2027, 3, 31, 23, 58, tzinfo=timezone.utc).timestamp())
    usage = log(clock)
    await usage.touch(FRIEND, DEVICE)
    clock.now += 300  # five minutes on, inside the ten between writes, but a new quarter
    await usage.touch(FRIEND, DEVICE)
    people = [(FRIEND, saved(DEVICE, at(2027, 1, 5)))]
    assert await usage.keys_used(people, "2027Q1") == 1 and await usage.keys_used(people, "2027Q2") == 1


async def test_a_removed_persons_key_still_counts_and_nothing_says_whose_it_was():
    clock = Clock(at(2027, 2, 1))
    store = MemoryStore()
    usage = log(clock, store)
    record = saved(DEVICE, clock.now)
    await usage.checked(FRIEND, DEVICE)
    await usage.touch(FRIEND, DEVICE)
    await usage.forget(FRIEND, record)
    assert await usage.last_used(FRIEND) is None
    assert await usage.keys_used([], "2027Q1") == 1
    kept = await store.keys(collection="hydros_usage")
    assert kept == ["removed-keys"]
    text = json.dumps(await store.get(key="removed-keys", collection="hydros_usage"))
    assert DEVICE not in text and FRIEND not in text and f"id-{len(FRIEND)}" not in text
    assert key_print(DEVICE) in text and len(key_print(DEVICE)) == 16

    # It is kept for the next quarter too, and deleted the first time the count is read after that.
    clock.now = at(2027, 5, 1)
    assert await usage.keys_used([], "2027Q1") == 1
    clock.now = at(2027, 8, 1)
    assert await usage.keys_used([], "2027Q1") == 0
    assert await store.keys(collection="hydros_usage") == []


async def test_the_record_holds_a_fingerprint_never_the_key():
    clock = Clock(at(2027, 2, 1))
    store = MemoryStore()
    usage = log(clock, store)
    await usage.checked(FRIEND, DEVICE)
    await usage.touch(FRIEND, DEVICE)
    await usage.keep(FRIEND, saved(DEVICE, clock.now))
    for key in await store.keys(collection="hydros_usage"):
        assert DEVICE not in json.dumps(await store.get(key=key, collection="hydros_usage"))


async def test_records_from_before_fingerprints_still_count():
    """A record written by an older version holds only the person's last use."""
    clock = Clock(at(2026, 12, 20))
    store = MemoryStore()
    usage = log(clock, store)
    await store.put(key=f"id-{len(FRIEND)}", collection="hydros_usage", value={"lastUsed": int(at(2026, 12, 15))})
    old_key = saved(DEVICE, at(2026, 12, 14))
    # Used after it was saved, so that use was this key's.
    assert await usage.key_last_used(FRIEND, old_key) == int(at(2026, 12, 15))
    assert await usage.keys_used([(FRIEND, old_key)], "2026Q4") == 1
    # A key saved after the person's last use hasn't been used by a tool, but
    # it was checked with HYDROS when it was saved, so it counts.
    new_key = saved(OTHER_DEVICE, at(2026, 12, 18))
    assert await usage.key_last_used(FRIEND, new_key) is None
    assert await usage.keys_used([(FRIEND, new_key)], "2026Q4") == 1
    # Deleting or replacing such a key keeps it counted.
    await usage.keep(FRIEND, old_key)
    assert await usage.keys_used([(FRIEND, None)], "2026Q4") == 1
    assert await usage.keys_used([(FRIEND, new_key)], "2026Q4") == 2


async def test_a_broken_store_never_stops_a_tool():
    class Broken(MemoryStore):
        async def get(self, *args, **kwargs):
            raise RuntimeError("down")

    usage = UsageLog(Broken(), lambda e: e)
    await usage.touch(FRIEND, DEVICE)
    await usage.checked(FRIEND, DEVICE)
    await usage.keep(FRIEND, saved(DEVICE, 1))


# ------------------------------------------------------------ the admin page

def row(page: str, email: str) -> str:
    return page.split("<h2>People</h2>")[1].split(email)[1].split("</tr>")[0]


def used(page: str) -> str:
    """The count of keys used this quarter, as the People box shows it ("1 key")."""
    return page.split("Keys used since")[1].split("<b>")[1].split("</b>")[0]


def test_the_admin_page_shows_each_keys_last_use_and_the_quarters_count(as_user):
    mcp = create_server(settings(), transport=httpx.MockTransport(net))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        page = tc.get("/admin").text
        assert used(page) == "0 keys" and "Key last used" in page
        assert "up to 20 are free" in page

        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": FRIEND_DEVICE})
        admin_sign_in(tc, OWNER)  # one sign-in per browser: back to the owner
        page = tc.get("/admin").text
        # Saved and checked with HYDROS: counted, though no tool has used it.
        assert used(page) == "1 key" and "Not yet" in row(page, FRIEND)

    as_user["email"] = FRIEND
    asyncio.run(device_name(mcp))
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        page = tc.get("/admin").text
        assert "Not yet" not in row(page, FRIEND) and used(page) == "1 key"
        assert FRIEND_DEVICE not in page and key_print(FRIEND_DEVICE) not in page

        # Deleting the key, then removing the person, leaves the count where it was.
        tc.post("/admin/users/key/delete", data={"csrf": csrf_of(page), "email": FRIEND})
        page = tc.get("/admin").text
        assert "None yet" in row(page, FRIEND) and used(page) == "1 key"
        tc.post("/admin/users/remove", data={"csrf": csrf_of(page), "email": FRIEND})
        page = tc.get("/admin").text
        assert FRIEND not in page.split("<h2>People</h2>")[1] and used(page) == "1 key"


def test_the_page_says_so_when_more_keys_were_used_than_are_free(monkeypatch):
    monkeypatch.setattr("hydros_mcp.admin_page.FREE_KEYS_PER_QUARTER", 0)
    mcp = create_server(settings(), transport=httpx.MockTransport(net))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": FRIEND_DEVICE})
        admin_sign_in(tc, OWNER)
        assert "That is over CoralVue's 0 free keys for a quarter." in tc.get("/admin").text


def test_last_used_reads_as_time_ago():
    from hydros_mcp.admin_page import _ago
    now = 1_800_000_000
    assert _ago(now - 5, now) == "just now"
    assert _ago(now - 5 * 60, now) == "5 min ago"
    assert _ago(now - 3600, now) == "1 hour ago"
    assert _ago(now - 30 * 3600, now) == "30 hours ago"
    assert _ago(now - 3 * 86400, now) == "3 days ago"
    assert _ago(now + 60, now) == "just now"  # a clock a little ahead never shows a negative time
