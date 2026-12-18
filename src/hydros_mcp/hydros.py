"""Small client for the official HYDROS Public API.

Docs: https://developers.api.coralvuehydros.com/public-api.html

Reading uses GET endpoints plus POST /api/v1/device/state/session, which the
API requires before the live state can be read. That call opens a read-only
reporting session; it changes no outputs or settings.

Writing is limited to the three write endpoints the API documents, and only
through set_override, clear_override and send_command below:

  PUT    /api/v1/device/overrides                 set an output override
  DELETE /api/v1/device/overrides/{key}           clear one override
  POST   /api/v1/device/overrides/{key}/command   one-off command or mode change

HYDROS refuses all three unless the device key was created with write access.
Each write is checked against the controller's own override metadata first
(the output must exist, the value must fit its type and range), is sent once
and is never retried.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlparse

import httpx2 as httpx
from key_value.aio.protocols import AsyncKeyValue

from . import __version__

RESOLUTIONS = ("10m", "2h", "1d", "events")

# Hosts the API may hand back in pollUrl / streamUrl. The poll token is only
# ever sent to these, never to an arbitrary URL in a response.
_TRUSTED_HOST_SUFFIX = ".coralvuehydros.com"
_TRUSTED_HOSTS = {"coralvuehydros.com"}

_SESSION_COLLECTION = "hydros_session"
_SESSION_KEY = "current"

# The reserved key of the operating-mode entry in the override metadata.
MODE_KEY = "mode"
# The API answers 413, with no paging, to a log query that would return more
# than roughly 10,000 points (or 5 MiB). A bigger query is cut into shorter
# time ranges here, each aimed well under that.
_LOG_TARGET_POINTS = 6000
# Most requests one log query may make. The API allows 20 log requests a
# minute per device, shared by every key for that device.
_LOG_MAX_REQUESTS = 12
# A range this short is not cut further.
_LOG_MIN_SPAN_MS = 3_600_000
_LOG_RATE_MEMORY = 64
# How long the override metadata is reused. The API asks callers to keep it
# rather than poll (10 requests/minute per device).
_METADATA_TTL = 300.0
_NO_BODY: Any = object()

# Pacing of reads. CoralVue limits each device (every key for it together):
# history 20 requests a minute, live state 10 a minute, override metadata 10 a
# minute, device details 60 a minute, state sessions 5 an hour. The server
# stays a little under each, so a person's HYDROS app and other keys keep some
# room, and waits a short while for a free slot rather than send a request
# HYDROS would refuse. Kind: (most requests, in this many seconds).
_PACE: dict[str, tuple[int, float]] = {
    "logs": (18, 60.0),
    "state": (8, 60.0),
    "overrides": (8, 60.0),
    "device": (50, 60.0),
    "session": (4, 3600.0),
}
# The longest one request waits for a slot. Past that the tool answers at once
# with how long to wait, and nothing is sent.
_PACE_MAX_WAIT = 20.0
_PACE_WORDS = {
    "logs": "history requests",
    "state": "live state requests",
    "overrides": "requests about outputs and overrides",
    "device": "requests for device details",
    "session": "new live state sessions",
}

# HYDROS's answer to keys it doesn't accept: most often a device key that was
# revoked or deleted in the app. A shared server replaces it with words that
# point the person to their own page (server.DEAD_KEY_MESSAGE).
KEY_REFUSED_MESSAGE = (
    "HYDROS didn't accept the keys: the device key may have been revoked or deleted in the "
    "HYDROS app, or the provider key may be wrong."
)

READ_ONLY_KEY_MESSAGE = (
    "HYDROS refused the change because this device key is read-only. Nothing was changed. "
    "A key's access can't be widened: create a new device key with write access in the HYDROS "
    "app (the menu at the top right, Device Properties, Manage Device Keys), save it on this "
    "server's page in place of the old one, then revoke the old key in the app."
)


_WRITE_REFUSED_HINT = (
    "Nothing was changed. If this device key was created as Read only, it can't make changes: "
    "create a new key with write access in the HYDROS app and save it in place of the old one."
)


_WRITE_UNKNOWN_HINT = (
    "The change may or may not have reached the controller. Check hydros_current_state "
    "before trying again."
)


class HydrosError(Exception):
    """An error returned by the HYDROS API, safe to show to the user."""

    def __init__(self, status: int | None, message: str, detail: str = ""):
        super().__init__(message)
        self.status = status
        self.message = message
        # The API's own error text, when it sent one.
        self.detail = detail


def _trusted(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host in _TRUSTED_HOSTS or host.endswith(_TRUSTED_HOST_SUFFIX))


class Pace:
    """At most `limit` requests in any `window` seconds, for one device key.

    Kept in memory, so it starts empty after a restart; HYDROS's own limit is
    still there behind it. Only reads are paced here. Changes have their own
    per-person limit (`write_guard.py`) and are never made to wait.
    """

    def __init__(
        self,
        limit: int,
        window: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self.limit = max(1, int(limit))
        self.window = float(window)
        self._clock = clock
        self._sleep = sleep
        self._sent: deque[float] = deque()

    def _wait(self) -> float:
        """Seconds until a request may go; 0 when one may go now."""
        now = self._clock()
        while self._sent and now - self._sent[0] >= self.window:
            self._sent.popleft()
        if len(self._sent) < self.limit:
            return 0.0
        return self._sent[0] + self.window - now

    def note(self) -> None:
        """Count a request that goes whatever the pace says (the lookup before a change)."""
        self._wait()
        self._sent.append(self._clock())

    async def take(self, max_wait: float) -> float | None:
        """Take a slot, waiting up to `max_wait` seconds in all for one.

        Returns None once the slot is taken, or the seconds still to wait when
        that is longer than allowed (and then nothing was taken)."""
        waited = 0.0
        while True:
            wait = self._wait()
            if wait <= 0:
                self._sent.append(self._clock())
                return None
            if waited + wait > max_wait:
                return wait
            await self._sleep(wait)
            waited += wait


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
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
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
            headers={"Accept": "application/json", "User-Agent": f"hydros-mcp/{__version__}"},
            follow_redirects=False,
        )
        self._session: dict[str, Any] | None = None
        self._state_cache: tuple[float, dict[str, Any]] | None = None
        self._metadata_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._spellings_cache: tuple[float, dict[str, list[str]]] | None = None
        # Points per millisecond seen for a set of series, to cut the next query for them.
        self._log_rates: dict[tuple[str, tuple[str, ...]], float] = {}
        self._lock = asyncio.Lock()
        # One pace per kind of read, for this device key alone.
        self._paces = {kind: Pace(limit, window, clock, sleep) for kind, (limit, window) in _PACE.items()}

    async def _pace(self, kind: str, max_wait: float = _PACE_MAX_WAIT) -> None:
        """Wait for room under HYDROS's limit for this kind of read, or say how long to wait."""
        wait = await self._paces[kind].take(max_wait)
        if wait is None:
            return
        limit, window = _PACE[kind]
        per = "a minute" if window == 60.0 else "an hour"
        if wait >= 90:
            when = f"about {math.ceil(wait / 60)} minutes"
        else:
            when = f"about {max(1, math.ceil(wait))} seconds"
        raise HydrosError(
            None,
            f"HYDROS allows only so many {_PACE_WORDS[kind]} {per} for one controller, and this server has "
            f"used its share ({limit}), so it didn't ask for more. Try again in {when}. Nothing is wrong "
            "with the controller.",
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ http

    async def _send(
        self,
        method: str,
        url: str,
        *,
        auth: str,
        params: dict[str, Any] | None = None,
        json_body: Any = _NO_BODY,
    ) -> tuple[int, Any]:
        """One request, never retried. Returns (HTTP status, parsed JSON or None)."""
        if not _trusted(url):
            raise HydrosError(None, "Refusing to call a non-HYDROS address")
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        extra: dict[str, Any] = {} if json_body is _NO_BODY else {"json": json_body}
        try:
            # params=None keeps any query string already in the URL (pollUrl carries ?id=...).
            resp = await self._http.request(
                method, url, params=clean or None, headers={"Authorization": auth}, **extra
            )
        except httpx.RequestError as exc:  # network trouble
            raise HydrosError(None, f"Could not reach the HYDROS API: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise HydrosError(resp.status_code, _error_message(resp), _error_detail(resp))
        if not resp.content:
            return resp.status_code, None
        try:
            return resp.status_code, resp.json()
        except ValueError as exc:
            raise HydrosError(resp.status_code, "HYDROS sent a reply that isn't JSON") from exc

    async def _request(self, method: str, url: str, *, auth: str, params: dict[str, Any] | None = None) -> Any:
        _, data = await self._send(method, url, auth=auth, params=params)
        return data

    async def _get(self, path: str, params: dict[str, Any] | None = None, *, pace: str, hold: bool = True) -> Any:
        if hold:
            await self._pace(pace)
        else:
            self._paces[pace].note()
        return await self._request("GET", f"{self._base}{path}", auth=self._auth, params=params)

    # ------------------------------------------------------------- endpoints

    async def get_device(self) -> Any:
        """GET /api/v1/device: the device or collective this key is scoped to."""
        return await self._get("/api/v1/device", pace="device")

    async def list_series(self, resolution: str = "10m", start_ms: int | None = None, end_ms: int | None = None) -> Any:
        """GET /api/v1/device/logs/series"""
        _check_resolution(resolution)
        return await self._get(
            "/api/v1/device/logs/series",
            {"resolution": resolution, "start": start_ms, "end": end_ms},
            pace="logs",
        )

    async def query_logs(
        self,
        start_ms: int,
        end_ms: int,
        resolution: str = "10m",
        names: list[str] | None = None,
    ) -> Any:
        """GET /api/v1/device/logs, in as many requests as the range needs.

        The API rejects a result of more than roughly 10,000 points with 413
        and has no paging, so a range that is too big is cut into shorter ones
        and the answers are joined. How busy the series were is remembered, so
        the next query for the same series is cut right the first time.
        """
        _check_resolution(resolution)
        if end_ms <= start_ms:
            raise HydrosError(None, "end must be after start")
        if end_ms - start_ms > 366 * 86_400_000:
            raise HydrosError(None, "A single query can cover at most 366 days")
        if names and len(names) > 100:
            raise HydrosError(None, "At most 100 series names per query")

        memo = (resolution, tuple(sorted(names or ())))
        rate = self._log_rates.get(memo, 0.0)  # points per millisecond, last time
        todo = _cut([(start_ms, end_ms)], rate)
        pieces: list[dict[str, Any]] = []
        seen_rate = 0.0
        requests = 0
        while todo:
            if requests >= _LOG_MAX_REQUESTS:
                raise HydrosError(413, "That is more log data than this server fetches for one question "
                                       f"({_LOG_MAX_REQUESTS} requests were not enough). Ask for fewer days "
                                       "or fewer series.")
            s, e = todo.pop(0)
            requests += 1
            try:
                data = await self._query_logs_once(s, e, resolution, names)
            except HydrosError as exc:
                if exc.status != 413:
                    raise
                if e - s <= _LOG_MIN_SPAN_MS:
                    raise HydrosError(413, "HYDROS holds too much data for these series to fetch even one "
                                           "hour at a time. Ask for fewer series.", exc.detail) from exc
                if seen_rate:
                    # Busier here than where the rate was measured: halve it.
                    mid = s + (e - s) // 2
                else:
                    # Nothing measured yet: fetch a short first part, then cut the rest by what it shows.
                    mid = s + max(_LOG_MIN_SPAN_MS, (e - s) // 8)
                todo[:0] = [(s, mid), (mid, e)]
                continue
            if not isinstance(data, dict):
                raise HydrosError(None, "Unexpected log data from HYDROS")
            pieces.append(data)
            seen_rate = max(seen_rate, _point_count(data) / (e - s))
            todo = _cut(todo, seen_rate)
        if len(self._log_rates) >= _LOG_RATE_MEMORY and memo not in self._log_rates:
            self._log_rates.pop(next(iter(self._log_rates)))
        self._log_rates[memo] = seen_rate
        return _join_log_pieces(pieces, start_ms, end_ms)

    async def _query_logs_once(self, start_ms: int, end_ms: int, resolution: str, names: list[str] | None) -> Any:
        params: dict[str, Any] = {"start": start_ms, "end": end_ms, "resolution": resolution}
        if names:
            params["name"] = ",".join(names)
        return await self._get("/api/v1/device/logs", params, pace="logs")

    async def series_spellings(self, max_age_seconds: float = _METADATA_TTL) -> dict[str, list[str]]:
        """Every spelling HYDROS has for each series name, keyed by the name in lower case.

        When an input or output is renamed with only its capitals changed, the
        series list keeps the old spelling, new log points are filed under the
        new one, and the log query's name filter matches the exact spelling
        only. So the spellings come from two places: the series list and the
        names in the live state. Either may fail (the controller may be
        offline); what could be read is used. Cached like the metadata.
        """
        now = time.time()
        if self._spellings_cache and now - self._spellings_cache[0] < max_age_seconds:
            return self._spellings_cache[1]
        found: dict[str, list[str]] = {}

        def add(name: Any) -> None:
            if isinstance(name, str) and name:
                known = found.setdefault(name.casefold(), [])
                if name not in known:
                    known.append(name)

        complete = True
        try:
            listing = await self.list_series("10m")
            for row in (listing or {}).get("series") or []:
                add(row.get("name") if isinstance(row, dict) else None)
        except HydrosError:
            complete = False
        try:
            doc = await self.get_state()
            for block in (doc.get("Input"), doc.get("Output")):
                for name in block if isinstance(block, dict) else ():
                    add(name)
        except HydrosError:
            complete = False
        if complete:
            self._spellings_cache = (time.time(), found)
        return found

    async def get_overrides(self) -> Any:
        """GET /api/v1/device/overrides (read only: which outputs are overridden)."""
        return await self._get("/api/v1/device/overrides", pace="overrides")

    async def get_override_metadata(
        self, max_age_seconds: float = _METADATA_TTL, hold: bool = True
    ) -> list[dict[str, Any]]:
        """GET /api/v1/device/overrides/metadata (read only).

        Every output, channel and the operating mode that can be controlled,
        with the values and commands each accepts. Cached, as the API asks.
        `hold=False` is for the lookup before a change: it is counted but never
        made to wait or turned away, so clearing an override is never held up
        by this server's own pacing.
        """
        now = time.time()
        if self._metadata_cache and now - self._metadata_cache[0] < max_age_seconds:
            return self._metadata_cache[1]
        data = await self._get("/api/v1/device/overrides/metadata", pace="overrides", hold=hold)
        if not isinstance(data, list):
            raise HydrosError(None, "Unexpected override metadata from HYDROS")
        # "." and ".." are left out: quoting leaves them alone, and as a path
        # segment they would point a change at another address.
        entries = [e for e in data if isinstance(e, dict) and isinstance(e.get("key"), str)
                   and e["key"] and e["key"] not in (".", "..")]
        self._metadata_cache = (time.time(), entries)
        return entries

    # ---------------------------------------------------------------- writes

    async def find_control(self, ref: str) -> dict[str, Any]:
        """The metadata entry for an output, by its key or its exact name.

        Keys are only ever taken from the controller's metadata, never built
        from what the caller typed. If nothing matches the cached metadata it
        is fetched once more, in case the controller was reconfigured.
        """
        try:
            return match_control(await self.get_override_metadata(hold=False), ref)
        except _NoSuchControl:
            return match_control(await self.get_override_metadata(max_age_seconds=0, hold=False), ref, final=True)

    async def set_override(self, ref: str, value: bool | int) -> dict[str, Any]:
        """PUT /api/v1/device/overrides with one key. Needs a write device key."""
        entry = await self.find_control(ref)
        check_override_value(entry, value)
        result = await self._write("PUT", "/api/v1/device/overrides", {entry["key"]: value})
        return {"entry": entry, **result}

    async def clear_override(self, ref: str) -> dict[str, Any]:
        """DELETE /api/v1/device/overrides/{key}. Needs a write device key."""
        entry = await self.find_control(ref)
        check_clearable(entry)
        result = await self._write("DELETE", f"/api/v1/device/overrides/{_path_key(entry)}")
        return {"entry": entry, **result}

    async def send_command(self, ref: str, command: str, value: int | None = None) -> dict[str, Any]:
        """POST /api/v1/device/overrides/{key}/command. Needs a write device key.

        With the reserved key "mode" the command is a mode name and switches
        the operating mode.
        """
        entry = await self.find_control(ref)
        name = check_command(entry, command, value)
        body: dict[str, Any] = {"command": name}
        if value is not None:
            body["value"] = value
        result = await self._write("POST", f"/api/v1/device/overrides/{_path_key(entry)}/command", body)
        return {"entry": entry, "command": name, **result}

    async def _write(self, method: str, path: str, body: Any = _NO_BODY) -> dict[str, Any]:
        """Send one write and wait (receipt=1, about 5 s) for the controller to confirm.

        Sent exactly once: a write that fails or times out is reported, never
        repeated, so nothing is applied twice.
        """
        try:
            status, data = await self._send(
                method, f"{self._base}{path}", auth=self._auth, params={"receipt": "1"}, json_body=body
            )
        except HydrosError as exc:
            if exc.status == 403:
                said = exc.detail.lower()
                if "read-only" in said or "read only" in said:
                    raise HydrosError(403, READ_ONLY_KEY_MESSAGE, exc.detail) from exc
                raise HydrosError(403, f"{exc.message} {_WRITE_REFUSED_HINT}", exc.detail) from exc
            if isinstance(exc.__cause__, httpx.RequestError):
                # The request left but no answer came back, so the outcome is unknown.
                raise HydrosError(None, f"{exc.message}. {_WRITE_UNKNOWN_HINT}") from exc
            raise
        finally:
            # Whatever happened, the next state read should come from HYDROS.
            self._state_cache = None
        return {"status": status, "body": data if isinstance(data, dict) else {}}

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
            await self._pace("state")
            try:
                doc = await self._request("GET", session["pollUrl"], auth=f"Bearer {session['pollToken']}")
            except HydrosError as exc:
                if exc.status != 401:
                    raise
                # Token rejected: start one fresh session and retry once.
                session = await self._ensure_session(force_new=True)
                await self._pace("state")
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
        # HYDROS allows 5 new sessions an hour, so this one is never waited for.
        await self._pace("session", max_wait=0)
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


class _NoSuchControl(HydrosError):
    pass


def match_control(entries: list[dict[str, Any]], ref: str, final: bool = False) -> dict[str, Any]:
    """Pick the metadata entry whose key, or else whose name, is `ref`."""
    wanted = (ref or "").strip()
    if not wanted:
        raise HydrosError(None, "Say which output: its name or key from hydros_controls")
    for entry in entries:
        if entry["key"] == wanted:
            return entry
    named = [e for e in entries if str(e.get("name") or "").strip().lower() == wanted.lower()]
    if len(named) == 1:
        return named[0]
    if len(named) > 1:
        keys = ", ".join(e["key"] for e in named)
        raise HydrosError(None, f"More than one output is named '{wanted}'. Use its key instead: {keys}")
    names = ", ".join(sorted(str(e.get("name") or e["key"]) for e in entries)[:40])
    error = HydrosError if final else _NoSuchControl
    raise error(None, f"The controller has no controllable output called '{wanted}'. It has: {names or 'none'}")


def _label(entry: dict[str, Any]) -> str:
    return str(entry.get("name") or entry["key"])


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def check_override_value(entry: dict[str, Any], value: Any) -> None:
    """Refuse a value the output's metadata doesn't allow, before anything is sent."""
    kind = entry.get("type")
    name = _label(entry)
    if kind == "mode" or entry["key"] == MODE_KEY:
        raise HydrosError(None, "The operating mode isn't an override. Switch it with hydros_set_mode.")
    if kind == "bool":
        if not isinstance(value, bool):
            raise HydrosError(None, f"'{name}' is an on/off output: the value must be true (on) or false (off)")
    elif kind == "level":
        low, high = entry.get("min"), entry.get("max")
        if not _is_int(low) or not _is_int(high):
            raise HydrosError(None, f"HYDROS gave no valid range for '{name}', so it can't be set from here")
        if not _is_int(value):
            raise HydrosError(None, f"'{name}' takes a whole number from {low} to {high}")
        if not low <= value <= high:
            raise HydrosError(None, f"{value} is outside the range for '{name}' ({low} to {high})")
    elif kind == "flag":
        if value is not True:
            raise HydrosError(
                None, f"'{name}' is a flag: it can only be set (true). To remove it, clear the override."
            )
    else:
        raise HydrosError(None, f"'{name}' has a type this server doesn't know ('{kind}'), so it is left alone")


def check_clearable(entry: dict[str, Any]) -> None:
    kind = entry.get("type")
    if kind == "mode" or entry["key"] == MODE_KEY:
        raise HydrosError(None, "The operating mode isn't an override, so there is nothing to clear. "
                                "Switch it with hydros_set_mode.")
    if kind not in ("bool", "level", "flag"):
        raise HydrosError(None, f"'{_label(entry)}' has a type this server doesn't know ('{kind}'), "
                                "so it is left alone")


def check_command(entry: dict[str, Any], command: str, value: Any) -> str:
    """Refuse a command the output doesn't list, or a value outside its bounds.

    Returns the command name exactly as the controller spells it."""
    name = _label(entry)
    commands = entry.get("commands")
    if not isinstance(commands, dict) or not commands:
        raise HydrosError(None, f"'{name}' accepts no commands")
    wanted = (command or "").strip()
    match = wanted if wanted in commands else next(
        (c for c in commands if isinstance(c, str) and c.lower() == wanted.lower()), None
    )
    if match is None:
        raise HydrosError(None, f"'{name}' has no command '{wanted}'. It accepts: {', '.join(sorted(commands))}")
    spec = commands[match]
    arg = spec.get("arg") if isinstance(spec, dict) else None
    if isinstance(arg, dict):
        low, high = arg.get("min"), arg.get("max")
        if not _is_int(low) or not _is_int(high):
            raise HydrosError(None, f"HYDROS gave no valid range for '{match}' on '{name}', "
                                    "so it can't be sent from here")
        if not _is_int(value):
            raise HydrosError(None, f"'{match}' on '{name}' needs a whole-number value from {low} to {high}")
        if not low <= value <= high:
            raise HydrosError(None, f"{value} is outside the range for '{match}' on '{name}' ({low} to {high})")
    elif value is not None:
        raise HydrosError(None, f"'{match}' on '{name}' takes no value")
    return match


def _path_key(entry: dict[str, Any]) -> str:
    """The entry's key, safe to place in a URL path."""
    return quote(str(entry["key"]), safe="")


def _cut(ranges: list[tuple[int, int]], rate: float) -> list[tuple[int, int]]:
    """Cut time ranges into equal parts that should each hold about _LOG_TARGET_POINTS."""
    if rate <= 0:
        return list(ranges)
    step = max(_LOG_MIN_SPAN_MS, int(_LOG_TARGET_POINTS / rate))
    out: list[tuple[int, int]] = []
    for start, end in ranges:
        parts = max(1, -(-(end - start) // step))
        size = (end - start) / parts
        edges = [start + round(i * size) for i in range(parts)] + [end]
        out.extend((a, b) for a, b in zip(edges, edges[1:]) if b > a)
    return out


def _point_count(data: dict[str, Any]) -> int:
    series = data.get("series")
    if not isinstance(series, dict):
        return 0
    return sum(len(s.get("points") or []) for s in series.values() if isinstance(s, dict))


def _join_log_pieces(pieces: list[dict[str, Any]], start_ms: int, end_ms: int) -> dict[str, Any]:
    """One log answer from several consecutive ones (ranges are [start, end), so nothing repeats)."""
    if len(pieces) == 1:
        return pieces[0]
    joined: dict[str, dict[str, Any]] = {}
    for piece in pieces:
        series = piece.get("series")
        for name, entry in (series.items() if isinstance(series, dict) else ()):
            if not isinstance(entry, dict):
                continue
            if name not in joined:
                joined[name] = {**entry, "points": []}
            joined[name]["points"].extend(entry.get("points") or [])
    head = pieces[0] if pieces else {}
    return {**head, "start": start_ms, "end": end_ms, "series": joined,
            "points": sum(len(s["points"]) for s in joined.values())}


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


def _error_detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict):
            return str(body.get("error") or body.get("message") or "")[:300]
    except Exception:
        pass
    return ""


def _error_message(resp: httpx.Response) -> str:
    detail = _error_detail(resp)
    hints = {
        400: "HYDROS rejected the request as not valid.",
        401: KEY_REFUSED_MESSAGE,
        403: "HYDROS refused this request for this device key.",
        404: "HYDROS has no data for that (for live state: the controller has not reported recently).",
        413: "Too much data for one request; ask for fewer series or a shorter range.",
        429: "HYDROS rate limit reached; wait a minute and try again.",
    }
    base = hints.get(resp.status_code, f"HYDROS API error {resp.status_code}.")
    return f"{base} {detail[:300]}".strip()


def now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)
