"""HYDROS MCP server: read-only tools over the official HYDROS Public API.

Run modes (set with environment variables, see README):
  * Cloud Run / remote:  MCP_TRANSPORT=http, AUTH_MODE=google (default)
  * Local test:          MCP_TRANSPORT=http, AUTH_MODE=none, HOST=127.0.0.1
  * Local desktop app:   MCP_TRANSPORT=stdio
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

import httpx2 as httpx
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_access_token
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import analysis
from .access import AccessList, ProviderKeyStore, UsageLog
from .admin_page import add_admin_routes
from .auth import build_admin_storage, build_auth, build_base_store, build_device_key_storage, build_storage
from .config import Settings
from .hydros import HydrosClient, HydrosError, now_ms
from .public_pages import add_public_routes
from .setup_page import add_setup_routes
from .tenants import DeviceKeyStore, Tenants

log = logging.getLogger("hydros_mcp")

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}

INSTRUCTIONS = """\
Read-only access to the signed-in person's own CoralVue HYDROS reef aquarium
controller (or collective). Nothing here can change outputs, modes or settings.
If a tool says no device key is saved, the person adds one on the server's setup
page (the error gives the address); never ask for a key in chat.

Good starting points:
- hydros_current_state: live readings, output levels and alerts right now.
- hydros_list_series: names of every logged sensor/output, with when each last reported.
- hydros_history: values over time for chosen series (temperature, pH, salinity, levels...).
- hydros_on_periods: how long an output or switch stayed on each time (e.g. auto water
  change drain/fill, ATO pump, a water level sensor), to spot slow or stuck cycles.
- hydros_sensor_flapping: which on/off sensors (float or optical level sensors) bounce,
  which have gone quiet, ranked.
