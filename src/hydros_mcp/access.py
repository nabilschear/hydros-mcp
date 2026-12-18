"""Runtime-editable settings that the admin page manages.

A few small records, all in Firestore and encrypted with a key derived from
SERVER_SECRET (the same way device keys are):

* the allow-list of Google accounts that may sign in. ALLOWED_EMAILS seeds it
  the first time the server starts with an empty store; after that the admin
  page is where it changes. Admins (ADMIN_EMAILS) are always allowed and can't
  be removed from the page, so nobody can lock the owner out by mistake.
* an optional replacement HYDROS provider key, which wins over the one in
  Secret Manager until it's removed.
* when each person last used a tool, stored under a keyed hash of their email
  (not the address), written at most every few minutes per person. With it,
  which device keys were used in which quarter, each as a short fingerprint
  and never the key, because CoralVue bills a provider by the number of
  device keys that make a request in a quarter.
* the requests for access made on the request page (/request): the addresses
  waiting for an answer, each with an optional short note and the time, the
  addresses that were turned down, and whether the page is taking requests.
  Nothing here lets anyone in: only an admin's press on the admin page moves
  an address from this record onto the allow-list. The one exception is an
  address at a domain the owner named in AUTO_APPROVE_DOMAINS (`auto_domain`),
  which the request sign-in puts on the list itself; the list remembers which
  addresses came in that way.

Nothing here can grant admin rights: those come only from environment
variables, so a change made through the page can't widen who is an admin.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
import unicodedata
from collections import deque
from datetime import datetime, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from key_value.aio.protocols import AsyncKeyValue

_ADMIN_COLLECTION = "hydros_admin"
_USAGE_COLLECTION = "hydros_usage"
_ALLOWLIST_KEY = "allowlist"
_PROVIDER_KEY = "provider_key"
_REQUESTS_KEY = "requests"
_GONE_KEY = "removed-keys"  # in the usage collection, beside the per-person records

# CoralVue's API terms: a provider key stays free while 20 or fewer device keys
# make a request in a billing quarter.
FREE_KEYS_PER_QUARTER = 20
_MAX_PRINTS = 40  # fingerprints kept for one person; far more than anyone replaces a key
# The most different device keys one person can put to HYDROS in a quarter by
# saving them. Each one counts toward what CoralVue bills, so replacing a key
# over and over must stop somewhere. Admins are not held to it: the bill is theirs.
MAX_KEYS_PER_PERSON = 5
_MAX_GONE = 400   # fingerprints kept for keys whose owners were removed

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


def auto_domain(email: str | None, domains: list[str] | set[str] | None) -> str | None:
    """The domain in `domains` that this address is at, or None.

    Only a whole, exact match of what follows the @ counts, whatever its
    capitals: a subdomain, a longer name that ends the same way, or a name
    that only starts the same never does. The caller must already know that
    Google verified the address."""
    if not domains or not isinstance(email, str):
        return None
    address, problem = normalize_email(email)
    if problem or address is None:
        return None
    domain = address.rpartition("@")[2]
    return domain if domain in {str(d).lower() for d in domains} else None


class AccessList:
    """Who may sign in: admins plus the editable list."""

    def __init__(self, store: AsyncKeyValue | None, seed: list[str], admins: set[str], ttl: float = 30.0) -> None:
        self._store = store
        self._seed = sorted({e.strip().lower() for e in seed if e.strip()})
        self.admins = {e.strip().lower() for e in admins if e.strip()}
        self._ttl = ttl
        self._cache: tuple[float, list[str]] | None = None
        self._auto: set[str] = set()  # on the list through AUTO_APPROVE_DOMAINS, not an admin's press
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
        emails = [str(e).lower() for e in record.get("emails") or []]
        self._auto = {str(e).lower() for e in record.get("auto") or []} & set(emails)
        return emails

    async def _save(self, emails: list[str]) -> None:
        self._auto &= set(emails)
        if self._store is not None:
            value: dict[str, Any] = {"emails": sorted(set(emails)), "updatedAt": int(time.time())}
            if self._auto:
                value["auto"] = sorted(self._auto)
            await self._store.put(key=_ALLOWLIST_KEY, collection=_ADMIN_COLLECTION, value=value)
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

    async def automatic(self) -> set[str]:
        """The addresses on the list that were approved automatically."""
        listed = await self.emails()
        return self._auto & set(listed)

    async def add(self, raw: str, automatic: bool = False) -> tuple[str | None, str | None]:
        """Put an address on the list. `automatic` marks it as approved through
        AUTO_APPROVE_DOMAINS, for the admin page to show."""
        email, problem = normalize_email(raw)
        if problem:
            return None, problem
        async with self._lock:
            current = await self._load()
            if email in current or email in self.admins:
                return email, None
            if len(current) >= MAX_USERS:
                return None, f"The list already has {MAX_USERS} accounts."
            if automatic:
                self._auto.add(email)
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


def key_print(device_key: str) -> str:
    """A short fingerprint of a device key: enough to tell two keys apart and
    to see that a key saved again is the same one, never enough to get the key
    back. It is only ever stored inside an encrypted usage record."""
    return hashlib.sha256(f"hydros-mcp/key-use/v1\0{device_key}".encode()).hexdigest()[:16]


def quarter_of(ts: float) -> str:
    """The calendar quarter (UTC) a time falls in, like "2027Q1"."""
    day = datetime.fromtimestamp(float(ts), timezone.utc)
    return f"{day.year}Q{(day.month - 1) // 3 + 1}"


def quarter_before(quarter: str) -> str:
    year, number = int(quarter[:4]), int(quarter[5:])
    return f"{year - 1}Q4" if number == 1 else f"{year}Q{number - 1}"


def quarter_start(quarter: str) -> datetime:
    return datetime(int(quarter[:4]), 3 * int(quarter[5:]) - 2, 1, tzinfo=timezone.utc)


def _prints(record: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The fingerprints in a usage record: {print: {"at": last tool use, "q": [quarters]}}."""
    found = (record or {}).get("keys")
    if not isinstance(found, dict):
        return {}
    return {str(fp): {"at": e.get("at"), "q": [str(q) for q in e.get("q") or []]}
            for fp, e in found.items() if isinstance(e, dict)}


