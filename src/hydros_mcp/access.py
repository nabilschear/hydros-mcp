"""Runtime-editable settings that the admin page manages.

Four small records, all in Firestore and encrypted with a key derived from
SERVER_SECRET (the same way device keys are):

* the allow-list of Google accounts that may sign in. ALLOWED_EMAILS seeds it
  the first time the server starts with an empty store; after that the admin
  page is where it changes. Admins (ADMIN_EMAILS) are always allowed and can't
  be removed from the page, so nobody can lock the owner out by mistake.
* an optional replacement HYDROS provider key, which wins over the one in
  Secret Manager until it's removed.
* when each person last used a tool, stored under a keyed hash of their email
  (not the address), written at most every few minutes per person.
* the requests for access made on the request page (/request): the addresses
  waiting for an answer, each with an optional short note and the time, the
  addresses that were turned down, and whether the page is taking requests.
  Nothing here lets anyone in: only an admin's press on the admin page moves
  an address from this record onto the allow-list.

Nothing here can grant admin rights: those come only from environment
variables, so a change made through the page can't widen who is an admin.
"""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from collections import deque
from typing import Any, Callable

from key_value.aio.protocols import AsyncKeyValue

_ADMIN_COLLECTION = "hydros_admin"
_USAGE_COLLECTION = "hydros_usage"
_ALLOWLIST_KEY = "allowlist"
_PROVIDER_KEY = "provider_key"
_REQUESTS_KEY = "requests"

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


# ------------------------------------------------------------ access requests

MAX_PENDING = 25          # requests waiting for an answer at one time
MAX_DECLINED = 100        # turned-down addresses remembered; past this the oldest go
PENDING_DAYS = 30         # a request nobody answered is dropped after this long
DECLINED_DAYS = 90        # a turned-down address may ask again after this long
MAX_NOTE = 200            # characters of the optional note
NEW_PER_HOUR = 10         # new requests taken in an hour, from everyone together
_DAY = 86400


def clean_note(raw: str | None) -> str:
    """The optional note as one short line of plain characters.

    Control and formatting characters (line breaks, and the invisible ones
    that can reorder or hide text) become spaces, runs of spaces become one,
    and the rest is cut at MAX_NOTE. It is still a stranger's text: escape it
    wherever it is shown, and never log it."""
    text = "".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in raw or "")
    return " ".join(text.split())[:MAX_NOTE]


class AccessRequests:
    """Requests for access, waiting for an admin to approve or turn down.

    `ask` is only ever called with an address Google has just verified (the
    request page's sign-in), so a request can't be filed in someone else's
    name. The limits: one waiting request per address, at most MAX_PENDING
    waiting at once, at most NEW_PER_HOUR new ones an hour from everyone
    together (counted in memory), and an address that was turned down can't
    ask again until an admin forgets it or DECLINED_DAYS pass.
    """

    def __init__(self, store: AsyncKeyValue | None, clock: Callable[[], float] = time.time,
                 per_hour: int = NEW_PER_HOUR) -> None:
        self._store = store
        self._clock = clock
        self._per_hour = per_hour
        self._recent: deque[float] = deque()
        self._memory: dict[str, Any] | None = None  # used only when there is no store (tests)
        self._lock = asyncio.Lock()

    async def _load(self) -> dict[str, Any]:
        if self._store is None:
            record = self._memory
        else:
            record = await self._store.get(key=_REQUESTS_KEY, collection=_ADMIN_COLLECTION)
        record = record or {}
        now = self._clock()
        had = len(record.get("pending") or []) + len(record.get("declined") or [])
        data = {
            "open": record.get("open", True) is not False,
            "pending": [dict(r) for r in record.get("pending") or []
                        if now - int(r.get("at") or 0) < PENDING_DAYS * _DAY],
            "declined": [dict(r) for r in record.get("declined") or []
                         if now - int(r.get("at") or 0) < DECLINED_DAYS * _DAY],
        }
        if len(data["pending"]) + len(data["declined"]) != had:
            # Something aged out: take it out of storage too, not only out of sight.
            await self._save(data)
        return data

    async def _save(self, data: dict[str, Any]) -> None:
        value = {"open": bool(data["open"]), "pending": data["pending"],
                 "declined": data["declined"][-MAX_DECLINED:], "updatedAt": int(self._clock())}
        if self._store is None:
            self._memory = value
        else:
            await self._store.put(key=_REQUESTS_KEY, collection=_ADMIN_COLLECTION, value=value)

    async def is_open(self) -> bool:
        async with self._lock:
            return bool((await self._load())["open"])

    async def set_open(self, is_open: bool) -> None:
        async with self._lock:
            data = await self._load()
            data["open"] = bool(is_open)
            await self._save(data)

    async def pending(self) -> list[dict[str, Any]]:
        """Waiting requests, oldest first: each has `email`, `note` and `at`."""
        async with self._lock:
            return (await self._load())["pending"]

    async def declined(self) -> list[dict[str, Any]]:
        async with self._lock:
            return (await self._load())["declined"]

    async def ask(self, raw_email: str, note: str | None = None) -> str:
        """File a request for a Google-verified address. Returns what happened:

        "sent" (new, now waiting), "waiting" (already asked), "declined",
        "closed" (the page isn't taking requests), "full" (too many waiting),
        "busy" (too many new ones this hour) or "invalid"."""
        email, problem = normalize_email(raw_email)
        if problem or email is None:
            return "invalid"
        async with self._lock:
            data = await self._load()
            if any(r.get("email") == email for r in data["pending"]):
                return "waiting"
            if any(r.get("email") == email for r in data["declined"]):
                return "declined"
            if not data["open"]:
                return "closed"
            if len(data["pending"]) >= MAX_PENDING:
                return "full"
            now = self._clock()
            while self._recent and now - self._recent[0] >= 3600:
                self._recent.popleft()
            if self._per_hour and len(self._recent) >= self._per_hour:
                return "busy"
            self._recent.append(now)
            data["pending"].append({"email": email, "note": clean_note(note), "at": int(now)})
            await self._save(data)
        return "sent"

    async def resolve(self, email: str) -> bool:
        """Take an address out of the waiting and turned-down lists (it was let in).

        True when it was waiting."""
        email = email.strip().lower()
        async with self._lock:
            data = await self._load()
            was_waiting = any(r.get("email") == email for r in data["pending"])
            was_declined = any(r.get("email") == email for r in data["declined"])
            if was_waiting or was_declined:
                data["pending"] = [r for r in data["pending"] if r.get("email") != email]
                data["declined"] = [r for r in data["declined"] if r.get("email") != email]
                await self._save(data)
        return was_waiting

    async def decline(self, email: str) -> bool:
        """Turn a waiting request down. True when it was waiting."""
        email = email.strip().lower()
        async with self._lock:
            data = await self._load()
            if not any(r.get("email") == email for r in data["pending"]):
                return False
            data["pending"] = [r for r in data["pending"] if r.get("email") != email]
            data["declined"].append({"email": email, "at": int(self._clock())})
            await self._save(data)
        return True

    async def forget(self, email: str) -> bool:
        """Forget that an address was turned down, so it can ask again."""
        email = email.strip().lower()
        async with self._lock:
            data = await self._load()
            if not any(r.get("email") == email for r in data["declined"]):
                return False
            data["declined"] = [r for r in data["declined"] if r.get("email") != email]
            await self._save(data)
        return True