- hydros_events: the controller's event log (schedule changes, alerts and similar).
Units: temperature °C, salinity PSU, ORP mV, flow L/h. Output levels are percent.
"""


def _window(hours: float | None, days: float | None, start: str | None, end: str | None,
            default_hours: float) -> tuple[int, int]:
    """Resolve a time window to epoch ms. ISO times win over relative ones."""
    end_ms = _parse_iso(end) if end else now_ms()
    if start:
        start_ms = _parse_iso(start)
    else:
        span_h = hours if hours is not None else (days * 24 if days is not None else default_hours)
        start_ms = end_ms - int(span_h * 3_600_000)
    if end_ms <= start_ms:
        raise HydrosError(None, "The end of the window must be after its start")
    return start_ms, end_ms


def _parse_iso(value: str) -> int:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HydrosError(None, f"Could not read the time '{value}'; use ISO format like 2026-12-01T08:00") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _pick_resolution(span_ms: int) -> str:
    days = span_ms / 86_400_000
    if days <= 7:
        return "10m"
    if days <= 60:
        return "2h"
    return "1d"


def caller_email() -> str | None:
    """Verified email of the signed-in caller, or None when there is no sign-in."""
    token = get_access_token()
    if token is None:
        return None
    return str((token.claims or {}).get("email") or "").strip().lower() or None


def create_server(
    settings: Settings | None = None,
    hydros: HydrosClient | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastMCP:
    """Build the server. `hydros` pins one client (tests); `transport` fakes HTTP (tests)."""
    settings = settings or Settings.from_env()
    tz = settings.display_tz

    storage = None
    auth = None
    keys = None
    access = None
    provider = None
    usage = None
    signed_in = settings.transport == "http" and settings.auth_mode == "google"
    if signed_in:
        base = build_base_store(settings)
        storage = build_storage(settings, base)
        keys = DeviceKeyStore(build_device_key_storage(settings, base), settings.server_secret or "")
        admin_store = build_admin_storage(settings, base)
        access = AccessList(admin_store, settings.allowed_emails, settings.admins)
        provider = ProviderKeyStore(admin_store, settings.provider_key)
        usage = UsageLog(admin_store, keys.user_id)
        auth = build_auth(settings, storage, access)
    elif settings.auth_mode not in ("google", "none"):
        raise SystemExit("AUTH_MODE must be 'google' or 'none'")
    elif settings.transport == "http" and settings.auth_mode == "none" and settings.host not in ("127.0.0.1", "localhost"):
        raise SystemExit("AUTH_MODE=none is only allowed with HOST=127.0.0.1 (local testing).")

    tenants = Tenants(settings, keys, storage, transport=transport, provider=provider, usage=usage)

    async def client() -> HydrosClient:
        if hydros is not None:
            return hydros
        if not signed_in:
            return await tenants.client_for(None)
        email = caller_email()
        if not email:
            raise HydrosError(401, "No signed-in account on this request.")
        await tenants.usage.touch(email)
        return await tenants.client_for(email)

    mcp = FastMCP("HYDROS reef controller (read-only)", instructions=INSTRUCTIONS, auth=auth)
    if signed_in:
        add_setup_routes(mcp, tenants, access, transport=transport)
        add_admin_routes(mcp, tenants, access)
        add_public_routes(mcp, settings)

    async def call(fn, *args, **kwargs) -> Any:
        try:
            return await fn(*args, **kwargs)
        except HydrosError as exc:
            return {"error": exc.message, "status": exc.status}

    # ------------------------------------------------------------- tools

    @mcp.tool(annotations=READ_ONLY)
    async def hydros_device_info() -> Any:
        """The controller (or collective) this server reads: name, model, and for a
        collective each member unit with whether it is online and when it was last online."""

        async def run():
            data = await (await client()).get_device()
            return data

        return await call(run)

    @mcp.tool(annotations=READ_ONLY)
    async def hydros_current_state(
        section: Annotated[
            Literal["all", "summary", "inputs", "outputs", "health", "alerts"],
            Field(description="Which part to return. 'alerts' lists only active alerts."),
        ] = "all",
        include_raw: Annotated[bool, Field(description="Also return the raw state document")] = False,
    ) -> Any:
        """Live state: operating mode, every input reading (probes, level sensors, floats),
        every output level as percent with overrides/alerts (multi-channel outputs such as
        auto water change show drain/fill channels), and per-unit health (WiFi, bus power).
        The snapshot can be up to ~20 minutes old if the controller stopped reporting."""

        async def run():
            doc = await (await client()).get_state()
            if section == "alerts":
                result: dict[str, Any] = {"alerts": analysis.find_alerts(doc)}
            else:
                result = analysis.summarize_state(doc, tz, section)
                result["activeAlerts"] = analysis.find_alerts(doc)
            result["fetchedAt"] = analysis.fmt_ts(now_ms(), tz)
            if include_raw:
                result["raw"] = doc
            return result

        return await call(run)

    @mcp.tool(annotations=READ_ONLY)
    async def hydros_list_series(
        resolution: Annotated[
            Literal["10m", "2h", "1d", "events"],
            Field(description="10m = frequent data and on/off changes; events = event log"),
        ] = "10m",
        active_within_days: Annotated[
            float | None, Field(description="Only series with activity in the last N days; omit for all")
        ] = None,
    ) -> Any:
        """Every logged series (sensor, output or input) with its type, unit and when it was
        first and last seen. Use the names with hydros_history and hydros_on_periods. A series
        whose 'lastSeen' is old has stopped reporting."""

        async def run():
            start = now_ms() - int(active_within_days * 86_400_000) if active_within_days else None
            data = await (await client()).list_series(resolution, start_ms=start)
            series = (data or {}).get("series") or []
            rows = []
            for s in sorted(series, key=lambda x: (str(x.get("sensorType")), str(x.get("name")))):
                rows.append({
                    "name": s.get("name"),
                    "type": s.get("type"),
                    "unit": analysis.UNITS.get(str(s.get("type"))),
                    "sensorType": s.get("sensorType"),
                    "firstSeen": analysis.fmt_ts(s.get("firstSeen"), tz),
                    "lastSeen": analysis.fmt_ts(s.get("lastSeen"), tz),
                })
            return {"resolution": resolution, "count": len(rows), "series": rows}

        return await call(run)

    @mcp.tool(annotations=READ_ONLY)
    async def hydros_history(
        names: Annotated[list[str], Field(description="Series names from hydros_list_series (1-20)")],
        hours: Annotated[float | None, Field(description="Look back this many hours")] = None,
        days: Annotated[float | None, Field(description="Look back this many days (used if hours not given)")] = None,
        start: Annotated[str | None, Field(description="ISO start time; overrides hours/days")] = None,
        end: Annotated[str | None, Field(description="ISO end time; default now")] = None,
        resolution: Annotated[
            Literal["auto", "10m", "2h", "1d"],
            Field(description="auto picks 10m up to 7 days, 2h up to 60 days, else 1d"),
        ] = "auto",
        max_points_per_series: Annotated[int, Field(ge=5, le=500)] = 60,
    ) -> Any:
        """Values over time for chosen series, with min/max/mean, latest value, gaps in
        reporting, and an evenly thinned list of points. Retention: 10m data 33 days,
        2h data 93 days, 1d data 365 days. Default window: last 24 hours."""

        async def run():
            if not names or len(names) > 20:
                raise HydrosError(None, "Give between 1 and 20 series names")
            s, e = _window(hours, days, start, end, default_hours=24)
            res = _pick_resolution(e - s) if resolution == "auto" else resolution
            data = await (await client()).query_logs(s, e, res, names)
            interval = (data or {}).get("resolutionMs")
            found = (data or {}).get("series") or {}
            result = {
                "window": {"start": analysis.fmt_ts(s, tz), "end": analysis.fmt_ts(e, tz)},
                "resolution": res,
                "retentionDays": (data or {}).get("retentionDays"),
                "series": [
                    analysis.summarize_series(n, found[n], tz, max_points_per_series, interval)
                    for n in names if n in found
                ],
            }
            missing = [n for n in names if n not in found]
            if missing:
                result["noDataFor"] = missing
            return result

        return await call(run)

    @mcp.tool(annotations=READ_ONLY)
    async def hydros_on_periods(
        names: Annotated[list[str], Field(description="Output or on/off input series names (1-10)")],
        days: Annotated[float, Field(gt=0, le=33, description="Look back this many days (max 33)")] = 7,
        max_periods: Annotated[int, Field(ge=1, le=200)] = 40,
    ) -> Any:
        """For outputs and on/off inputs: each period it was on, with start, end and duration,
        plus shortest/longest/average/median on-time. Use it to see how long auto water change
        drain and fill steps, ATO top-offs or a pump actually ran, and whether they are getting
        longer. Multi-channel outputs may log each channel as its own series; check
        hydros_list_series for the names."""

        async def run():
            if not names or len(names) > 10:
                raise HydrosError(None, "Give between 1 and 10 series names")
            e = now_ms()
            s = e - int(days * 86_400_000)
            data = await (await client()).query_logs(s, e, "10m", names)
            found = (data or {}).get("series") or {}
            reports = [
                analysis.run_report(n, found[n], e, tz, max_runs=max_periods)
                for n in names if n in found
            ]
            result: dict[str, Any] = {
                "window": {"start": analysis.fmt_ts(s, tz), "end": analysis.fmt_ts(e, tz)},
                "series": reports,
                "note": "On means a value above 0 (outputs report 0-100%, switches 0/1).",
            }
            missing = [n for n in names if n not in found]
            if missing:
                result["noDataFor"] = missing
            return result

        return await call(run)

    @mcp.tool(annotations=READ_ONLY)
    async def hydros_sensor_flapping(
        days: Annotated[float, Field(gt=0, le=33)] = 7,
        quiet_after_hours: Annotated[
            float, Field(gt=0, description="Flag on/off inputs with no change for this long")
        ] = 72,
    ) -> Any:
        """Ranks every on/off series (float switches, optical water level sensors, leak
        sensors and also outputs) by how often it changed and how many changes came within
        10 minutes of the previous one. Bouncing level sensors rank high; sensors that have
        not changed in a long time are listed as quiet (possibly stuck or simply stable)."""

        async def run():
            e = now_ms()
            s = e - int(days * 86_400_000)
            hc = await client()
            listing = await hc.list_series("10m", start_ms=s)
            onoff = [x.get("name") for x in (listing or {}).get("series") or []
                     if x.get("sensorType") in ("bool", "enum") and x.get("name")]
            if not onoff:
                return {"note": "No on/off series found in this window."}
            results = []
            for i in range(0, len(onoff), 100):
                data = await hc.query_logs(s, e, "10m", onoff[i:i + 100])
                for name, series in ((data or {}).get("series") or {}).items():
                    score = analysis.flapping_score(series)
                    last = score.pop("lastChange")
                    score["name"] = name
                    score["lastChange"] = analysis.fmt_ts(last, tz)
                    score["hoursSinceLastChange"] = round((e - last) / 3_600_000, 1) if last else None
                    results.append(score)
            results.sort(key=lambda r: (r["changesWithin10MinOfPrevious"], r["changes"]), reverse=True)
            quiet = [r["name"] for r in results
                     if r["hoursSinceLastChange"] is None or r["hoursSinceLastChange"] > quiet_after_hours]
            seen = {r["name"] for r in results}
            return {
                "window": {"start": analysis.fmt_ts(s, tz), "end": analysis.fmt_ts(e, tz)},
                "ranked": results,
                "quiet": quiet + [n for n in onoff if n not in seen],
            }

        return await call(run)

    @mcp.tool(annotations=READ_ONLY)
    async def hydros_events(
        days: Annotated[float, Field(gt=0, le=93)] = 3,
        contains: Annotated[str | None, Field(description="Only events whose text contains this (case-insensitive)")] = None,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
    ) -> Any:
        """The controller's event log (kept 93 days): schedule changes, alerts and similar
        messages, newest first."""

        async def run():
            e = now_ms()
            s = e - int(days * 86_400_000)
            data = await (await client()).query_logs(s, e, "events")
            rows = []
            for name, series in ((data or {}).get("series") or {}).items():
                for p in series.get("points") or []:
                    ts, val, text = analysis.split_point(p)
                    if ts is None:
                        continue
                    if contains and contains.lower() not in f"{name} {text or ''}".lower():
                        continue
                    rows.append({"time_ms": ts, "series": name, "text": text, "value": analysis._clean(val)})
            rows.sort(key=lambda r: r["time_ms"], reverse=True)
            for r in rows:
                r["time"] = analysis.fmt_ts(r.pop("time_ms"), tz)
                if r["value"] is None:
                    r.pop("value")
            return {"count": len(rows), "events": rows[:limit]}

        return await call(run)

    @mcp.tool(annotations=READ_ONLY)
    async def hydros_overrides() -> Any:
        """Which outputs currently have a manual override in place (read only)."""
        async def run():
            return await (await client()).get_overrides()

        return await call(run)

    # ------------------------------------------------------- health check

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True})

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = Settings.from_env()
    mcp = create_server(settings)
    if settings.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport="http", host=settings.host, port=settings.port, path="/mcp", stateless_http=True)


if __name__ == "__main__":
    main()
