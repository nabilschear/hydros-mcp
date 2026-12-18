"""Sign-in for the remote server: Google accounts, limited to an allow-list.

Assistants (Claude, ChatGPT and the others listed in clients.py) connect with
the MCP OAuth flow. FastMCP's GoogleProvider acts as the OAuth server the
assistant talks to and sends you to Google to sign in.
This subclass adds one rule: only the Google accounts on the allow-list (with a
verified address) get in. The list starts as ALLOWED_EMAILS and is edited on
the admin page (see access.py); admins are always on it. Anyone else who finds
the URL can start the sign-in, but it stops at Google's answer: no code goes back
to the AI assistant, and the person sees a page that says they aren't approved yet
and links to the app page, where signing in asks for access (otherwise the
assistant would send them round the sign-in again with no reason given). Every
tool call is still checked against the list too, for someone removed later.

OAuth state (client registrations, token mappings) is stored encrypted in
Firestore so it survives Cloud Run scaling to zero.

Record names are made safe for Firestore first (firestore_id below). Some
assistants (Claude and ChatGPT among them) identify themselves by a web
address, which the sign-in code uses as a record name as it is; with its
slashes Firestore refuses it, and the sign-in page answers "Internal Server
Error".
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
from datetime import timedelta
from typing import Any, Mapping, Sequence, SupportsFloat
from urllib.parse import parse_qs, urlsplit

from key_value.aio.errors import DecryptionError
from key_value.aio.protocols import AsyncKeyValue
from key_value.aio.stores.memory import MemoryStore
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.google import GoogleProvider

from .access import AccessList
from .clients import allowed_redirects
from .config import Settings

log = logging.getLogger(__name__)

# Fixed, non-secret salts so the one SERVER_SECRET can derive separate keys.
_STORAGE_SALT = "hydros-mcp/oauth-storage/v1"
_DEVICE_KEY_SALT = "hydros-mcp/device-keys/v1"
_ADMIN_SALT = "hydros-mcp/admin/v1"


class AllowListGoogleProvider(GoogleProvider):
    def __init__(self, *, access: AccessList, **kwargs):
        super().__init__(**kwargs)
        self._access = access

    async def load_access_token(self, token: str) -> AccessToken | None:  # type: ignore[override]
        access = await super().load_access_token(token)
        if access is None:
            return None
        claims = access.claims or {}
        email = str(claims.get("email") or "").lower()
        verified = claims.get("email_verified")
        if verified in ("true", "True"):
            verified = True
        if email and verified is True and await self._access.is_allowed(email):
            return access
        log.warning("Rejected a sign-in from an account that is not on the allow-list")
        return None

    async def _handle_idp_callback(self, request: Request) -> HTMLResponse | RedirectResponse:  # type: ignore[override]
        """Google's answer to an AI assistant's sign-in: stop it here for an account
        that isn't on the allow-list, instead of handing the AI assistant a code that
        every call then refuses. FastMCP's own checks run first, unchanged."""
        response = await super()._handle_idp_callback(request)
        if not isinstance(response, RedirectResponse):
            return response
        code = parse_qs(urlsplit(response.headers.get("location", "")).query).get("code", [""])[0]
        if not code:
            return response  # an error passed back to the AI assistant
        stored = await self._code_store.get(key=code)
        if stored is None:
            return response
        email = await self._signed_in_as(stored.idp_tokens or {})
        if email and await self._access.is_allowed(email):
            return response
        await self._code_store.delete(key=code)
        log.warning("Stopped an AI assistant sign-in from an account that is not on the allow-list")
        return self._not_approved_page(email)

    async def _signed_in_as(self, idp_tokens: Mapping[str, Any]) -> str:
        """The Google-verified address behind fresh sign-in tokens, or ""."""
        token = idp_tokens.get("access_token")
        if not token:
            return ""
        try:
            checked = await self._token_validator.verify_token(token)
        except Exception:  # noqa: BLE001 - an unreadable answer is treated as no address
            log.warning("Could not read the account behind a new sign-in")
            return ""
        claims = (checked.claims if checked else None) or {}
        verified = claims.get("email_verified")
        if verified in ("true", "True"):
            verified = True
        email = str(claims.get("email") or "").lower()
        return email if email and verified is True else ""

    def _not_approved_page(self, email: str) -> HTMLResponse:
        from .setup_page import render  # here, so auth.py stays importable on its own

        home = str(self.base_url).rstrip("/") + "/"
        who = (f"<b>{html.escape(email)}</b> isn't" if email else "This Google account isn't")
        body = (
            "<section class=card>"
            f"<h2>Not approved yet</h2>"
            f"<p>{who} on the list for this Hydros MCP server yet, so your AI assistant "
            "can't connect.</p>"
            f"<p><a href='{html.escape(home, quote=True)}'>Open the Hydros MCP page</a> and sign "
            "in there. That asks the owner to add you, or shows where your request stands.</p>"
            "<p>Once you're approved, connect again from your AI assistant.</p>"
            "</section>"
        )
        return render(body, status=403, title="Hydros MCP")


