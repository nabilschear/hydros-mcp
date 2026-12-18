"""Offline tests against a fake HYDROS API (no network, no real keys)."""

from __future__ import annotations

import json
import time
from urllib.parse import unquote

import httpx2 as httpx
import pytest
from fastmcp import Client

from hydros_mcp import __version__, analysis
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

# What can be controlled, in the shape of GET /api/v1/device/overrides/metadata.
RETURN_KEY = "00000000-0000-4000-8000-000000000001"
AWC_KEY = "00000000-0000-4000-8000-000000000002"
AWC_DRAIN_KEY = "00000000-0000-4000-8000-000000000003"
GYRE_KEY = "00000000-0000-4000-8000-000000000004"
FLAG_KEY = "00000000-0000-4000-8000-000000000005"
TESTER_KEY = "00000000-0000-4000-8000-000000000006"
DOSER_KEY = "00000000-0000-4000-8000-000000000007"
ODD_KEY = "00000000-0000-4000-8000-000000000008"
LIGHT_A_KEY = "00000000-0000-4000-8000-000000000009"
LIGHT_B_KEY = "00000000-0000-4000-8000-00000000000a"
METADATA = [
    {"key": RETURN_KEY, "name": "Return", "type": "level", "min": 0, "max": 10000},
    {"key": AWC_KEY, "name": "AWC", "type": "bool"},
    {"key": AWC_DRAIN_KEY, "name": "AWC / drain", "type": "bool", "parent": AWC_KEY},
    {"key": GYRE_KEY, "name": "Left Gyre", "type": "level", "min": -10000, "max": 10000},
    {"key": FLAG_KEY, "name": "Vacation", "type": "flag"},
    {"key": TESTER_KEY, "name": "Alk Tester", "type": "bool",
     "commands": {"abort": {"label": "Abort Test"}, "start_kh": {"label": "Start KH Test"}}},
    {"key": DOSER_KEY, "name": "Doser", "type": "bool",
     "commands": {"dose": {"label": "Manual Dose", "arg": {"min": 1, "max": 500, "unit": "mL"}}}},
    {"key": ODD_KEY, "name": "Mystery", "type": "widget"},
    {"key": LIGHT_A_KEY, "name": "Light", "type": "bool"},
    {"key": LIGHT_B_KEY, "name": "Light", "type": "bool"},
    {"key": "mode", "name": "Mode", "type": "mode", "commands": {"Feeding": {}, "Normal": {}, "Water Change": {}}},
]
# Only this device key was "created with write access"; the friend's is read-only.
WRITE_DEVICES = {DEVICE}
# The fake controller: overrides in place, whether it is connected, and a forced error for writes.
# max_points is the most points one log query may return before the fake answers 413, as the
# real API does at roughly 10,000; rejected counts those answers. state_down makes the live
# state fail.
OVERRIDES: dict[str, dict] = {}
FAKE = {"offline": False, "write_error": None, "max_points": 10_000, "rejected": 0, "state_down": False}

calls: list[tuple[str, str, dict]] = []
# Every write request that reached the fake API: (method, raw path, JSON body or None, device key).
writes: list[tuple[str, str, object, str]] = []


def reset_fake() -> None:
    calls.clear()
    writes.clear()
    OVERRIDES.clear()
    FAKE.update(offline=False, write_error=None, max_points=10_000, rejected=0, state_down=False)


