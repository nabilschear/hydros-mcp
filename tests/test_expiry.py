"""Records that expire carry a real timestamp, so a Firestore TTL policy can delete them."""

from __future__ import annotations

import inspect
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hydros_mcp.auth import (
    EXPIRING_COLLECTIONS,
    EXPIRY_FIELD,
    EXPIRY_GRACE,
    build_admin_storage,
    build_device_key_storage,
    build_storage,
    firestore_store,
)
from hydros_mcp.config import Settings

from test_server import FakeFirestore, fake_client

DOC = Path(__file__).resolve().parent.parent / "docs" / "security.md"


def secret_settings() -> Settings:
    return Settings(provider_key=None, device_key=None, storage="firestore", server_secret="k" * 48)


@fake_client
async def test_a_record_that_expires_carries_a_timestamp():
    fake = FakeFirestore()
    store = firestore_store(client=fake)
    before = datetime.now(timezone.utc)
    await store.put(key="code-1", value={"v": 1}, collection="mcp-authorization-codes", ttl=300)
    doc = fake.docs[("mcp-authorization-codes", "code-1")]
    stamp = doc[EXPIRY_FIELD]
    # A real date and time, which is the only kind of field a TTL policy acts on.
    assert isinstance(stamp, datetime) and stamp.tzinfo is not None
    # Never earlier than the moment the library itself stops honouring the record.
    assert stamp == datetime.fromisoformat(doc["expires_at"]) + EXPIRY_GRACE
    assert before + timedelta(seconds=299) + EXPIRY_GRACE <= stamp <= datetime.now(timezone.utc) + timedelta(seconds=301) + EXPIRY_GRACE
    # The extra field doesn't get in the way of reading the record back.
    assert await store.get(key="code-1", collection="mcp-authorization-codes") == {"v": 1}


@fake_client
async def test_a_record_that_never_expires_has_no_timestamp():
    fake = FakeFirestore()
    store = firestore_store(client=fake)
    await store.put(key="allowlist", value={"emails": []}, collection="hydros_admin")
    assert EXPIRY_FIELD not in fake.docs[("hydros_admin", "allowlist")]


@fake_client
async def test_device_keys_and_admin_records_never_get_a_timestamp():
    # These are stored for good. A TTL policy must have nothing to act on.
    fake = FakeFirestore()
    st = secret_settings()
    base = firestore_store(client=fake)
    await build_device_key_storage(st, base).put(key="u1", value={"key": "x"}, collection="hydros_device_keys")
    await build_admin_storage(st, base).put(key="allowlist", value={"emails": []}, collection="hydros_admin")
    await build_admin_storage(st, base).put(key="u1", value={"lastUsed": 1}, collection="hydros_usage")
    assert len(fake.docs) == 3
    assert all(EXPIRY_FIELD not in doc for doc in fake.docs.values())


@fake_client
async def test_the_timestamp_survives_encryption_and_the_value_stays_encrypted():
    fake = FakeFirestore()
    store = build_storage(secret_settings(), firestore_store(client=fake))
    await store.put(key="current", value={"token": "session-token-TESTONLY"}, collection="hydros_session", ttl=600)
    doc = fake.docs[("hydros_session", "current")]
    assert isinstance(doc[EXPIRY_FIELD], datetime)
    assert "session-token-TESTONLY" not in repr(doc)
    assert await store.get(key="current", collection="hydros_session") == {"token": "session-token-TESTONLY"}


@fake_client
async def test_records_written_before_the_timestamp_existed_are_still_read():
    fake = FakeFirestore()
    store = firestore_store(client=fake)
    later = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    fake.docs[("mcp-refresh-tokens", "old")] = {
        "version": 1, "value": '{"v": "old"}', "created_at": datetime.now(timezone.utc).isoformat(), "expires_at": later,
    }
    assert await store.get(key="old", collection="mcp-refresh-tokens") == {"v": "old"}


def test_every_collection_the_sign_in_code_uses_is_listed():
    # If FastMCP adds or renames a sign-in collection, the list and the command in docs/security.md must follow.
    from fastmcp.server.auth.oauth_proxy import proxy

    used = set(re.findall(r'default_collection="(mcp-[a-z-]+)"', inspect.getsource(proxy)))
    assert used, "FastMCP's sign-in collections were not found where they used to be"
    assert used == {name for name in EXPIRING_COLLECTIONS if name.startswith("mcp-")}
    assert "hydros_session" in EXPIRING_COLLECTIONS
    for kept in ("hydros_device_keys", "hydros_admin", "hydros_usage"):
        assert kept not in EXPIRING_COLLECTIONS


def test_the_documented_command_names_the_same_field_and_collections():
    text = DOC.read_text()
    section = text[text.index("### Clearing out expired sign-in records"):]
    section = section[: section.index("\n## ")] if "\n## " in section else section
    assert f"ttls update {EXPIRY_FIELD} " in section
    listed = re.search(r"for c in ([^;]+);", section).group(1).split()
    assert listed == list(EXPIRING_COLLECTIONS)
