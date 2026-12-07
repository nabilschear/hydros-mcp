"""Sign-in for the remote server: Google accounts, limited to an allow-list.

Claude's custom connectors use the MCP OAuth flow. FastMCP's GoogleProvider
acts as the OAuth server Claude talks to and sends you to Google to sign in.
This subclass adds one rule: only the Google accounts on the allow-list (with a
verified address) get in. The list starts as ALLOWED_EMAILS and is edited on
the admin page (see access.py); admins are always on it. Anyone else who finds the URL can start the sign-in
but every tool call is rejected.

OAuth state (client registrations, token mappings) is stored encrypted in
Firestore so it survives Cloud Run scaling to zero.
"""

from __future__ import annotations

import logging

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


def build_base_store(settings: Settings) -> AsyncKeyValue:
    """The raw (unencrypted) store. Always wrap it before use."""
    if settings.storage == "memory":
        return MemoryStore()
    if settings.storage == "firestore":
        from key_value.aio.stores.firestore import FirestoreStore

        return FirestoreStore(database=settings.firestore_database, default_collection="hydros_mcp")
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