def _fake_write(request: httpx.Request, device: str) -> httpx.Response:
    """The three write endpoints, as the HYDROS docs describe them."""
    body = json.loads(request.content) if request.content else None
    writes.append((request.method, request.url.raw_path.decode().split("?")[0], body, device))
    if device not in WRITE_DEVICES:
        return httpx.Response(403, json={"error": "Forbidden: this device key is read-only"})
    if FAKE["write_error"]:
        return httpx.Response(FAKE["write_error"], json={"error": "try later"})
    by_key = {e["key"]: e for e in METADATA}
    wants_receipt = request.url.params.get("receipt") == "1"
    connected = not FAKE["offline"]
    applied = wants_receipt and connected

    def receipt() -> dict:
        if not wants_receipt:
            return {}
        r: dict = {"applied": applied, "waitedMs": 120 if applied else 5000, "deviceConnected": connected}
        if not applied:
            r["reason"] = "timeout"
        return {"receipt": r}

    def document() -> httpx.Response:
        return httpx.Response(200 if applied else 202, json={
            "status": "delivered" if connected else "pending", "updatedAt": NOW,
            "overrides": dict(OVERRIDES), **receipt()})

    path = request.url.raw_path.decode().split("?")[0]
    if request.method == "PUT" and path == "/api/v1/device/overrides":
        if not isinstance(body, dict) or "mode" in body or any(k not in by_key for k in body):
            return httpx.Response(400, json={"error": "invalid override"})
        for key, value in body.items():
            if value is None:
                OVERRIDES.pop(key, None)
            else:
                OVERRIDES[key] = {"name": by_key[key]["name"], "desired": value,
                                  "reported": value if connected else None}
        return document()
    rest = path.removeprefix("/api/v1/device/overrides/")
    if request.method == "DELETE" and "/" not in rest:
        key = unquote(rest)
        if key == "mode":
            return httpx.Response(400, json={"error": "mode is not an override"})
        OVERRIDES.pop(key, None)
        return document()
    if request.method == "POST" and rest.endswith("/command") and rest.count("/") == 1:
        entry = by_key.get(unquote(rest.removesuffix("/command")))
        command = (body or {}).get("command")
        if entry is None or command not in (entry.get("commands") or {}):
            return httpx.Response(400, json={"error": "unknown command"})
        out = {"command": command, "published": True, "deviceConnected": connected, **receipt()}
        if "value" in body:
            out["value"] = body["value"]
        return httpx.Response(200 if applied else 202, json=out)
    return httpx.Response(405, json={"error": "no such write endpoint"})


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
        if FAKE["state_down"]:
            return httpx.Response(503, json={"error": "state unavailable"})
        return httpx.Response(200, json={
            "pollUrl": "https://api.coralvuehydros.com/api/v1/device/state?id=sess-1",
            "streamUrl": "https://state.api.coralvuehydros.com/api/v1/device/state/stream?id=sess-1",
            "pollToken": "polltoken-test", "durationSeconds": 21600, "pollIntervalSeconds": 30,
            "expiresAt": "2099-01-01T00:00:00Z",
        })
    if request.method != "GET":
        if path.startswith("/api/v1/device/overrides"):
            return _fake_write(request, device)
        return httpx.Response(405, json={"error": "no such write endpoint"})
    if path == "/api/v1/device":
        return httpx.Response(200, json=[{"deviceId": "abc123", "friendlyName": DEVICE_NAMES[device], "type": "X4"}])
    if path == "/api/v1/device/logs/series":
        # Like the real API, the list has one row for names that differ only in
        # capitals, under the first spelling, and can be narrowed to a time window.
        res = params.get("resolution", "10m")
        src = EVENTS if res == "events" else SERIES
        lo = int(params["start"]) if params.get("start") else None
        hi = int(params["end"]) if params.get("end") else None
        rows: dict[str, dict] = {}
        for n, s in src.items():
            row = rows.setdefault(n.casefold(), {"name": n, "type": s["type"], "sensorType": s["sensorType"],
                                                 "firstSeen": s["points"][0][0], "lastSeen": s["points"][-1][0]})
            row["firstSeen"] = min(row["firstSeen"], s["points"][0][0])
            row["lastSeen"] = max(row["lastSeen"], s["points"][-1][0])
        listed = [r for r in rows.values()
                  if (lo is None or r["lastSeen"] >= lo) and (hi is None or r["firstSeen"] < hi)]
        return httpx.Response(200, json={"resolution": res, "series": listed})
    if path == "/api/v1/device/logs":
        res = params.get("resolution", "10m")
        src = EVENTS if res == "events" else SERIES
        # Like the real API: names match the exact spelling, start is inclusive
        # and end exclusive, a series with nothing in the range is left out, and
        # too many points is a 413 with nothing returned.
        names = params.get("name")
        lo, hi = int(params["start"]), int(params["end"])
        chosen = {}
        for n, s in src.items():
            if names and n not in names.split(","):
                continue
            points = [pt for pt in s["points"] if lo <= pt[0] < hi]
            if points:
                chosen[n] = {**s, "points": points}
        total = sum(len(s["points"]) for s in chosen.values())
        if total > FAKE["max_points"]:
            FAKE["rejected"] += 1
            return httpx.Response(413, json={"error": "Too much data: narrow the time range or request fewer series"})
        return httpx.Response(200, json={
            "thingName": "abc123", "start": lo, "end": hi, "resolution": res,
            "resolutionMs": None if res == "events" else 600_000, "retentionDays": 33,
            "points": total, "series": chosen})
    if path == "/api/v1/device/overrides":
        return httpx.Response(200, json={"status": "delivered", "updatedAt": NOW, "overrides": dict(OVERRIDES)})
    if path == "/api/v1/device/overrides/metadata":
        return httpx.Response(200, json=METADATA)
    return httpx.Response(404, json={"error": "not found"})