_HASHED_ID_PREFIX = "sha256~"
_MAX_FIRESTORE_ID_BYTES = 1500
_RESERVED_FIRESTORE_ID = re.compile(r"__.*__", re.DOTALL)


def firestore_id(value: str) -> str:
    """Turn any record or collection name into one Firestore accepts.

    Firestore refuses a name that is empty, holds a "/", is "." or "..", looks
    like __this__, or is longer than 1500 bytes. Such a name is stored under
    "sha256~" plus its SHA-256 instead. Every other name is kept as it is, so
    records written before this existed are still found. A name that already
    starts with "sha256~" is hashed too, so two names can never share a record.
    """
    raw = value.encode("utf-8", "surrogatepass")
    safe = (
        value != ""
        and "/" not in value
        and value not in (".", "..")
        and _RESERVED_FIRESTORE_ID.fullmatch(value) is None
        and len(raw) <= _MAX_FIRESTORE_ID_BYTES
        and not value.startswith(_HASHED_ID_PREFIX)
        and value.isprintable()
    )
    return value if safe else _HASHED_ID_PREFIX + hashlib.sha256(raw).hexdigest()


# Firestore only ignores a record that is past its expiry; it never deletes
# one. Each record that expires therefore also carries the moment as a real
# Firestore timestamp in this field, which a Firestore TTL policy can act on
# (`docs/security.md`, "Clearing out expired sign-in records"). Records that never expire
# (device keys, the allow-list, last-used times) don't get the field, so a TTL
# policy can never remove them.
EXPIRY_FIELD = "expireAt"
# Deleted a little after the library stops honouring it, never before.
EXPIRY_GRACE = timedelta(hours=1)
# The collections whose records expire: FastMCP's sign-in records and the
# HYDROS state session. `docs/security.md` lists the same names for the TTL policy.
EXPIRING_COLLECTIONS = (
    "mcp-upstream-tokens",
    "mcp-oauth-proxy-clients",
    "mcp-oauth-transactions",
    "mcp-consent-csrf-tokens",
    "mcp-authorization-codes",
    "mcp-jti-mappings",
    "mcp-refresh-tokens",
    "mcp-rotated-refresh-tokens",
    "mcp-ended-grants",
    "hydros_session",
)


