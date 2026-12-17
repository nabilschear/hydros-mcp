"""Write tools, tested against the fake HYDROS API (no network, no real keys).

The fake follows the HYDROS docs for the three write endpoints. These tests
never reach a real controller.
"""

from __future__ import annotations

import json

import httpx2 as httpx
import pytest
from fastmcp import Client

from hydros_mcp.config import Settings
from hydros_mcp.hydros import HydrosClient, HydrosError
from hydros_mcp.server import instructions_for

from test_server import (
    AWC_KEY, DEVICE, DOSER_KEY, FAKE, FLAG_KEY, FRIEND_DEVICE, GYRE_KEY, LIGHT_A_KEY, LIGHT_B_KEY, METADATA,
    ODD_KEY, OVERRIDES, PROVIDER, RETURN_KEY, TESTER_KEY, calls, handler, make_server, reset_fake, writes,
)


@pytest.fixture(autouse=True)
def fresh_fake():
    reset_fake()
    yield
    reset_fake()


class Session:
    """One server and one HYDROS client across several tool calls."""

    def __init__(self, device: str = DEVICE) -> None:
        self.server = make_server(device)

    async def call(self, name: str, args: dict | None = None):
        async with Client(self.server) as c:
            res = await c.call_tool(name, args or {}, raise_on_error=False)
        return json.loads(res.content[0].text)


async def call(name: str, args: dict | None = None, device: str = DEVICE):
    return await Session(device).call(name, args)


# ------------------------------------------------------------ what can be set

async def test_controls_lists_outputs_ranges_commands_and_modes():
    OVERRIDES[AWC_KEY] = {"name": "AWC", "desired": True, "reported": True}
    out = await call("hydros_controls")
    rows = {r["key"]: r for r in out["outputs"]}
    assert out["modes"] == ["Feeding", "Normal", "Water Change"]
    assert "mode" not in rows
    assert rows[RETURN_KEY]["type"] == "level" and (rows[RETURN_KEY]["min"], rows[RETURN_KEY]["max"]) == (0, 10000)
    assert rows[GYRE_KEY]["reversible"] is True
    assert rows[AWC_KEY]["override"]["desired"] is True
    assert "override" not in rows[RETURN_KEY]
    drain = next(r for r in out["outputs"] if r["name"] == "AWC / drain")
    assert drain["channelOf"] == "AWC"
    assert rows[DOSER_KEY]["commands"] == [{"command": "dose", "label": "Manual Dose",
                                           "value": {"min": 1, "max": 500, "unit": "mL"}}]
    assert "will not change it" in rows[ODD_KEY]["note"]
    assert writes == []


async def test_controls_works_with_a_read_only_key():
    out = await call("hydros_controls", device=FRIEND_DEVICE)
    assert out["count"] == len(METADATA) - 1


# ------------------------------------------------------------------ overrides

async def test_set_level_override_by_name_is_sent_once_and_confirmed():
    out = await call("hydros_set_override", {"output": "return", "value": 5000})
    assert writes == [("PUT", "/api/v1/device/overrides", {RETURN_KEY: 5000}, DEVICE)]
    assert [c[2] for c in calls if c[0] == "PUT"] == [{"receipt": "1"}]
    assert out["confirmedByController"] is True
    assert out["output"] == "Return" and out["key"] == RETURN_KEY and out["requested"] == 5000
    assert out["override"] == {"name": "Return", "desired": 5000, "reported": 5000}
    assert "until it is cleared" in out["note"]


async def test_set_on_off_override_by_key():
    out = await call("hydros_set_override", {"output": AWC_KEY, "value": False})
    assert writes == [("PUT", "/api/v1/device/overrides", {AWC_KEY: False}, DEVICE)]
    assert out["confirmedByController"] is True and OVERRIDES[AWC_KEY]["desired"] is False