def make_server(device: str = DEVICE, **over):
    settings = Settings(provider_key=PROVIDER, device_key=device, transport="http", auth_mode="none",
                        host="127.0.0.1", storage="memory", **over)
    hc = HydrosClient(PROVIDER, device, transport=httpx.MockTransport(handler))
    return create_server(settings, hydros=hc)


async def call_tool(name: str, args: dict | None = None):
    async with Client(make_server()) as c:
        res = await c.call_tool(name, args or {}, raise_on_error=False)
        return json.loads(res.content[0].text)


READ_TOOLS = {"hydros_device_info", "hydros_current_state", "hydros_list_series", "hydros_history",
              "hydros_on_periods", "hydros_sensor_flapping", "hydros_events", "hydros_overrides",
              "hydros_controls"}
WRITE_TOOLS = {"hydros_set_override", "hydros_clear_override", "hydros_send_command", "hydros_set_mode"}


async def test_read_tools_are_marked_read_only_and_write_tools_are_not():
    async with Client(make_server()) as c:
        tools = await c.list_tools()
    assert {t.name for t in tools} == READ_TOOLS | WRITE_TOOLS
    for t in tools:
        if t.name in READ_TOOLS:
            assert t.annotations.read_only_hint is True
        else:
            assert t.annotations.read_only_hint is False
            assert t.annotations.destructive_hint is True


async def test_write_tools_off_leaves_only_read_only_tools():
    async with Client(make_server(write_tools=False)) as c:
        tools = await c.list_tools()
    assert {t.name for t in tools} == READ_TOOLS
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
        res = await c.call_tool("hydros_device_info", {}, raise_on_error=False)
    out = json.loads(res.content[0].text)
    assert res.is_error is True
    assert out["status"] == 401 and "didn't accept the keys" in out["error"]
    assert res.structured_content == out


async def test_a_good_answer_is_not_marked_as_an_error():
    async with Client(make_server()) as c:
        res = await c.call_tool("hydros_device_info", {})
    assert res.is_error is False


async def test_times_with_no_offset_are_read_in_the_display_zone():
    """A time the AI assistant gives with no offset means the same as the times the
    tools return, which are in DISPLAY_TZ."""
    from hydros_mcp.server import _parse_iso
    from zoneinfo import ZoneInfo

    la = ZoneInfo("America/Los_Angeles")
    assert _parse_iso("2026-12-01T08:00", la) == _parse_iso("2026-12-01T16:00Z")
    assert _parse_iso("2026-12-01T08:00-05:00", la) == _parse_iso("2026-12-01T13:00Z")
    assert _parse_iso("2026-12-01T08:00") == _parse_iso("2026-12-01T08:00+00:00")
    with pytest.raises(HydrosError, match="with an offset"):
        _parse_iso("last tuesday")


async def test_history_window_uses_the_display_zone():
    async with Client(make_server(display_tz="America/Los_Angeles")) as c:
        res = await c.call_tool("hydros_history", {"names": ["Temperature 1"], "start": "2026-12-01T08:00",
                                                   "end": "2026-12-01T10:00"}, raise_on_error=False)
    out = json.loads(res.content[0].text)
    assert out["window"] == {"start": "2026-12-01T08:00:00-08:00", "end": "2026-12-01T10:00:00-08:00"}


async def test_instructions_name_the_units_and_the_zone():
    from hydros_mcp.server import instructions_for

    text = instructions_for(True, "America/Los_Angeles")
    assert "Answer in the units the person uses" in text
    assert "server's zone (America/Los_Angeles)" in text
    assert "setup page" not in text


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
    """The read tools never reach a write endpoint, whatever key they run with."""
    reset_fake()
    for tool, args in [("hydros_device_info", {}), ("hydros_current_state", {}), ("hydros_list_series", {}),
                       ("hydros_history", {"names": ["Temperature 1"]}), ("hydros_sensor_flapping", {}),
                       ("hydros_events", {}), ("hydros_overrides", {}), ("hydros_controls", {}),
                       ("hydros_on_periods", {"names": ["AWC drain"]})]:
        await call_tool(tool, args)
    methods = {(m, p) for m, p, _ in calls if m != "GET"}
    assert methods <= {("POST", "/api/v1/device/state/session")}
    assert writes == []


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
        assert meta.json()["issuer"].rstrip("/") == "https://hydros-mcp-test.a.run.app"
        # Tool calls without a token are refused.
        r = tc.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    headers={"Accept": "application/json, text/event-stream"})
        assert r.status_code == 401
        # /health is the one Cloud Run lets through; /healthz still answers locally.
        assert tc.get("/health").json() == {"ok": True, "version": __version__}
        assert tc.get("/healthz").json() == {"ok": True, "version": __version__}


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


