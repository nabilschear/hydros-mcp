"""Runtime-editable settings that the admin page manages.

Three small records, all in Firestore and encrypted with a key derived from
SERVER_SECRET (the same way device keys are):

* the allow-list of Google accounts that may sign in. ALLOWED_EMAILS seeds it
  the first time the server starts with an empty store; after that the admin
  page is where it changes. Admins (ADMIN_EMAILS) are always allowed and can't
  be removed from the page, so nobody can lock the owner out by mistake.
* an optional replacement HYDROS provider key, which wins over the one in
  Secret Manager until it's removed.
* when each person last used a tool, stored under a keyed hash of their email
  (not the address), written at most every few minutes per person.

Nothing here can grant admin rights: those come only from environment
variables, so a change made through the page can't widen who is an admin.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Callable

from key_value.aio.protocols import AsyncKeyValue

_ADMIN_COLLECTION = "hydros_admin"
_USAGE_COLLECTION = "hydros_usage"
_ALLOWLIST_KEY = "allowlist"
_PROVIDER_KEY = "provider_key"

MAX_USERS = 100  # Google's limit on test users; far more than this server is meant for
_EMAIL = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")


def normalize_email(raw: str) -> tuple[str | None, str | None]:
    """(email, error). Lowercases and checks the shape of one address."""
    email = (raw or "").strip().lower()
    if not email:
        return None, "Enter a Google account's email address."
    if len(email) > 254 or not _EMAIL.match(email):
        return None, "That doesn't look like an email address."
    return email, None


class AccessList:
    """Who may sign in: admins plus the editable list."""

    def __init__(self, store: AsyncKeyValue | None, seed: list[str], admins: set[str], ttl: float = 30.0) -> None:
        self._store = store
        self._seed = sorted({e.strip().lower() for e in seed if e.strip()})
        self.admins = {e.strip().lower() for e in admins if e.strip()}
        self._ttl = ttl
        self._cache: tuple[float, list[str]] | None = None
        self._lock = asyncio.Lock()

    def is_admin(self, email: str | None) -> bool:
        return bool(email) and email.lower() in self.admins

    async def _load(self) -> list[str]:
        if self._store is None:
            return list(self._seed)
        record = await self._store.get(key=_ALLOWLIST_KEY, collection=_ADMIN_COLLECTION)
        if record is None:
            # First start: copy ALLOWED_EMAILS in, so later edits on the page stick.
            await self._save(self._seed)
            return list(self._seed)
        return [str(e).lower() for e in record.get("emails") or []]

    async def _save(self, emails: list[str]) -> None:
        if self._store is not None:
            await self._store.put(key=_ALLOWLIST_KEY, collection=_ADMIN_COLLECTION,
                                  value={"emails": sorted(set(emails)), "updatedAt": int(time.time())})
        self._cache = (time.monotonic(), sorted(set(emails)))

    async def emails(self) -> list[str]:
        """The editable list (admins not included unless they were added)."""
        if self._cache and time.monotonic() - self._cache[0] < self._ttl:
            return list(self._cache[1])
        async with self._lock:
            emails = await self._load()
            self._cache = (time.monotonic(), emails)
            return list(emails)

    async def everyone(self) -> list[str]:
        """Admins first, then everyone else on the list."""
        listed = await self.emails()
        return sorted(self.admins) + [e for e in listed if e not in self.admins]

    async def is_allowed(self, email: str | None) -> bool:
        if not email:
            return False
        email = email.lower()
        return email in self.admins or email in await self.emails()

    async def add(self, raw: str) -> tuple[str | None, str | None]:
        email, problem = normalize_email(raw)
        if problem:
            return None, problem
        async with self._lock:
            current = await self._load()
            if email in current or email in self.admins:
                return email, None
            if len(current) >= MAX_USERS:
                return None, f"The list already has {MAX_USERS} accounts."
            await self._save(current + [email])
        return email, None

    async def remove(self, email: str) -> str | None:
        """Returns an error message, or None when removed (or not there)."""
        email = email.strip().lower()
        if email in self.admins:
            return "Admins are set in ADMIN_EMAILS on the Cloud Run service and can't be removed here."
        async with self._lock:
            current = await self._load()
            if email in current:
                await self._save([e for e in current if e != email])
        return None


class ProviderKeyStore:
    """An optional replacement provider key, saved from the admin page."""

    def __init__(self, store: AsyncKeyValue | None, from_secret_manager: str | None, ttl: float = 60.0) -> None:
        self._store = store
        self._fallback = from_secret_manager
        self._ttl = ttl
        self._cache: tuple[float, dict[str, Any] | None] | None = None

    async def _record(self) -> dict[str, Any] | None:
        if self._store is None:
            return None
        if self._cache and time.monotonic() - self._cache[0] < self._ttl:
            return self._cache[1]
        record = await self._store.get(key=_PROVIDER_KEY, collection=_ADMIN_COLLECTION)
        self._cache = (time.monotonic(), record)
        return record

    async def current(self) -> tuple[str | None, str, int | None]:
        """(key, where from: 'page', 'secret' or 'none', when it was saved on the page)."""
        record = await self._record()
        if record and record.get("providerKey"):
            return str(record["providerKey"]), "page", int(record.get("savedAt") or 0) or None
        if self._fallback:
            return self._fallback, "secret", None
        return None, "none", None

    async def put(self, provider_key: str) -> None:
        if self._store is None:
            raise RuntimeError("No store for a replacement provider key")
        value = {"providerKey": provider_key, "savedAt": int(time.time())}
        await self._store.put(key=_PROVIDER_KEY, collection=_ADMIN_COLLECTION, value=value)
        self._cache = (time.monotonic(), value)

    async def clear(self) -> None:
        if self._store is not None:
            await self._store.delete(key=_PROVIDER_KEY, collection=_ADMIN_COLLECTION)
        self._cache = (time.monotonic(), None)


def check_provider_key_format(provider_key: str) -> str | None:
    if not provider_key:
        return "Paste a provider key."
    if not provider_key.startswith("hydros_provider_"):
        return "A HYDROS provider key starts with hydros_provider_."
    if len(provider_key) > 512 or any(c.isspace() or ord(c) < 33 or ord(c) > 126 for c in provider_key):
        return "That doesn't look like a HYDROS provider key."
    return None


class UsageLog:
    """When each person last used a tool. Keyed by a hash of the email.

    `previous_user_id` says where a person's time was filed before the server
    secret was replaced (None when it wasn't); a time found there is moved."""

    def __init__(self, store: AsyncKeyValue | None, user_id: Callable[[str], str], every: float = 600.0,
                 previous_user_id: Callable[[str], str | None] | None = None) -> None:
        self._store = store
        self._user_id = user_id
        self._previous_user_id = previous_user_id or (lambda email: None)
        self._every = every
        self._written: dict[str, float] = {}

    async def touch(self, email: str) -> None:
        if self._store is None:
            return
        uid = self._user_id(email)
        now = time.time()
        if now - self._written.get(uid, 0) < self._every:
            return
        self._written[uid] = now
        if len(self._written) > 500:
            self._written.clear()
        try:
            await self._store.put(key=uid, collection=_USAGE_COLLECTION, value={"lastUsed": int(now)})
            old = self._previous_user_id(email)
            if old is not None:
                await self._store.delete(key=old, collection=_USAGE_COLLECTION)
        except Exception:  # noqa: BLE001 - usage notes must never break a tool call
            self._written.pop(uid, None)

    async def last_used(self, email: str) -> int | None:
        if self._store is None:
            return None
        uid = self._user_id(email)
        record = await self._store.get(key=uid, collection=_USAGE_COLLECTION)
        old = self._previous_user_id(email)
        if record is None and old is not None:
            record = await self._store.get(key=old, collection=_USAGE_COLLECTION)
            if record is not None:
                await self._store.put(key=uid, collection=_USAGE_COLLECTION, value=record)
                await self._store.delete(key=old, collection=_USAGE_COLLECTION)
        return int(record["lastUsed"]) if record and record.get("lastUsed") else None

    async def forget(self, email: str) -> None:
        uid = self._user_id(email)
        self._written.pop(uid, None)
        if self._store is not None:
            await self._store.delete(key=uid, collection=_USAGE_COLLECTION)
            old = self._previous_user_id(email)
            if old is not None:
                await self._store.delete(key=old, collection=_USAGE_COLLECTION)