async def test_reversible_level_accepts_a_negative_value():
    out = await call("hydros_set_override", {"output": "Left Gyre", "value": -2500})
    assert out["confirmedByController"] is True and OVERRIDES[GYRE_KEY]["desired"] == -2500


async def test_flag_can_be_set():
    await call("hydros_set_override", {"output": "Vacation", "value": True})
    assert writes == [("PUT", "/api/v1/device/overrides", {FLAG_KEY: True}, DEVICE)]


@pytest.mark.parametrize("args, expect", [
    ({"output": "Return", "value": 10001}, "outside the range"),
    ({"output": "Return", "value": -1}, "outside the range"),
    ({"output": "Return", "value": True}, "whole number"),
    ({"output": "AWC", "value": 1}, "true (on) or false (off)"),
    ({"output": "Vacation", "value": False}, "clear the override"),
    ({"output": "Skimmer", "value": True}, "no controllable output called 'Skimmer'"),
    ({"output": "Light", "value": True}, "More than one output is named"),
    ({"output": "mode", "value": True}, "hydros_set_mode"),
    ({"output": "Mode", "value": True}, "hydros_set_mode"),
    ({"output": "Mystery", "value": True}, "doesn't know"),
    ({"output": "", "value": True}, "Say which output"),
    ({"output": f"{AWC_KEY}/../mode", "value": True}, "no controllable output"),
])
async def test_bad_override_requests_are_refused_before_anything_is_sent(args, expect):
    out = await call("hydros_set_override", args)
    assert expect in out["error"]
    assert writes == [] and OVERRIDES == {}


async def test_ambiguous_name_lists_the_keys_and_a_key_still_works():
    out = await call("hydros_set_override", {"output": "Light", "value": True})
    assert LIGHT_A_KEY in out["error"] and LIGHT_B_KEY in out["error"]
    out = await call("hydros_set_override", {"output": LIGHT_B_KEY, "value": True})
    assert out["confirmedByController"] is True and list(OVERRIDES) == [LIGHT_B_KEY]


async def test_clear_override_puts_the_output_back_on_its_schedule():
    s = Session()
    await s.call("hydros_set_override", {"output": "Return", "value": 0})
    out = await s.call("hydros_clear_override", {"output": "Return"})
    assert writes[-1] == ("DELETE", f"/api/v1/device/overrides/{RETURN_KEY}", None, DEVICE)
    assert out["confirmedByController"] is True and "override" not in out
    assert OVERRIDES == {}


@pytest.mark.parametrize("output, expect", [
    ("mode", "hydros_set_mode"), ("Mystery", "doesn't know"), ("Skimmer", "no controllable output"),
])
async def test_clear_refuses_what_is_not_an_override(output, expect):
    out = await call("hydros_clear_override", {"output": output})
    assert expect in out["error"] and writes == []


# ------------------------------------------------------------------- commands

async def test_send_command_uses_the_controllers_own_spelling():
    out = await call("hydros_send_command", {"output": "Alk Tester", "command": "START_KH"})
    assert writes == [("POST", f"/api/v1/device/overrides/{TESTER_KEY}/command", {"command": "start_kh"}, DEVICE)]
    assert out["command"] == "start_kh" and out["confirmedByController"] is True
    assert OVERRIDES == {}


async def test_send_command_with_a_value():
    out = await call("hydros_send_command", {"output": "Doser", "command": "dose", "value": 25})
    assert writes == [("POST", f"/api/v1/device/overrides/{DOSER_KEY}/command",
                       {"command": "dose", "value": 25}, DEVICE)]
    assert out["value"] == 25 and out["confirmedByController"] is True