# ------------------------------------------------------- Firestore record names

class FakeFirestore:
    """Just enough of Firestore's client to store documents, refusing the same names it does."""

    def __init__(self):
        self.docs: dict[tuple[str, str], dict] = {}

    @staticmethod
    def check(name: str) -> str:
        bad = (name == "" or "/" in name or name in (".", "..") or len(name.encode()) > 1500
               or (name.startswith("__") and name.endswith("__") and len(name) >= 4))
        if bad:
            raise ValueError(f"Firestore would refuse this name: {name[:60]!r}")
        return name

    def collection(self, name: str):
        fake, coll = self, self.check(name)

        class Collection:
            def document(self, doc_id: str):
                key = (coll, fake.check(doc_id))

                class Snapshot:
                    exists = key in fake.docs
                    id = doc_id

                    def to_dict(self):
                        return fake.docs.get(key)

                class Document:
                    async def get(self):
                        return Snapshot()

                    async def set(self, item):
                        fake.docs[key] = dict(item)

                    async def delete(self):
                        fake.docs.pop(key, None)

                return Document()

        return Collection()


CLAUDE_CLIENT_ID = "https://claude.ai/oauth/mcp-oauth-client-metadata"


# The fake stands in for Google's client class, which the store library notes with a warning.
fake_client = pytest.mark.filterwarnings("ignore:Method key_value")


@fake_client
async def test_web_address_client_id_is_stored_in_firestore():
    # Claude's published identity is a web address. Used as a Firestore record
    # name as it is, its slashes made the sign-in page fail.
    from hydros_mcp.auth import build_storage, firestore_store

    fake = FakeFirestore()
    st = Settings(provider_key=None, device_key=None, storage="firestore", server_secret="k" * 48)
    store = build_storage(st, firestore_store(client=fake))
    clients = "mcp-oauth-proxy-clients"
    assert await store.get(key=CLAUDE_CLIENT_ID, collection=clients) is None
    await store.put(key=CLAUDE_CLIENT_ID, value={"client_id": CLAUDE_CLIENT_ID}, collection=clients)
    assert (await store.get(key=CLAUDE_CLIENT_ID, collection=clients)) == {"client_id": CLAUDE_CLIENT_ID}
    # Stored under a hashed name, encrypted, with the address nowhere in the record's name.
    [(coll, doc_id)] = fake.docs
    assert coll == clients and doc_id.startswith("sha256~") and "claude.ai" not in doc_id
    assert CLAUDE_CLIENT_ID not in str(fake.docs)
    # A different address gets a different record.
    other = CLAUDE_CLIENT_ID + "/v2"
    await store.put(key=other, value={"client_id": other}, collection=clients)
    assert len(fake.docs) == 2
    assert await store.delete(key=CLAUDE_CLIENT_ID, collection=clients)
    assert await store.get(key=CLAUDE_CLIENT_ID, collection=clients) is None
    assert (await store.get(key=other, collection=clients)) == {"client_id": other}


@fake_client
async def test_ordinary_record_names_are_unchanged_in_firestore():
    # Records written before names were made safe must still be found.
    from hydros_mcp.auth import firestore_store

    fake = FakeFirestore()
    store = firestore_store(client=fake)
    for key in ("allowlist", "provider_key", "current", "k-0123abcd", "S_looks-reserved", "H_too",
                "9b2f6c1e-1111-4222-8333-444455556666"):
        await store.put(key=key, value={"v": key}, collection="hydros_admin")
        assert ("hydros_admin", key) in fake.docs


def test_every_name_becomes_one_firestore_accepts():
    from hydros_mcp.auth import firestore_id

    awkward = ["", ".", "..", "__name__", "a/b", "/", CLAUDE_CLIENT_ID, "x" * 1501, "é" * 800,
               "sha256~" + "0" * 64, "line\nbreak", "\ud800"]
    made = [firestore_id(v) for v in awkward]
    for doc_id in made:
        assert doc_id.startswith("sha256~") and len(doc_id) == 71
        FakeFirestore.check(doc_id)
    assert len(set(made)) == len(awkward)
    # Making a safe name safe again changes it, so a hashed name can't be claimed by another key.
    assert firestore_id(made[0]) != made[0]
