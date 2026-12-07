"""Offline tests against a fake HYDROS API (no network, no real keys)."""

from __future__ import annotations

import json
import time

import httpx2 as httpx
import pytest
from fastmcp import Client

from hydros_mcp import analysis
from hydros_mcp.config import Settings
from hydros_mcp.hydros import HydrosClient, HydrosError
from hydros_mcp.server import create_server

PROVIDER = "hydros_provider_TESTONLY"
NEW_PROVIDER = "hydros_provider_NEW_TESTONLY"
PROVIDERS = {PROVIDER, NEW_PROVIDER}
DEVICE = "device_TESTONLY"
FRIEND_DEVICE = "device_FRIEND_TESTONLY"
DEVICE_NAMES = {DEVICE: "Test Tank", FRIEND_DEVICE: "Friend Tank"}
NOW = int(time.time() * 1000)
MIN = 60_000

STATE = {
    "collectiveStatus": 1,
    "mode": "Normal",
    "version": "Quatro-399",
    "temperatureI": 280,
    "Input": {
        "Temperature 1": {"senseValue": 25.9},
        "Sump Level": {"senseValue": 1, "alert": ""},
        "RODI Reservoir": {"senseValue": 0, "alert": "Level low"},
    },
    "Output": {
        "Return": {"valueState": 7500, "powerI": 275, "override": False, "alert": "", "waiting": False},
        "AWC": {
            "valueState": 0, "override": False, "alert": "Max Off Time has been exceeded", "waiting": False,
            "drainvalueState": 10000, "drainoverride": False, "drainalert": "",
            "fillvalueState": 0, "filloverride": True, "fillalert": "",
        },
    },
    "health": {"abc123": {"wifiState": 4, "temperatureI": 280, "busPower": {"voltageI": 2400, "current": 80},
                          "selfTestRunCount": 3, "selfTestPassCount": 3}},
}

SERIES = {
    "Temperature 1": {"type": "Tmp", "sensorType": "analog",
                      "points": [[NOW - 60 * MIN + i * 10 * MIN, 25.5 + i * 0.1] for i in range(6)]},
    "AWC drain": {"type": "Out", "sensorType": "bool", "points": [
        [NOW - 300 * MIN, 1], [NOW - 290 * MIN, 0],    # 10 min
        [NOW - 200 * MIN, 1], [NOW - 170 * MIN, 0],    # 30 min
        [NOW - 20 * MIN, 1],                           # still on
    ]},
    "Sump Level": {"type": "Lvl", "sensorType": "bool", "points": [
        [NOW - 100 * MIN, 1], [NOW - 99 * MIN, 0], [NOW - 98 * MIN, 1], [NOW - 97 * MIN, 0], [NOW - 50 * MIN, 1],
    ]},
    "Leak": {"type": "Lk", "sensorType": "bool", "points": [[NOW - 9 * 86_400_000, 0]]},
}
EVENTS = {"Events": {"type": "Evt", "sensorType": "event", "points": [
    [NOW - 5 * MIN, 0, "Schedule Day started"],
    [NOW - 3 * MIN, 0, "AWC drain timeout"],
]}}

calls: list[tuple[str, str, dict]] = []


def handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    params = dict(request.url.params)
    auth = request.headers.get("Authorization", "")
    calls.append((request.method, path, params))
    if path == "/api/v1/device/state" and request.method == "GET":
        if auth != "Bearer polltoken-test" or params.get("id") != "sess-1":
            return httpx.Response(401, json={"error": "bad poll token"})
        return httpx.Response(200, json=STATE)
    provider, _, device = auth.partition(":")
    if provider not in PROVIDERS or device not in DEVICE_NAMES:
        return httpx.Response(401, json={"error": "Unauthorized"})
    if path == "/api/v1/device/state/session" and request.method == "POST":
        return httpx.Response(200, json={
            "pollUrl": "https://api.coralvuehydros.com/api/v1/device/state?id=sess-1",
            "streamUrl": "https://state.api.coralvuehydros.com/api/v1/device/state/stream?id=sess-1",
            "pollToken": "polltoken-test", "durationSeconds": 21600, "pollIntervalSeconds": 30,
            "expiresAt": "2099-01-01T00:00:00Z",
        })
    if request.method != "GET":
        return httpx.Response(405, json={"error": "read-only test server"})
    if path == "/api/v1/device":
        return httpx.Response(200, json=[{"deviceId": "abc123", "friendlyName": DEVICE_NAMES[device], "type": "X4"}])
    if path == "/api/v1/device/logs/series":
        res = params.get("resolution", "10m")
        src = EVENTS if res == "events" else SERIES
        return httpx.Response(200, json={"resolution": res, "series": [
            {"name": n, "type": s["type"], "sensorType": s["sensorType"],
             "firstSeen": s["points"][0][0], "lastSeen": s["points"][-1][0]} for n, s in src.items()]})
    if path == "/api/v1/device/logs":
        res = params.get("resolution", "10m")
        src = EVENTS if res == "events" else SERIES
        names = params.get("name")
        chosen = {n: s for n, s in src.items() if not names or n in names.split(",")}
        return httpx.Response(200, json={
            "thingName": "abc123", "start": int(params["start"]), "end": int(params["end"]), "resolution": res,
            "resolutionMs": None if res == "events" else 600_000, "retentionDays": 33,
            "points": sum(len(s["points"]) for s in chosen.values()), "series": chosen})
    if path == "/api/v1/device/overrides":
        return httpx.Response(200, json={"overrides": []})
    return httpx.Response(404, json={"error": "not found"})


def make_server():
    settings = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                        host="127.0.0.1", storage="memory")
    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(handler))
    return create_server(settings, hydros=hc)


async def call_tool(name: str, args: dict | None = None):
    async with Client(make_server()) as c:
        res = await c.call_tool(name, args or {})
        return json.loads(res.content[0].text)


async def test_tools_are_all_read_only():
    async with Client(make_server()) as c:
        tools = await c.list_tools()
    names = {t.name for t in tools}
    assert names == {"hydros_device_info", "hydros_current_state", "hydros_list_series", "hydros_history",
                     "hydros_on_periods", "hydros_sensor_flapping", "hydros_events", "hydros_overrides"}
    for t in tools:
        assert t.annotations.read_only_hint is True


async def test_current_state_summary_and_alerts():
    out = await call_tool("hydros_current_state")
    assert out["summary"]["mode"] == "Normal"
    assert out["outputs"]["Return"]["levelPercent"] == 75.0
    assert out["outputs"]["AWC"]["channels"]["drain"]["levelPercent"] == 100.0
    assert out["outputs"]["AWC"]["channels"]["fill"]["overridden"] is True
    alerts = {a["name"]: a["alert"] for a in out["activeAlerts"]}
    assert alerts["RODI Reservoir"] == "Level low"
    assert "AWC" in alerts
    assert out["health"]["abc123"]["wifi"] == "normal"


async def test_history_stats():
    out = await call_tool("hydros_history", {"names": ["Temperature 1", "Nope"], "hours": 2})
    s = out["series"][0]
    assert s["min"] == 25.5 and s["max"] == 26.0 and s["unit"] == "°C"
    assert out["noDataFor"] == ["Nope"]


async def test_on_periods_measures_awc_drain():
    out = await call_tool("hydros_on_periods", {"names": ["AWC drain"], "days": 1})
    r = out["series"][0]
    assert r["onPeriods"] == 3
    assert r["onDuration"]["shortest"] == "10m 0s"
    assert r["onDuration"]["longest"] == "30m 0s"
    assert r["recentOnPeriods"][-1]["stillOn"] is True