@pytest.mark.parametrize("args, expect", [
    ({"output": "Alk Tester", "command": "self_destruct"}, "has no command"),
    ({"output": "Alk Tester", "command": "abort", "value": 3}, "takes no value"),
    ({"output": "Doser", "command": "dose"}, "needs a whole-number value"),
    ({"output": "Doser", "command": "dose", "value": 501}, "outside the range"),
    ({"output": "Doser", "command": "dose", "value": 0}, "outside the range"),
    ({"output": "Return", "command": "abort"}, "accepts no commands"),
    ({"output": "mode", "command": "Feeding"}, "hydros_set_mode"),
    ({"output": "Skimmer", "command": "abort"}, "no controllable output"),
])
async def test_bad_commands_are_refused_before_anything_is_sent(args, expect):
    out = await call("hydros_send_command", args)
    assert expect in out["error"] and writes == []


async def test_set_mode():
    out = await call("hydros_set_mode", {"mode": "water change"})
    assert writes == [("POST", "/api/v1/device/overrides/mode/command", {"command": "Water Change"}, DEVICE)]
    assert out["mode"] == "Water Change" and out["confirmedByController"] is True


async def test_unknown_mode_is_refused_and_lists_the_modes():
    out = await call("hydros_set_mode", {"mode": "Party"})
    assert "Feeding" in out["error"] and "Water Change" in out["error"] and writes == []


# ------------------------------------------------------- keys, errors, safety

@pytest.mark.parametrize("tool, args", [
    ("hydros_set_override", {"output": "Return", "value": 0}),
    ("hydros_clear_override", {"output": "Return"}),
    ("hydros_send_command", {"output": "Alk Tester", "command": "abort"}),
    ("hydros_set_mode", {"mode": "Feeding"}),
])
async def test_read_only_key_gets_a_clear_refusal_and_changes_nothing(tool, args):
    out = await call(tool, args, device=FRIEND_DEVICE)
    assert out["status"] == 403
    assert "read-only" in out["error"] and "write access" in out["error"] and "Nothing was changed" in out["error"]
    assert len(writes) == 1 and OVERRIDES == {}


async def test_unconfirmed_override_is_reported_and_not_sent_again():
    FAKE["offline"] = True
    out = await call("hydros_set_override", {"output": "Return", "value": 2000})
    assert out["confirmedByController"] is False and out["controllerConnected"] is False
    assert out["delivery"] == "pending" and "Do not send it again" in out["note"]
    assert len(writes) == 1


async def test_unconfirmed_command_says_it_may_have_been_dropped():
    FAKE["offline"] = True
    out = await call("hydros_set_mode", {"mode": "Feeding"})
    assert out["confirmedByController"] is False and "dropped" in out["note"]
    assert len(writes) == 1


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_a_failed_write_is_never_retried(status):
    FAKE["write_error"] = status
    out = await call("hydros_set_override", {"output": "Return", "value": 2000})
    assert out["status"] == status and "error" in out
    assert len(writes) == 1 and OVERRIDES == {}


async def test_metadata_is_fetched_once_and_reused():
    s = Session()
    await s.call("hydros_set_override", {"output": "Return", "value": 100})
    await s.call("hydros_set_override", {"output": "AWC", "value": True})
    await s.call("hydros_controls")
    assert len([c for c in calls if c[1] == "/api/v1/device/overrides/metadata"]) == 1


async def test_an_unknown_name_refreshes_the_metadata_once():
    s = Session()
    await s.call("hydros_controls")
    out = await s.call("hydros_set_override", {"output": "Skimmer", "value": True})
    assert "error" in out and writes == []
    assert len([c for c in calls if c[1] == "/api/v1/device/overrides/metadata"]) == 2


async def test_live_state_is_read_again_after_a_write():
    s = Session()
    await s.call("hydros_current_state")
    await s.call("hydros_current_state")
    assert len([c for c in calls if c[:2] == ("GET", "/api/v1/device/state")]) == 1
    await s.call("hydros_set_mode", {"mode": "Feeding"})
    await s.call("hydros_current_state")
    assert len([c for c in calls if c[:2] == ("GET", "/api/v1/device/state")]) == 2


