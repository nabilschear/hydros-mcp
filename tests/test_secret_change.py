"""Replacing SERVER_SECRET: with the old one in SERVER_SECRET_PREVIOUS, nothing saved is lost."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import httpx2 as httpx
import pytest
from fastmcp import Client
from key_value.aio.errors import DecryptionError
from key_value.aio.stores.memory import MemoryStore

from hydros_mcp import server as server_mod
from hydros_mcp.access import AccessList, ProviderKeyStore, UsageLog
from hydros_mcp.auth import (
    EXPIRY_FIELD,
    build_admin_storage,
    build_device_key_storage,
    build_storage,
    firestore_store,
)
from hydros_mcp.config import Settings
from hydros_mcp.server import create_server
from hydros_mcp.tenants import DeviceKeyStore

from test_multiuser import FRIEND, OWNER, net, settings as server_settings
from test_server import DEVICE, FRIEND_DEVICE, FakeFirestore, calls, fake_client

DOCS = Path(__file__).resolve().parent.parent / "docs"

OLD = "o" * 48
NEW = "n" * 48
KEYS = "hydros_device_keys"


def before() -> Settings:
    return Settings(provider_key=None, device_key=None, storage="memory", server_secret=OLD)


def changing() -> Settings:
    """The new secret, with the old one still named so its records can be read."""
    return Settings(provider_key=None, device_key=None, storage="memory",
                    server_secret=NEW, server_secret_previous=OLD)


def after() -> Settings:
    """The new secret alone, as once SERVER_SECRET_PREVIOUS has been removed."""
    return Settings(provider_key=None, device_key=None, storage="memory", server_secret=NEW)


def key_store(st: Settings, base) -> DeviceKeyStore:
    return DeviceKeyStore(build_device_key_storage(st, base), st.server_secret or "", st.previous_secret)


# ----------------------------------------------------------------- device keys

async def test_a_saved_device_key_is_still_there_after_the_secret_changes():
    base = MemoryStore()
    await key_store(before(), base).put(FRIEND, FRIEND_DEVICE, "Friend's tank")

    moved = await key_store(changing(), base).get(FRIEND)
    assert moved["deviceKey"] == FRIEND_DEVICE and moved["deviceName"] == "Friend's tank"

    # It now sits under the new secret alone: the old one can be taken away.
    alone = key_store(after(), base)
    assert (await alone.get(FRIEND))["deviceKey"] == FRIEND_DEVICE
    # And nothing is left where the old secret filed it.
    old_place = key_store(before(), base).user_id(FRIEND)
    assert await base.get(key=old_place, collection=KEYS) is None


async def test_without_the_previous_secret_an_old_key_is_simply_not_found():
    # The record is filed under a hash the new secret can't work out, so the
    # person is asked to save a key again. Nothing raises, nothing is deleted.
    base = MemoryStore()
    old = key_store(before(), base)
    await old.put(FRIEND, FRIEND_DEVICE, None)
    assert await key_store(after(), base).get(FRIEND) is None
    assert await base.get(key=old.user_id(FRIEND), collection=KEYS) is not None


async def test_what_was_learned_about_a_key_moves_with_it():
    base = MemoryStore()
    old = key_store(before(), base)
    await old.put(FRIEND, FRIEND_DEVICE, None)
    await old.note_access(FRIEND, FRIEND_DEVICE, "read")
    assert (await key_store(changing(), base).get(FRIEND))["access"] == "read"


async def test_saving_or_deleting_a_key_clears_the_old_copy_too():
    # Otherwise a key someone deleted, or replaced, could come back from the
    # record the old secret filed.
    base = MemoryStore()
    old = key_store(before(), base)
    old_place = old.user_id(FRIEND)

    await old.put(FRIEND, FRIEND_DEVICE, None)
    assert await key_store(changing(), base).delete(FRIEND) is True
    assert await base.get(key=old_place, collection=KEYS) is None
    assert await key_store(changing(), base).get(FRIEND) is None

    await old.put(FRIEND, FRIEND_DEVICE, None)
    now = key_store(changing(), base)
    await now.put(FRIEND, DEVICE, None)
    assert await base.get(key=old_place, collection=KEYS) is None
    assert (await now.get(FRIEND))["deviceKey"] == DEVICE


async def test_one_persons_old_record_is_never_given_to_another():
    base = MemoryStore()
    await key_store(before(), base).put(FRIEND, FRIEND_DEVICE, None)
    assert await key_store(changing(), base).get(OWNER) is None


async def test_nothing_new_is_written_with_the_old_secret():
    base = MemoryStore()
    now = key_store(changing(), base)
    await now.put(FRIEND, FRIEND_DEVICE, None)
    # Someone holding only the old secret can't read what was saved since.
    with pytest.raises(DecryptionError):
        await build_device_key_storage(before(), base).get(key=now.user_id(FRIEND), collection=KEYS)


# ------------------------------------------------- allow-list, provider key, usage

async def test_the_allow_list_and_provider_key_survive():
    base = MemoryStore()
    admin = build_admin_storage(before(), base)
    people = AccessList(admin, [OWNER], {OWNER})
    await people.add(FRIEND)
    await ProviderKeyStore(admin, None).put("hydros_provider_TESTONLY_replacement")

    admin = build_admin_storage(changing(), base)
    assert await AccessList(admin, [OWNER], {OWNER}).is_allowed(FRIEND)
    assert (await ProviderKeyStore(admin, None).current())[:2] == ("hydros_provider_TESTONLY_replacement", "page")

    # Both were saved again under the new secret as they were read.
    admin = build_admin_storage(after(), base)
    assert await AccessList(admin, [OWNER], {OWNER}).is_allowed(FRIEND)
    assert (await ProviderKeyStore(admin, None).current())[1] == "page"


async def test_without_the_previous_secret_the_allow_list_stops_rather_than_resetting():
    # Reading it as "nothing saved" would put the list back to ALLOWED_EMAILS
    # and write that over what the admin page had saved.
    base = MemoryStore()
    await AccessList(build_admin_storage(before(), base), [OWNER], {OWNER}).add(FRIEND)
    with pytest.raises(DecryptionError):
        await AccessList(build_admin_storage(after(), base), [OWNER], {OWNER}).emails()
    # Still readable with the secret it was saved under.
    assert await AccessList(build_admin_storage(before(), base), [OWNER], {OWNER}).is_allowed(FRIEND)


async def test_a_record_neither_secret_opens_still_stops_the_strict_stores():
    base = MemoryStore()
    other = Settings(provider_key=None, device_key=None, storage="memory", server_secret="x" * 48)
    await build_admin_storage(other, base).put(key="allowlist", value={"emails": []}, collection="hydros_admin")
    with pytest.raises(DecryptionError):
        await build_admin_storage(changing(), base).get(key="allowlist", collection="hydros_admin")


async def test_last_used_times_move_too():
    base = MemoryStore()
    old_keys = key_store(before(), base)
    await UsageLog(build_admin_storage(before(), base), old_keys.user_id).touch(FRIEND)

    now_keys = key_store(changing(), base)
    usage = UsageLog(build_admin_storage(changing(), base), now_keys.user_id,
                     previous_user_id=now_keys.previous_user_id)
    assert await usage.last_used(FRIEND)
    # Moved: readable with the new secret alone, gone from the old place.
    alone = key_store(after(), base)
    assert await UsageLog(build_admin_storage(after(), base), alone.user_id).last_used(FRIEND)
    assert await base.get(key=old_keys.user_id(FRIEND), collection="hydros_usage") is None

    await usage.forget(FRIEND)
    assert await usage.last_used(FRIEND) is None


# ------------------------------------------------------------- sign-in records

@fake_client
async def test_sign_in_records_are_read_and_keep_the_time_they_had_left():
    fake = FakeFirestore()
    base = firestore_store(client=fake)
    await build_storage(before(), base).put(key="c1", value={"client": "one"}, collection="mcp-oauth-proxy-clients",
                                            ttl=3600)
    expires = fake.docs[("mcp-oauth-proxy-clients", "c1")]["expires_at"]

    assert await build_storage(changing(), base).get(key="c1", collection="mcp-oauth-proxy-clients") == {"client": "one"}

    # Saved again under the new secret, still expiring when it would have
    # (give or take the moment the move took), still with its TTL timestamp.
    doc = fake.docs[("mcp-oauth-proxy-clients", "c1")]
    drift = datetime.fromisoformat(doc["expires_at"]) - datetime.fromisoformat(expires)
    assert abs(drift.total_seconds()) < 5
    assert isinstance(doc[EXPIRY_FIELD], datetime)
    assert await build_storage(after(), base).get(key="c1", collection="mcp-oauth-proxy-clients") == {"client": "one"}


async def test_a_sign_in_record_no_secret_opens_counts_as_missing():
    # Without the previous secret, people sign in again; the server must not
    # answer with an error because an old record is in the way.
    base = MemoryStore()
    await build_storage(before(), base).put(key="c1", value={"client": "one"}, collection="mcp-oauth-proxy-clients")
    store = build_storage(after(), base)
    assert await store.get(key="c1", collection="mcp-oauth-proxy-clients") is None
    assert await store.ttl(key="c1", collection="mcp-oauth-proxy-clients") == (None, None)
    assert await store.get_many(["c1", "c2"], collection="mcp-oauth-proxy-clients") == [None, None]
    # A new record takes its place as usual.
    await store.put(key="c1", value={"client": "two"}, collection="mcp-oauth-proxy-clients")
    assert await store.get(key="c1", collection="mcp-oauth-proxy-clients") == {"client": "two"}


async def test_the_store_does_everything_a_store_is_asked_to():
    base = MemoryStore()
    store = build_storage(changing(), base)
    await store.put_many(["a", "b"], [{"v": 1}, {"v": 2}], collection="hydros_session", ttl=60)
    assert await store.get_many(["a", "b", "c"], collection="hydros_session") == [{"v": 1}, {"v": 2}, None]
    values = await store.ttl_many(["a", "c"], collection="hydros_session")
    assert values[0][0] == {"v": 1} and 0 < values[0][1] <= 60 and values[1] == (None, None)
    assert await store.delete(key="a", collection="hydros_session") is True
    assert await store.delete_many(["b", "c"], collection="hydros_session") == 1
    assert await store.get(key="b", collection="hydros_session") is None


# ------------------------------------------------------------------- settings

def test_the_setting_is_read_and_a_copy_of_the_current_secret_is_ignored(monkeypatch):
    monkeypatch.chdir(Path(__file__).parent)  # no .env here
    monkeypatch.setenv("SERVER_SECRET", NEW)
    monkeypatch.setenv("SERVER_SECRET_PREVIOUS", OLD)
    assert Settings.from_env().previous_secret == OLD
    monkeypatch.setenv("SERVER_SECRET_PREVIOUS", NEW)
    assert Settings.from_env().previous_secret is None
    monkeypatch.delenv("SERVER_SECRET_PREVIOUS")
    assert Settings.from_env().previous_secret is None


def test_the_docs_name_the_setting():
    assert "### Replacing the server secret" in (DOCS / "security.md").read_text(encoding="utf-8")
    assert "| `SERVER_SECRET_PREVIOUS` |" in (DOCS / "reference.md").read_text(encoding="utf-8")


# ------------------------------------------------------------ the whole server

async def test_a_tool_call_works_after_the_change_without_saving_the_key_again(monkeypatch, caplog):
    base = MemoryStore()
    monkeypatch.setattr(server_mod, "build_base_store", lambda settings: base)
    monkeypatch.setattr(server_mod, "caller_email", lambda: FRIEND)
    await key_store(Settings(provider_key=None, device_key=None, server_secret="s" * 48), base).put(
        FRIEND, FRIEND_DEVICE, None)

    calls.clear()
    with caplog.at_level("WARNING"):
        mcp = create_server(server_settings(server_secret=NEW, server_secret_previous="s" * 48),
                            transport=httpx.MockTransport(net))
    assert any("SERVER_SECRET_PREVIOUS is set" in r.getMessage() for r in caplog.records)
    async with Client(mcp) as c:
        res = await c.call_tool("hydros_device_info", {}, raise_on_error=False)
    out = json.loads(res.content[0].text)
    assert "error" not in out
    assert calls, "the friend's own controller was read"

    # The secrets themselves never reach the log.
    assert NEW not in caplog.text and "s" * 48 not in caplog.text