async def test_flapping_ranks_bouncing_sensor_first():
    out = await call_tool("hydros_sensor_flapping", {"days": 2})
    assert out["ranked"][0]["name"] == "Sump Level"
    assert out["ranked"][0]["changesWithin10MinOfPrevious"] == 3


async def test_events_filter():
    out = await call_tool("hydros_events", {"contains": "awc"})
    assert out["count"] == 1 and out["events"][0]["text"] == "AWC drain timeout"


async def test_bad_keys_give_readable_error():
    settings = Settings(provider_key="wrong", device_key="wrong", transport="http", auth_mode="none",
                        host="127.0.0.1", storage="memory")
    hc = HydrosClient("wrong", "wrong", transport=httpx.MockTransport(handler))
    async with Client(create_server(settings, hydros=hc)) as c:
        res = await c.call_tool("hydros_device_info", {})
    out = json.loads(res.content[0].text)
    assert out["status"] == 401 and "rejected the keys" in out["error"]


async def test_client_never_sends_poll_token_off_domain():
    def evil(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/session"):
            return httpx.Response(200, json={"pollUrl": "https://evil.example.com/x", "pollToken": "t",
                                             "expiresAt": "2099-01-01T00:00:00Z"})
        return httpx.Response(200, json={})
    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(evil))
    with pytest.raises(HydrosError):
        await hc.get_state()


async def test_no_write_endpoints_called():
    calls.clear()
    for tool, args in [("hydros_current_state", {}), ("hydros_list_series", {}), ("hydros_events", {}),
                       ("hydros_overrides", {}), ("hydros_on_periods", {"names": ["AWC drain"]})]:
        await call_tool(tool, args)
    methods = {(m, p) for m, p, _ in calls if m != "GET"}
    assert methods <= {("POST", "/api/v1/device/state/session")}


def test_auth_none_refused_on_public_host():
    settings = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                        host="0.0.0.0", storage="memory")
    with pytest.raises(SystemExit):
        create_server(settings)


def test_google_mode_requires_settings():
    settings = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="google",
                        storage="memory", server_secret="x" * 40)
    with pytest.raises(SystemExit):
        create_server(settings)


async def test_google_mode_publishes_oauth_metadata():
    from starlette.testclient import TestClient

    settings = Settings(
        provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="google", storage="memory",
        base_url="https://hydros-mcp-test.a.run.app", google_client_id="test.apps.googleusercontent.com",
        google_client_secret="test-secret", allowed_emails=["owner@example.com"], server_secret="s" * 48,
    )
    app = create_server(settings).http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url="https://hydros-mcp-test.a.run.app") as tc:
        meta = tc.get("/.well-known/oauth-authorization-server")
        assert meta.status_code == 200
        assert meta.json()["issuer"].startswith("https://hydros-mcp-test.a.run.app")
        # Tool calls without a token are refused.
        r = tc.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    headers={"Accept": "application/json, text/event-stream"})
        assert r.status_code == 401
        assert tc.get("/healthz").json() == {"ok": True}


def test_split_point_shapes():
    assert analysis.split_point([1000, 2.5]) == (1000.0, 2.5, None)
    assert analysis.split_point([1000, 0, "msg"]) == (1000.0, 0.0, "msg")
    assert analysis.split_point([1000, "msg"]) == (1000.0, None, "msg")
    assert analysis.split_point({"t": 5, "v": 1}) == (5.0, 1.0, None)


async def test_state_session_is_reused_from_encrypted_store():
    from hydros_mcp.auth import build_storage

    store = build_storage(Settings(provider_key=None, device_key=None, storage="memory", server_secret="k" * 48))
    calls.clear()
    first = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(handler), session_store=store)
    await first.get_state()
    # A new process (Cloud Run cold start) with the same store must not open a second session.
    second = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(handler), session_store=store)
    await second.get_state()
    sessions = [c for c in calls if c[1] == "/api/v1/device/state/session"]
    assert len(sessions) == 1
