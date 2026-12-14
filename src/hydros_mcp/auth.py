"""Sign-in for the remote server: Google accounts, limited to an allow-list.

Claude's custom connectors use the MCP OAuth flow. FastMCP's GoogleProvider
acts as the OAuth server Claude talks to and sends you to Google to sign in.
This subclass adds one rule: only the Google accounts on the allow-list (with a
verified address) get in. The list starts as ALLOWED_EMAILS and is edited on
the admin page (see access.py); admins are always on it. Anyone else who finds the URL can start the sign-in
but every tool call is rejected.

OAuth state (client registrations, token mappings) is stored encrypted in
Firestore so it survives Cloud Run scaling to zero.

Record names are made safe for Firestore first (firestore_id below). Claude's
published identity is a web address, which the sign-in code uses as a record
name as it is; with its slashes Firestore refuses it, and the sign-in page
answers "Internal Server Error".
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import timedelta
from typing import Any

from key_value.aio.protocols import AsyncKeyValue
from key_value.aio.stores.memory import MemoryStore
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper

from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.google import GoogleProvider

from .access import AccessList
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


def build_storage(settings: Settings, base: AsyncKeyValue | None = None) -> AsyncKeyValue:
    """Encrypted key-value store for OAuth state and the HYDROS session."""
    base = base or build_base_store(settings)
    if not settings.server_secret:
        if settings.storage == "memory":
            return base
        raise SystemExit("SERVER_SECRET is required to encrypt stored sign-in state")
    return FernetEncryptionWrapper(base, source_material=settings.server_secret, salt=_STORAGE_SALT)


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
        # Only Claude's own redirect addresses may receive sign-in codes.
        allowed_client_redirect_uris=[
            "https://claude.ai/api/mcp/auth_callback",
            "https://claude.com/api/mcp/auth_callback",
            "http://localhost:*",
            "http://127.0.0.1:*",
        ],
        extra_authorize_params={"prompt": "select_account consent", "access_type": "offline"},
    )


def build_device_key_storage(settings: Settings, base: AsyncKeyValue) -> AsyncKeyValue:
    """Store for users' HYDROS device keys, encrypted with its own derived key."""
    if not settings.server_secret:
        raise SystemExit("SERVER_SECRET is required to store users' device keys")
    return FernetEncryptionWrapper(base, source_material=settings.server_secret, salt=_DEVICE_KEY_SALT)


def build_admin_storage(settings: Settings, base: AsyncKeyValue) -> AsyncKeyValue:
    """Store for the allow-list, a replacement provider key and last-used times."""
    if not settings.server_secret:
        raise SystemExit("SERVER_SECRET is required to store admin settings")
    return FernetEncryptionWrapper(base, source_material=settings.server_secret, salt=_ADMIN_SALT)