def _seen(record: dict[str, Any] | None, saved: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """A person's fingerprints, with what is known of their saved key filled in.

    A saved key made a request in the quarter it was saved (the app page
    checks a key with HYDROS before saving it), and any tool call since then
    used that key. That holds for records written before fingerprints were
    kept, so those keys are counted too."""
    prints = _prints(record)
    key = str((saved or {}).get("deviceKey") or "")
    if not key:
        return prints
    entry = prints.setdefault(key_print(key), {"at": None, "q": []})
    saved_at = int((saved or {}).get("savedAt") or 0)
    last = int((record or {}).get("lastUsed") or 0)
    if saved_at and last >= saved_at and not entry["at"]:
        entry["at"] = last
    for ts in (saved_at, entry["at"]):
        if ts and quarter_of(ts) not in entry["q"]:
            entry["q"].append(quarter_of(ts))
    return prints


def _trim(prints: dict[str, dict[str, Any]], now: float, keep: str = "",
          most: int = _MAX_PRINTS) -> dict[str, dict[str, Any]]:
    """Drop fingerprints not used this quarter or the last one (never `keep`)."""
    wanted = {quarter_of(now), quarter_before(quarter_of(now))}
    kept = {}
    for fp, entry in prints.items():
        quarters = [q for q in entry["q"] if q in wanted]
        if quarters or fp == keep:
            kept[fp] = {"at": entry["at"], "q": quarters}
    while len(kept) > most:
        oldest = min((fp for fp in kept if fp != keep), key=lambda fp: kept[fp]["at"] or 0)
        del kept[oldest]
    return kept


_ZONE_NAME = re.compile(r"[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+){0,3}")


def clean_zone(raw: str | None) -> str | None:
    """A time zone name like "America/Los_Angeles" if it is one this server knows, else None.

    The name comes from a visitor's browser, so it is checked before anything uses it."""
    name = (raw or "").strip()
    if not name or len(name) > 64 or not _ZONE_NAME.fullmatch(name):
        return None
    try:
        ZoneInfo(name)
    except Exception:  # noqa: BLE001 - not a zone: no file by that name, or not a zone file
        return None
    return name


class UsageLog:
    """When each person last used a tool, and which device keys were used in
    which quarter. Keyed by a hash of the email; a key is only a fingerprint.

    `previous_user_id` says where a person's record was filed before the server
    secret was replaced (None when it wasn't); a record found there is moved."""

    def __init__(self, store: AsyncKeyValue | None, user_id: Callable[[str], str], every: float = 600.0,
                 previous_user_id: Callable[[str], str | None] | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self._store = store
        self._user_id = user_id
        self._previous_user_id = previous_user_id or (lambda email: None)
        self._every = every
        self._clock = clock
        self._written: dict[tuple[str, str, str], float] = {}
        self._zones: dict[str, str] = {}

    async def record(self, email: str) -> dict[str, Any]:
        """A person's usage record ({} when there is none)."""
        if self._store is None:
            return {}
        uid = self._user_id(email)
        record = await self._store.get(key=uid, collection=_USAGE_COLLECTION)
        old = self._previous_user_id(email)
        if record is None and old is not None:
            record = await self._store.get(key=old, collection=_USAGE_COLLECTION)
            if record is not None:
                await self._store.put(key=uid, collection=_USAGE_COLLECTION, value=record)
                await self._store.delete(key=old, collection=_USAGE_COLLECTION)
        return dict(record) if record else {}

    async def _note(self, email: str, device_key: str | None, *, tool: bool, always: bool) -> None:
        if self._store is None:
            return
        uid = self._user_id(email)
        now = self._clock()
        fp = key_print(device_key) if device_key else ""
        # A new key or a new quarter is written at once; otherwise at most every `every` seconds.
        slot = (uid, fp, quarter_of(now))
        if not always:
            if now - self._written.get(slot, 0) < self._every:
                return
            self._written[slot] = now
            if len(self._written) > 500:
                self._written = {slot: now}
        try:
            record = await self.record(email)
            if tool:
                record["lastUsed"] = int(now)
            else:
                # A key is being saved: an earlier switch-off no longer applies.
                record.pop("switchedOffAt", None)
            if fp:
                prints = _prints(record)
                entry = prints.setdefault(fp, {"at": None, "q": []})
                if tool:
                    entry["at"] = int(now)
                if quarter_of(now) not in entry["q"]:
                    entry["q"].append(quarter_of(now))
                record["keys"] = _trim(prints, now, keep=fp)
            await self._store.put(key=uid, collection=_USAGE_COLLECTION, value=record)
        except Exception:  # noqa: BLE001 - usage notes must never break a tool call
            if not always:
                self._written.pop(slot, None)

    async def touch(self, email: str, device_key: str | None = None) -> None:
        """A tool was called by this person, with this device key if they have one."""
        await self._note(email, device_key, tool=True, always=False)

    async def checked(self, email: str, device_key: str) -> None:
        """HYDROS was asked about this key (the app page's check before saving
        it). That is a request by the key, though not a use of a tool."""
        await self._note(email, device_key, tool=False, always=True)

    async def keep(self, email: str, saved: dict[str, Any] | None) -> None:
        """Before a saved key is replaced or deleted: write down what its record
        showed about its use, so it still counts for the quarter."""
        if self._store is None or not (saved or {}).get("deviceKey"):
            return
        try:
            record = await self.record(email)
            record["keys"] = _trim(_seen(record, saved), self._clock())
            await self._store.put(key=self._user_id(email), collection=_USAGE_COLLECTION, value=record)
        except Exception:  # noqa: BLE001 - never in the way of deleting a key
            pass

    async def note_switched_off(self, email: str) -> None:
        """A saved key of this person's was switched off for going unused."""
        if self._store is None:
            return
        try:
            record = await self.record(email)
            record["switchedOffAt"] = int(self._clock())
            await self._store.put(key=self._user_id(email), collection=_USAGE_COLLECTION, value=record)
        except Exception:  # noqa: BLE001 - the key is already gone; this is only a note
            pass

    async def note_zone(self, email: str, zone: str | None) -> None:
        """The person's browser said which time zone they are in (the app and admin
        pages, signed in). Kept with their usage record so a mail to them can give
        dates in their own time; written only when it changes."""
        zone = clean_zone(zone)
        if self._store is None or zone is None:
            return
        uid = self._user_id(email)
        if self._zones.get(uid) == zone:
            return
        try:
            record = await self.record(email)
            if record.get("tz") != zone:
                record["tz"] = zone
                await self._store.put(key=uid, collection=_USAGE_COLLECTION, value=record)
            if len(self._zones) > 500:
                self._zones = {}
            self._zones[uid] = zone
        except Exception:  # noqa: BLE001 - only a note; never in the way of a page
            pass

    async def zone(self, email: str) -> str | None:
        """The time zone this person's browser last gave, or None."""
        try:
            return clean_zone((await self.record(email)).get("tz"))
        except Exception:  # noqa: BLE001 - a mail falls back to the server's zone
            return None

    async def switched_off_at(self, email: str) -> int | None:
        """When a key of this person's was last switched off for going unused."""
        at = (await self.record(email)).get("switchedOffAt")
        return int(at) if at else None

    async def last_used(self, email: str) -> int | None:
        record = await self.record(email)
        return int(record["lastUsed"]) if record.get("lastUsed") else None

    async def key_last_used(self, email: str, saved: dict[str, Any] | None) -> int | None:
        """When a tool last used the device key this person has saved now."""
        key = str((saved or {}).get("deviceKey") or "")
        if not key:
            return None
        at = _seen(await self.record(email), saved).get(key_print(key), {}).get("at")
        return int(at) if at else None

    async def keys_this_quarter(self, email: str, saved: dict[str, Any] | None) -> set[str]:
        """The fingerprints of the device keys this person has put to HYDROS this quarter."""
        quarter = quarter_of(self._clock())
        return {fp for fp, e in _seen(await self.record(email), saved).items() if quarter in e["q"]}

    async def keys_used(self, people: list[tuple[str, dict[str, Any] | None]], quarter: str) -> int:
        """How many different device keys made a request in a quarter.

        `people` is everyone on the list with their saved key record. Keys that
        were replaced, deleted or removed with their owner during the quarter
        still count, as they do for CoralVue."""
        used: set[str] = set()
        for email, saved in people:
            used.update(fp for fp, e in _seen(await self.record(email), saved).items() if quarter in e["q"])
        used.update(fp for fp, e in (await self._gone()).items() if quarter in e["q"])
        return len(used)

    async def _gone(self) -> dict[str, dict[str, Any]]:
        """Fingerprints of keys whose owners were removed. One that is two
        quarters old is deleted here, on the way past."""
        if self._store is None:
            return {}
        found = _prints(await self._store.get(key=_GONE_KEY, collection=_USAGE_COLLECTION))
        gone = _trim(found, self._clock(), most=_MAX_GONE)
        if len(gone) != len(found):
            if gone:
                await self._store.put(key=_GONE_KEY, collection=_USAGE_COLLECTION, value={"keys": gone})
            else:
                await self._store.delete(key=_GONE_KEY, collection=_USAGE_COLLECTION)
        return gone

    async def forget(self, email: str, saved: dict[str, Any] | None = None) -> None:
        """Delete a person's usage record. The fingerprints of keys they used
        this quarter or the last are kept, with nothing that says whose they
        were, so the count of keys used stays right. `saved` is their saved key
        record, if they have one."""
        uid = self._user_id(email)
        self._written = {slot: at for slot, at in self._written.items() if slot[0] != uid}
        self._zones.pop(uid, None)
        if self._store is None:
            return
        now = self._clock()
        theirs = _trim(_seen(await self.record(email), saved), now)
        if theirs:
            gone = await self._gone()
            for fp, entry in theirs.items():
                kept = gone.setdefault(fp, {"at": None, "q": []})
                kept["q"] = sorted(set(kept["q"]) | set(entry["q"]))
                kept["at"] = max(kept["at"] or 0, entry["at"] or 0) or None
            await self._store.put(key=_GONE_KEY, collection=_USAGE_COLLECTION,
                                  value={"keys": _trim(gone, now, most=_MAX_GONE)})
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

    async def status(self, email: str) -> str | None:
        """Where an address's request stands: "waiting", "declined" or None (no request)."""
        email = email.strip().lower()
        async with self._lock:
            data = await self._load()
        if any(r.get("email") == email for r in data["pending"]):
            return "waiting"
        if any(r.get("email") == email for r in data["declined"]):
            return "declined"
        return None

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

    async def turn_down(self, email: str) -> None:
        """Put an address on the turned-down list whether or not it was waiting.

        For an account an admin removed whose domain is approved automatically:
        without this, its next sign-in would put it straight back on the list."""
        email = email.strip().lower()
        async with self._lock:
            data = await self._load()
            data["pending"] = [r for r in data["pending"] if r.get("email") != email]
            data["declined"] = [r for r in data["declined"] if r.get("email") != email]
            data["declined"].append({"email": email, "at": int(self._clock())})
            await self._save(data)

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
