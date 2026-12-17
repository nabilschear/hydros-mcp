"""Which HYDROS device key each signed-in person uses.

A shared server reads several people's controllers. Each person signs in with
Google and saves their own device key on the server's page (/); each person
chooses in the HYDROS app whether that key is read-only or has write access.
Tools then call HYDROS with the server's provider key and the caller's device
key, so one person can never read or change another's tank.

Device keys are stored in Firestore under a keyed hash of the email address
(never the address itself), encrypted with a key derived from SERVER_SECRET.

There is no default key on a shared server: every account, the owner's
included, uses only the key it saved on the server's page, and HYDROS_DEVICE_KEY
is ignored there. Local modes (stdio, AUTH_MODE=none on 127.0.0.1) have no
sign-in and no server page, so they read the one key from HYDROS_DEVICE_KEY.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

import httpx2 as httpx
from key_value.aio.protocols import AsyncKeyValue

from .access import AccessList, ProviderKeyStore, UsageLog
from .config import Settings
from .hydros import HydrosClient, HydrosError

_KEYS_COLLECTION = "hydros_device_keys"
_MAX_CLIENTS = 50


def _digest(secret: str, purpose: str, value: str) -> str:
    key = hashlib.sha256(f"{purpose}\0{secret}".encode()).digest()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()[:40]


def check_device_key_format(device_key: str) -> str | None:
    """Return an error message, or None if the text looks like a key."""
    if not device_key:
        return "Paste a device key."
    if len(device_key) < 8 or len(device_key) > 512:
        return "That doesn't look like a HYDROS device key (wrong length)."
    if any(c.isspace() or ord(c) < 33 or ord(c) > 126 for c in device_key):
        return "That doesn't look like a HYDROS device key (it has spaces or unusual characters)."
    if device_key.startswith("hydros_provider_"):
        return "That's a provider key. Paste the device key you made in the HYDROS app."
    return None


# What a saved key was seen to allow. A record without "access" is one HYDROS
# hasn't been asked to change anything with yet.
ACCESS_LEVELS = ("read", "write")


def known_access(saved: dict[str, Any] | None) -> str | None:
    """"read", "write", or None while it isn't known (or there is no key)."""
    level = (saved or {}).get("access")
    return level if level in ACCESS_LEVELS else None


class DeviceKeyStore:
    """Per-user device keys, encrypted at rest.

    A person's record is filed under a hash of their address keyed with the
    server secret. While the secret is being replaced (`previous_secret`), a
    record still filed under the old secret's hash is found there and moved to
    the new one, so nobody has to save their key again."""

    def __init__(self, store: AsyncKeyValue, server_secret: str, previous_secret: str | None = None) -> None:
        self._store = store
        self._secret = server_secret
        self._previous = previous_secret if previous_secret and previous_secret != server_secret else None

    def user_id(self, email: str) -> str:
        return _digest(self._secret, "hydros-mcp/user-id/v1", email.strip().lower())

    def previous_user_id(self, email: str) -> str | None:
        """Where this person's records were filed under the previous secret, if one is set."""
        if self._previous is None:
            return None
        return _digest(self._previous, "hydros-mcp/user-id/v1", email.strip().lower())

    def log_id(self, email: str) -> str:
        """How a person appears in the record of changes: the start of their
        keyed hash, enough to tell people apart without logging an address."""
        return self.user_id(email)[:12]

    async def get(self, email: str) -> dict[str, Any] | None:
        uid = self.user_id(email)
        record = await self._store.get(key=uid, collection=_KEYS_COLLECTION)
        old = self.previous_user_id(email)
        if record is None and old is not None:
            record = await self._store.get(key=old, collection=_KEYS_COLLECTION)
            if record is not None:
                await self._store.put(key=uid, value=record, collection=_KEYS_COLLECTION)
                await self._store.delete(key=old, collection=_KEYS_COLLECTION)
        return record

    async def put(self, email: str, device_key: str, device_name: str | None) -> None:
        """Save (or replace) a person's key.

        What the key may do (read, or read and write) was fixed when it was
        made in the HYDROS app, and no read call reports it. A new record
        therefore starts with it unknown; `note_access` fills it in."""
        record = {"deviceKey": device_key, "deviceName": device_name or "", "savedAt": int(time.time())}
        await self._store.put(key=self.user_id(email), value=record, collection=_KEYS_COLLECTION)
        await self._delete_previous(email)

    async def note_access(self, email: str, device_key: str, level: str) -> None:
        """Remember what HYDROS showed about a key's access: "read" or "write".

        Learned only from HYDROS's own answer to a change the person asked for
        (accepted, or refused as read-only), never by sending a change to find
        out. Skipped when the saved key is no longer the one that was used."""
        if level not in ACCESS_LEVELS:
            return
        saved = await self.get(email)
        if not saved or saved.get("deviceKey") != device_key or saved.get("access") == level:
            return
        await self._store.put(key=self.user_id(email), value={**saved, "access": level},
                              collection=_KEYS_COLLECTION)

    async def mark(self, email: str, device_key: str, **fields: int) -> None:
        """Note when the idle check warned about this key ("warnedAt") or the person
        kept it on ("keptAt"). Skipped when the saved key is no longer this one."""
        fields = {k: int(v) for k, v in fields.items() if k in ("warnedAt", "keptAt")}
        saved = await self.get(email)
        if not fields or not saved or saved.get("deviceKey") != device_key:
            return
        await self._store.put(key=self.user_id(email), value={**saved, **fields},
                              collection=_KEYS_COLLECTION)

    async def delete(self, email: str) -> bool:
        gone = bool(await self._store.delete(key=self.user_id(email), collection=_KEYS_COLLECTION))
        return bool(await self._delete_previous(email)) or gone

    async def _delete_previous(self, email: str) -> bool:
        """Remove a record still filed under the previous secret, so it can't come back."""
        old = self.previous_user_id(email)
        if old is None:
            return False
        return bool(await self._store.delete(key=old, collection=_KEYS_COLLECTION))