async def test_keys_are_escaped_in_the_path_and_only_come_from_metadata():
    odd = "a/b?c#d e"
    seen: list[tuple[str, str]] = []

    def api(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.raw_path.decode()))
        if request.method == "GET":
            return httpx.Response(200, json=[{"key": odd, "name": "Odd", "type": "bool",
                                              "commands": {"go": {}}}])
        return httpx.Response(202, json={})

    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(api))
    await hc.clear_override("Odd")
    await hc.send_command(odd, "go")
    assert seen[1] == ("DELETE", "/api/v1/device/overrides/a%2Fb%3Fc%23d%20e?receipt=1")
    assert seen[2] == ("POST", "/api/v1/device/overrides/a%2Fb%3Fc%23d%20e/command?receipt=1")
    with pytest.raises(HydrosError):
        await hc.clear_override("a/b")
    assert len(seen) == 4 and seen[3][0] == "GET"   # one metadata refresh, no write


async def test_writes_only_go_to_hydros_hosts():
    with pytest.raises(HydrosError):
        HydrosClient(PROVIDER, DEVICE, api_base="https://example.com", transport=httpx.MockTransport(handler))
    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(handler))
    hc._base = "https://example.com"
    with pytest.raises(HydrosError):
        await hc._write("PUT", "/api/v1/device/overrides", {RETURN_KEY: 0})
    assert calls == [] and writes == []


async def test_a_write_with_no_answer_is_reported_as_unknown_and_not_retried():
    attempts = []

    def api(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=METADATA)
        attempts.append(request.method)
        raise httpx.ReadTimeout("no answer", request=request)

    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(api))
    with pytest.raises(HydrosError, match="may or may not have reached the controller"):
        await hc.set_override("Return", 0)
    assert attempts == ["PUT"]


async def test_level_without_a_range_is_left_alone():
    def api(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=[{"key": "k1", "name": "Pump", "type": "level"}])
        raise AssertionError("no write expected")

    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(api))
    with pytest.raises(HydrosError, match="no valid range"):
        await hc.set_override("Pump", 5)


# -------------------------------------------------------------------- setting

def test_write_tools_setting(monkeypatch):
    monkeypatch.delenv("WRITE_TOOLS", raising=False)
    assert Settings.from_env().write_tools is True
    monkeypatch.setenv("WRITE_TOOLS", "off")
    assert Settings.from_env().write_tools is False
    monkeypatch.setenv("WRITE_TOOLS", "on")
    assert Settings.from_env().write_tools is True
    monkeypatch.setenv("WRITE_TOOLS", "maybe")
    with pytest.raises(SystemExit):
        Settings.from_env()


async def test_switched_off_server_has_no_way_to_write():
    server = make_server(write_tools=False)
    async with Client(server) as c:
        names = {t.name for t in await c.list_tools()}
    assert "hydros_controls" in names
    assert not names & {"hydros_set_override", "hydros_clear_override", "hydros_send_command", "hydros_set_mode"}
    assert writes == []


async def test_every_tool_has_a_title_and_a_read_or_change_mark():
    """Directories (Claude's among them) refuse a tool without a title and a
    readOnlyHint or destructiveHint, and clients use the marks to ask first."""
    from hydros_mcp.server import WRITE_TOOL_NAMES

    async with Client(make_server()) as c:
        tools = await c.list_tools()
    assert len(tools) >= 13
    titles = set()
    for t in tools:
        a = t.annotations
        assert t.title and a is not None and a.title == t.title, t.name
        assert len(t.name) <= 64
        titles.add(t.title)
        if t.name in WRITE_TOOL_NAMES:
            assert a.read_only_hint is False and a.destructive_hint is True, t.name
        else:
            assert a.read_only_hint is True and a.destructive_hint is False, t.name
    assert len(titles) == len(tools)


def test_instructions_match_what_the_server_can_do():
    off, on = instructions_for(False), instructions_for(True)
    assert "read-only" in off and "hydros_set_override" not in off
    assert "hydros_set_override" in on and "only when the person asks" in on