def firestore_store(*, database: str | None = None, client: Any = None) -> AsyncKeyValue:
    """The Firestore store, with every name made safe. `client` is for tests."""
    from key_value.aio._utils.serialization import BasicSerializationAdapter
    from key_value.aio.stores.firestore import FirestoreStore, FirestoreV1KeySanitizationStrategy

    class WithExpiryTimestamp(BasicSerializationAdapter):
        """Adds EXPIRY_FIELD to what is written for a record that expires."""

        def dump_dict(self, entry: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
            item = super().dump_dict(entry, *args, **kwargs)
            if entry.expires_at is not None:
                item[EXPIRY_FIELD] = entry.expires_at + EXPIRY_GRACE
            return item

    class SafeNames(FirestoreV1KeySanitizationStrategy):
        """firestore_id for every key and collection, in place of the library's own rules.

        The library's version refuses names that start with "S_" or "H_". The
        sign-in code makes up random names, so now and then one would start
        that way and the sign-in page would fail. This one never refuses."""

        def sanitize(self, value: str) -> str:
            return firestore_id(value)

        def validate(self, value: str) -> None:
            return None

    options: dict[str, Any] = dict(
        default_collection="hydros_mcp",
        key_sanitization_strategy=SafeNames(),
        collection_sanitization_strategy=SafeNames(),
    )
    store = FirestoreStore(client, **options) if client is not None else FirestoreStore(database=database, **options)
    # Same format the library uses for Firestore (the value as text), plus the timestamp.
    store._serialization_adapter = WithExpiryTimestamp(value_format="string")
    return store


def build_base_store(settings: Settings) -> AsyncKeyValue:
    """The raw (unencrypted) store. Always wrap it before use."""
    if settings.storage == "memory":
        return MemoryStore()
    if settings.storage == "firestore":
        return firestore_store(database=settings.firestore_database)
    raise SystemExit("OAUTH_STORAGE must be 'firestore' or 'memory'")


class TwoSecretStore:
    """An encrypted store for the time the server secret is being replaced.

    Writes use the current secret only. A read tries the current secret first;
    a record it can't open is tried with the previous secret, and when that
    opens it the record is saved again under the current one (keeping the time
    it has left), so the previous secret is needed only until each record has
    been read once.

    A record neither secret opens is an error when `strict` (device keys, the
    allow-list: better to stop than to act as if nothing was saved), and
    counts as missing otherwise (sign-in records: the person signs in again).
    """

    def __init__(self, current: AsyncKeyValue, previous: AsyncKeyValue | None, *, strict: bool) -> None:
        self._current = current
        self._previous = previous
        self._strict = strict

    async def ttl(self, key: str, *, collection: str | None = None) -> tuple[dict[str, Any] | None, float | None]:
        try:
            return await self._current.ttl(key=key, collection=collection)
        except DecryptionError:
            pass
        value, left = (None, None)
        if self._previous is not None:
            value, left = await self._previous.ttl(key=key, collection=collection)
        if value is None:
            if self._strict:
                raise DecryptionError("A stored record can't be read with the server secret")
            return None, None
        try:
            await self._current.put(key=key, value=value, collection=collection, ttl=left)
            log.info("Saved a stored record again under the current server secret")
        except Exception:  # noqa: BLE001 - the read itself worked; the next read tries again
            log.warning("Couldn't save a stored record again under the current server secret")
        return value, left

    async def get(self, key: str, *, collection: str | None = None) -> dict[str, Any] | None:
        return (await self.ttl(key, collection=collection))[0]

    async def get_many(self, keys: Sequence[str], *, collection: str | None = None) -> list[dict[str, Any] | None]:
        return [await self.get(key, collection=collection) for key in keys]

    async def ttl_many(
        self, keys: Sequence[str], *, collection: str | None = None
    ) -> list[tuple[dict[str, Any] | None, float | None]]:
        return [await self.ttl(key, collection=collection) for key in keys]

    async def put(self, key: str, value: Mapping[str, Any], *, collection: str | None = None,
                  ttl: SupportsFloat | None = None) -> None:
        await self._current.put(key=key, value=value, collection=collection, ttl=ttl)

    async def put_many(self, keys: Sequence[str], values: Sequence[Mapping[str, Any]], *,
                       collection: str | None = None, ttl: SupportsFloat | None = None) -> None:
        await self._current.put_many(keys=keys, values=values, collection=collection, ttl=ttl)

    async def delete(self, key: str, *, collection: str | None = None) -> bool:
        return await self._current.delete(key=key, collection=collection)

    async def delete_many(self, keys: Sequence[str], *, collection: str | None = None) -> int:
        return await self._current.delete_many(keys=keys, collection=collection)


def _encrypted(settings: Settings, base: AsyncKeyValue, salt: str, *, strict: bool) -> AsyncKeyValue:
    """`base` encrypted with a key derived from SERVER_SECRET and `salt`.

    While SERVER_SECRET_PREVIOUS is set, records saved under that secret are
    read too and moved to the current one. Sign-in records (`strict=False`)
    that no secret opens count as missing instead of raising."""
    current = FernetEncryptionWrapper(base, source_material=settings.server_secret, salt=salt)
    old = settings.previous_secret
    if old is None and strict:
        return current
    previous = None
    if old is not None:
        previous = FernetEncryptionWrapper(base, source_material=old, salt=salt, raise_on_decryption_error=False)
    return TwoSecretStore(current, previous, strict=strict)


def build_storage(settings: Settings, base: AsyncKeyValue | None = None) -> AsyncKeyValue:
    """Encrypted key-value store for OAuth state and the HYDROS session."""
    base = base or build_base_store(settings)
    if not settings.server_secret:
        if settings.storage == "memory":
            return base
        raise SystemExit("SERVER_SECRET is required to encrypt stored sign-in state")
    return _encrypted(settings, base, _STORAGE_SALT, strict=False)


def build_auth(settings: Settings, storage: AsyncKeyValue, access: AccessList) -> AllowListGoogleProvider:
    settings.validate_for_remote()
    return AllowListGoogleProvider(
        access=access,
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        base_url=settings.base_url,
        required_scopes=["openid", "email"],
        client_storage=storage,
        jwt_signing_key=settings.server_secret,
        # Sign-in codes go only to known assistants' own return addresses, the
        # person's own computer, and what the owner added (clients.py says why).
        allowed_client_redirect_uris=allowed_redirects(settings.extra_redirect_uris),
        # The page that asks the person to allow the AI assistant, naming it and
        # where the code goes. FastMCP's default; said here so it stays on.
        require_authorization_consent=True,
        extra_authorize_params={"prompt": "select_account consent", "access_type": "offline"},
    )


def build_device_key_storage(settings: Settings, base: AsyncKeyValue) -> AsyncKeyValue:
    """Store for users' HYDROS device keys, encrypted with its own derived key."""
    if not settings.server_secret:
        raise SystemExit("SERVER_SECRET is required to store users' device keys")
    return _encrypted(settings, base, _DEVICE_KEY_SALT, strict=True)


def build_admin_storage(settings: Settings, base: AsyncKeyValue) -> AsyncKeyValue:
    """Store for the allow-list, a replacement provider key and last-used times."""
    if not settings.server_secret:
        raise SystemExit("SERVER_SECRET is required to store admin settings")
    return _encrypted(settings, base, _ADMIN_SALT, strict=True)