class Tenants:
    """Turns "who is calling" into a HYDROS client for their controller."""

    def __init__(
        self,
        settings: Settings,
        keys: DeviceKeyStore | None,
        session_store: AsyncKeyValue | None,
        transport: httpx.AsyncBaseTransport | None = None,
        provider: ProviderKeyStore | None = None,
        usage: UsageLog | None = None,
        idle: Any | None = None,
    ) -> None:
        self.settings = settings
        self.keys = keys
        self.provider = provider or ProviderKeyStore(None, settings.provider_key)
        self.usage = usage or UsageLog(None, lambda e: e)
        # Switches off keys that go unused (idle_keys.IdleKeys); None when off.
        self.idle = idle
        self._session_store = session_store
        self._transport = transport
        self._clients: dict[str, HydrosClient] = {}

    @property
    def setup_url(self) -> str | None:
        return f"{self.settings.site}/" if self.settings.site else None

    async def device_key_for(self, email: str | None) -> tuple[str | None, str]:
        """(device key, where it came from: 'saved', 'local' or 'none').

        A signed-in account only ever gets the key it saved on the server's page.
        `email` is None only in a local mode, which uses HYDROS_DEVICE_KEY."""
        if email is None:
            local = self.settings.local_device_key
            return (local, "local") if local else (None, "none")
        if self.keys is not None:
            saved = await self.keys.get(email)
            if saved and saved.get("deviceKey"):
                # A key past its unused date is switched off now, not used once more.
                if self.idle is not None and await self.idle.check(email, saved, mail=False) == "off":
                    return None, "none"
                return str(saved["deviceKey"]), "saved"
        return None, "none"

    async def saved_key_count(self, access: AccessList) -> int:
        """How many people on the list have a device key saved."""
        if self.keys is None:
            return 0
        count = 0
        for email in await access.everyone():
            saved = await self.keys.get(email)
            count += bool(saved and saved.get("deviceKey"))
        return count

    async def room_for_new_key(self, email: str, access: AccessList) -> bool:
        """False when saving a key for `email` would take the server past MAX_DEVICE_KEYS.

        Replacing a key the person already has is always allowed."""
        limit = self.settings.max_device_keys
        if not limit or self.keys is None:
            return True
        saved = await self.keys.get(email)
        if saved and saved.get("deviceKey"):
            return True
        return await self.saved_key_count(access) < limit

    async def provider_key(self) -> str:
        key, _, _ = await self.provider.current()
        if not key:
            raise HydrosError(None, "The server has no HYDROS provider key set (HYDROS_PROVIDER_KEY).")
        return key

    def client_for_key(self, device_key: str, provider_key: str | None = None) -> HydrosClient:
        provider_key = provider_key or self.settings.provider_key or ""
        fingerprint = _digest(self.settings.server_secret or "local", "hydros-mcp/session/v1",
                              f"{provider_key}:{device_key}")
        client = self._clients.get(fingerprint)
        if client is None:
            if len(self._clients) >= _MAX_CLIENTS:
                self._clients.pop(next(iter(self._clients)))
            local = self.settings.local_device_key
            original = bool(local) and device_key == local and provider_key == self.settings.provider_key
            client = HydrosClient(
                provider_key,
                device_key,
                api_base=self.settings.api_base,
                session_store=self._session_store,
                transport=self._transport,
                # A local mode's one key keeps the old session slot ("current").
                session_key="current" if original else f"k-{fingerprint}",
            )
            self._clients[fingerprint] = client
        return client

    async def client_for(self, email: str | None) -> HydrosClient:
        device_key, _ = await self.device_key_for(email)
        if email is not None:
            # Noted per key, so the admin page can show when each key was last
            # used and how many keys were used this quarter.
            await self.usage.touch(email, device_key)
            if self.idle is not None:
                self.idle.sweep_soon()
        if not device_key and email is None:
            raise HydrosError(None, "HYDROS_DEVICE_KEY is not set. Without sign-in the server reads one "
                                    "controller, with the device key from that setting (see README, Running locally).")
        if not device_key:
            where = f" at {self.setup_url}" if self.setup_url else " on the server's own page"
            raise HydrosError(
                None,
                "No HYDROS device key is saved for this account yet. Open the server's page"
                f"{where}, sign in with the same Google account, and paste a device key "
                "made in the HYDROS app (Read only is enough for reading)." + self._idle_note(),
            )
        return self.client_for_key(device_key, await self.provider_key())

    def _idle_note(self) -> str:
        if self.idle is None or not self.idle.on:
            return ""
        return (f" A key that goes {self.idle.days} days without use is switched off, "
                "so you may need to save yours again.")

    async def check_key(self, device_key: str, provider_key: str | None = None) -> str:
        """Try a device key (and optionally a new provider key) with one read.

        Returns the controller's name."""
        provider_key = provider_key or await self.provider_key()
        probe = HydrosClient(provider_key, device_key, api_base=self.settings.api_base,
                             transport=self._transport)
        try:
            data = await probe.get_device()
        finally:
            await probe.aclose()
        return device_name(data)


def device_name(data: Any) -> str:
    items = data if isinstance(data, list) else [data]
    for item in items:
        if isinstance(item, dict):
            for field in ("friendlyName", "name", "deviceName"):
                if item.get(field):
                    return str(item[field])[:80]
    return "your controller"
