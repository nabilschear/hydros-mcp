"""Small read-only client for the official HYDROS Public API.

Docs: https://developers.api.coralvuehydros.com/public-api.html

Only GET endpoints are called, plus POST /api/v1/device/state/session, which
the API requires before the live state can be read. That call opens a
read-only reporting session; it changes no outputs or settings. Nothing in
this module can call the override, command or mode endpoints.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx2 as httpx
from key_value.aio.protocols import AsyncKeyValue

RESOLUTIONS = ("10m", "2h", "1d", "events")

# Hosts the API may hand back in pollUrl / streamUrl. The poll token is only
# ever sent to these, never to an arbitrary URL in a response.
_TRUSTED_HOST_SUFFIX = ".coralvuehydros.com"
_TRUSTED_HOSTS = {"coralvuehydros.com"}

_SESSION_COLLECTION = "hydros_session"
_SESSION_KEY = "current"


class HydrosError(Exception):
    """An error returned by the HYDROS API, safe to show to the user."""

    def __init__(self, status: int | None, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _trusted(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host in _TRUSTED_HOSTS or host.endswith(_TRUSTED_HOST_SUFFIX))


class HydrosClient:
    def __init__(
        self,
        provider_key: str,
        device_key: str,
        api_base: str = "https://api.coralvuehydros.com",
        session_store: AsyncKeyValue | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 20.0,
        session_key: str = _SESSION_KEY,
    ) -> None:
        if not provider_key or not device_key:
            raise HydrosError(None, "HYDROS_PROVIDER_KEY and HYDROS_DEVICE_KEY must both be set")
        self._auth = f"{provider_key}:{device_key}"
        self._base = api_base.rstrip("/")
        if not _trusted(self._base):
            raise HydrosError(None, "HYDROS_API_BASE must be an https://*.coralvuehydros.com address")
        self._store = session_store
        # Where this device's state session is cached. One per device key, so
        # users on a shared server never pick up each other's sessions.
        self._session_key = session_key
        self._http = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers={"Accept": "application/json", "User-Agent": "hydros-mcp/0.1"},
            follow_redirects=False,
        )
        self._session: dict[str, Any] | None = None
        self._state_cache: tuple[float, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ http

    async def _request(self, method: str, url: str, *, auth: str, params: dict[str, Any] | None = None) -> Any:
        if not _trusted(url):
            raise HydrosError(None, "Refusing to call a non-HYDROS address")
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            # params=None keeps any query string already in the URL (pollUrl carries ?id=...).
            resp = await self._http.request(
                method, url, params=clean or None, headers={"Authorization": auth}
            )
        except httpx.RequestError as exc:  # network trouble
            raise HydrosError(None, f"Could not reach the HYDROS API: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise HydrosError(resp.status_code, _error_message(resp))
        if not resp.content:
            return None
        return resp.json()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self._request("GET", f"{self._base}{path}", auth=self._auth, params=params)

    # ------------------------------------------------------------- endpoints

    async def get_device(self) -> Any:
        """GET /api/v1/device: the device or collective this key is scoped to."""
        return await self._get("/api/v1/device")

    async def list_series(self, resolution: str = "10m", start_ms: int | None = None, end_ms: int | None = None) -> Any:
        """GET /api/v1/device/logs/series"""
        _check_resolution(resolution)
        return await self._get(
            "/api/v1/device/logs/series",
            {"resolution": resolution, "start": start_ms, "end": end_ms},
        )

    async def query_logs(
        self,
        start_ms: int,
        end_ms: int,
        resolution: str = "10m",
        names: list[str] | None = None,
    ) -> Any:
        """GET /api/v1/device/logs"""
        _check_resolution(resolution)
        if end_ms <= start_ms:
            raise HydrosError(None, "end must be after start")
        if end_ms - start_ms > 366 * 86_400_000:
            raise HydrosError(None, "A single query can cover at most 366 days")
        params: dict[str, Any] = {"start": start_ms, "end": end_ms, "resolution": resolution}
        if names:
            if len(names) > 100:
                raise HydrosError(None, "At most 100 series names per query")
            params["name"] = ",".join(names)
        return await self._get("/api/v1/device/logs", params)

    async def get_overrides(self) -> Any:
        """GET /api/v1/device/overrides (read only: which outputs are overridden)."""
        return await self._get("/api/v1/device/overrides")

    async def get_state(self, max_age_seconds: float = 30.0) -> dict[str, Any]:
        """Latest live state document.

        Uses a state session (5 starts/hour/device allowed, each valid 6 hours).
        The session is cached in memory and, when a store is given, in
        Firestore so Cloud Run cold starts reuse it instead of opening a new one.
        """
        async with self._lock:
            now = time.time()
            if self._state_cache and now - self._state_cache[0] < max_age_seconds:
                return self._state_cache[1]
            session = await self._ensure_session()
            try:
                doc = await self._request("GET", session["pollUrl"], auth=f"Bearer {session['pollToken']}")
            except HydrosError as exc:
                if exc.status != 401:
                    raise
                # Token rejected: start one fresh session and retry once.
                session = await self._ensure_session(force_new=True)
                doc = await self._request("GET", session["pollUrl"], auth=f"Bearer {session['pollToken']}")
            if not isinstance(doc, dict):
                raise HydrosError(None, "Unexpected state document from HYDROS")
            self._state_cache = (time.time(), doc)
            return doc

    async def _ensure_session(self, force_new: bool = False) -> dict[str, Any]:
        if not force_new:
            if self._session and _session_valid(self._session):
                return self._session
            if self._store is not None:
                stored = await self._store.get(key=self._session_key, collection=_SESSION_COLLECTION)
                if stored and _session_valid(stored):
                    self._session = stored
                    return stored
        data = await self._request(
            "POST", f"{self._base}/api/v1/device/state/session", auth=self._auth
        )
        if not isinstance(data, dict) or not data.get("pollUrl") or not data.get("pollToken"):
            raise HydrosError(None, "HYDROS did not return a usable state session")
        if not _trusted(str(data["pollUrl"])):
            raise HydrosError(None, "HYDROS returned a poll address outside coralvuehydros.com; not using it")
        session = {
            "pollUrl": str(data["pollUrl"]),
            "pollToken": str(data["pollToken"]),
            "expiresAt": str(data.get("expiresAt") or ""),
            "pollIntervalSeconds": int(data.get("pollIntervalSeconds") or 30),
        }
        self._session = session
        if self._store is not None:
            ttl = max(60, int(_expires_epoch(session) - time.time()))
            await self._store.put(key=self._session_key, value=session, collection=_SESSION_COLLECTION, ttl=ttl)
        return session


def _check_resolution(resolution: str) -> None:
    if resolution not in RESOLUTIONS:
        raise HydrosError(None, f"resolution must be one of {', '.join(RESOLUTIONS)}")


def _expires_epoch(session: dict[str, Any]) -> float:
    raw = session.get("expiresAt") or ""
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time() + 3600


def _session_valid(session: dict[str, Any]) -> bool:
    # Renew 10 minutes early.
    return bool(session.get("pollUrl")) and _expires_epoch(session) - time.time() > 600


def _error_message(resp: httpx.Response) -> str:
    detail = ""
    try:
        body = resp.json()
        if isinstance(body, dict):
            detail = str(body.get("error") or body.get("message") or "")
    except Exception:
        detail = ""
    hints = {
        401: "HYDROS rejected the keys (check the provider key and device key secrets).",
        403: "HYDROS refused this request for this device key.",
        404: "HYDROS has no data for that (for live state: the controller has not reported recently).",
        413: "Too much data for one request; ask for fewer series or a shorter range.",
        429: "HYDROS rate limit reached; wait a minute and try again.",
    }
    base = hints.get(resp.status_code, f"HYDROS API error {resp.status_code}.")
    return f"{base} {detail[:300]}".strip()


def now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)
