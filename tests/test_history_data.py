"""History tools against what a real controller does that the API reference doesn't say.

Found by running the read tools on a real controller: a week of on/off data is
more than one request may return (413); inputs log their unchanged value about
hourly, so a point is not a change; a renamed input keeps its old spelling in
the series list while new points go under the new one; and the event log holds
schedule steps, not alerts. All data here is made up.
"""

from __future__ import annotations

import httpx2 as httpx
import pytest
from fastmcp import Client

import test_server
from hydros_mcp import analysis
from hydros_mcp.hydros import HydrosClient, HydrosError
from hydros_mcp.server import instructions_for
from test_server import DEVICE, FAKE, MIN, PROVIDER, call_tool, calls, handler, make_server, reset_fake

HOUR = 60 * MIN
DAY = 24 * HOUR
NOW = test_server.NOW


@pytest.fixture(autouse=True)
def fresh_fake():
    reset_fake()
    yield
    reset_fake()


def hourly(value: float, hours: int, offset: int = 7 * MIN) -> list[list]:
    """An input repeating the same value every hour for the last `hours` hours (API style: empty text)."""
    return [[NOW - h * HOUR + offset, value, ""] for h in range(hours, 0, -1)]


def log_requests() -> list[dict]:
    return [params for method, path, params in calls if path == "/api/v1/device/logs"]


# ------------------------------------------------------- too much for one request

def busy_week() -> dict:
    """Sixty inputs repeating hourly for 8 days, and one float that bounces every 20 minutes.

    A week of it is 10,584 points: more than the 10,000 one request may return.
    """
    series = {f"Float {i}": {"type": "Lvl", "sensorType": "bool", "points": hourly(0, 8 * 24)} for i in range(60)}
    series["Bouncing Float"] = {"type": "Lvl", "sensorType": "bool", "points": [
        [NOW - 8 * DAY + 7 * MIN + i * 20 * MIN, i % 2, ""] for i in range(8 * 72)]}
    return series


async def test_query_too_big_for_one_request_is_cut_up_and_joined(monkeypatch):
    series = busy_week()
    monkeypatch.setattr(test_server, "SERIES", series)
    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(handler))
    start, end = NOW - 7 * DAY, NOW
    data = await hc.query_logs(start, end, "10m")

    assert FAKE["rejected"] == 1                      # the one request that was too big
    assert 3 <= len(log_requests()) <= 6
    assert data["start"] == start and data["end"] == end
    for name, s in series.items():
        expected = [p for p in s["points"] if start <= p[0] < end]
        assert data["series"][name]["points"] == expected, name   # nothing lost, repeated or out of order
    assert data["points"] == sum(len(s["points"]) for s in data["series"].values())
    # The ranges asked for meet end to start and cover the whole window.
    served = sorted((int(p["start"]), int(p["end"])) for p in log_requests()[1:])
    assert served[0][0] == start and served[-1][1] == end
    assert all(a[1] == b[0] for a, b in zip(served, served[1:]))

    # The same question again is cut right the first time: no request is turned down.
    calls.clear()
    FAKE["rejected"] = 0
    again = await hc.query_logs(start, end, "10m")
    assert FAKE["rejected"] == 0 and len(log_requests()) == 2
    assert again["points"] == data["points"]


async def test_small_query_is_still_one_request():
    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(handler))
    data = await hc.query_logs(NOW - DAY, NOW + MIN, "10m", ["Temperature 1"])
    assert len(log_requests()) == 1
    assert len(data["series"]["Temperature 1"]["points"]) == 6


async def test_flapping_works_over_its_default_week(monkeypatch):
    monkeypatch.setattr(test_server, "SERIES", busy_week())
    out = await call_tool("hydros_sensor_flapping")
    assert "error" not in out and FAKE["rejected"] == 1
    assert [r["name"] for r in out["ranked"]] == ["Bouncing Float"]
    assert out["ranked"][0]["changes"] == 7 * 72
    assert out["ranked"][0]["changesWithin10MinOfPrevious"] == 0
    assert out["seriesChecked"] == 61 and len(out["quiet"]) == 60
    assert len(log_requests()) <= 6                   # well inside 20 log requests a minute


async def test_data_that_cannot_be_cut_small_enough_gives_a_readable_error():
    FAKE["max_points"] = 0
    out = await call_tool("hydros_history", {"names": ["Temperature 1"], "hours": 2})
    assert out["status"] == 413 and "fewer series" in out["error"]
    assert len(log_requests()) <= 12                  # it gives up instead of hammering the API


async def test_a_query_gives_up_after_its_request_budget(monkeypatch):
    # Every hour holds more than one request may return only once ranges are long, so cutting never ends well.
    points = [[NOW - 30 * DAY + i * MIN, i % 2, ""] for i in range(30 * 24 * 60)]
    monkeypatch.setattr(test_server, "SERIES", {"Chatter": {"type": "Lvl", "sensorType": "bool", "points": points}})
    FAKE["max_points"] = 100
    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(handler))
    with pytest.raises(HydrosError) as err:
        await hc.query_logs(NOW - 30 * DAY, NOW, "10m")
    assert err.value.status == 413 and "fewer days" in err.value.message
    assert len(log_requests()) <= 12


async def test_other_errors_are_not_retried(monkeypatch):
    hc = HydrosClient("wrong", "wrong", transport=httpx.MockTransport(handler))
    with pytest.raises(HydrosError) as err:
        await hc.query_logs(NOW - DAY, NOW, "10m")
    assert err.value.status == 401 and len(log_requests()) == 1


# ------------------------------------------------------- repeats are not changes

def repeating_inputs() -> dict:
    steady = hourly(0, 30)
    # On for 40 minutes five hours ago; otherwise the same hourly repeats of 0 (and of 1 while on).
    switched = sorted(hourly(0, 30) + [[NOW - 5 * HOUR, 1, ""], [NOW - 5 * HOUR + 40 * MIN, 0, ""]])
    switched = [[t, 1 if NOW - 5 * HOUR <= t < NOW - 5 * HOUR + 40 * MIN else v, x] for t, v, x in switched]
    # An output logs only its changes: on 26 hours ago, off 2 hours ago.
    light = [[NOW - 26 * HOUR, 1, ""], [NOW - 2 * HOUR, 0, ""]]
    return {
        "Steady Float": {"type": "Lvl", "sensorType": "bool", "points": steady},
        "Sump Low": {"type": "Lvl", "sensorType": "bool", "points": switched},
        "Light": {"type": "Out", "sensorType": "bool", "points": light},
    }


async def test_hourly_repeats_are_not_counted_as_changes(monkeypatch):
    monkeypatch.setattr(test_server, "SERIES", repeating_inputs())
    out = await call_tool("hydros_sensor_flapping", {"days": 1})
    ranked = {r["name"]: r for r in out["ranked"]}
    assert set(ranked) == {"Sump Low", "Light"}
    assert ranked["Sump Low"]["changes"] == 2 and ranked["Sump Low"]["reports"] == 26
    assert ranked["Sump Low"]["changesWithin10MinOfPrevious"] == 0
    assert ranked["Light"]["changes"] == 1
    quiet = {q["name"]: q for q in out["quiet"]}
    assert set(quiet) == {"Steady Float"}
    assert quiet["Steady Float"]["reports"] == 24     # alive and steady, not silent
    assert "repeats" in out["note"]


async def test_the_three_tools_agree_on_how_often_a_sensor_changed(monkeypatch):
    monkeypatch.setattr(test_server, "SERIES", repeating_inputs())
    names = ["Sump Low", "Steady Float", "Light"]
    flapping = await call_tool("hydros_sensor_flapping", {"days": 1})
    periods = await call_tool("hydros_on_periods", {"names": names, "days": 1})
    history = await call_tool("hydros_history", {"names": names, "hours": 24})
    counts = {r["name"]: r["changes"] for r in flapping["ranked"]}
    for name, expected in (("Sump Low", 2), ("Steady Float", 0), ("Light", 1)):
        assert counts.get(name, 0) == expected
        assert next(r for r in periods["series"] if r["name"] == name)["changes"] == expected
        assert next(r for r in history["series"] if r["name"] == name)["stateChanges"] == expected


async def test_on_periods_ignores_repeats_and_marks_a_period_already_under_way(monkeypatch):
    monkeypatch.setattr(test_server, "SERIES", repeating_inputs())
    out = await call_tool("hydros_on_periods", {"names": ["Sump Low", "Light", "Steady Float"], "days": 1})
    low, light, steady = out["series"]
    assert low["onPeriods"] == 1
    assert low["onDuration"]["longest"] == "40m 0s"
    assert low["currentValue"] == 0
    # The light came on before the window: one period, its start unknown, no duration statistics from it.
    assert light["onPeriods"] == 1 and "onDuration" not in light
    assert light["recentOnPeriods"][0]["startedEarlier"] is True
    assert steady["onPeriods"] == 0 and steady["changes"] == 0
    assert "currentSinceNote" in steady


async def test_history_lists_real_changes_for_an_on_off_series(monkeypatch):
    monkeypatch.setattr(test_server, "SERIES", repeating_inputs())
    out = await call_tool("hydros_history", {"names": ["Sump Low"], "hours": 24})
    s = out["series"][0]
    assert s["pointCount"] == 26 and s["stateChanges"] == 2
    assert [p["value"] for p in s["points"]] == [1, 0]
    assert all("text" not in p for p in s["points"])  # the API's empty text is not passed on
    assert "26 reports" in s["pointsNote"]


def test_real_changes():
    pts = [[1, 0], [2, 0], [3, 1], [4, 1], [5, 0], [6, 0]]
    assert [c[0] for c in analysis.real_changes(pts)] == [1, 3, 5]          # the first point counts
    assert [c[0] for c in analysis.real_changes(pts, since_ms=2)] == [3, 5]  # the point before sets the scene
    assert [c[0] for c in analysis.real_changes(pts, since_ms=3)] == [3, 5]
    assert analysis.real_changes(pts, since_ms=6) == []
    assert analysis.real_changes([]) == []
    assert analysis.split_point([1000, 0, ""]) == (1000.0, 0.0, None)


# ------------------------------------------------------- a renamed series

def renamed() -> tuple[dict, dict]:
    """A probe logged as 'salinity', renamed 'Salinity' ten days ago."""
    old = [[NOW - d * DAY, 34.0 + d / 100] for d in range(40, 10, -1)]
    new = [[NOW - h * HOUR, 35.0] for h in range(10 * 24 - 1, 0, -1)]
    series = {
        "salinity": {"type": "Sal", "sensorType": "analog", "points": old},
        "Salinity": {"type": "Sal", "sensorType": "analog", "points": new},
        "Temperature 1": test_server.SERIES["Temperature 1"],
    }
    state = {**test_server.STATE, "Input": {**test_server.STATE["Input"], "Salinity": {"senseValue": 35.0}}}
    return series, state


async def test_a_listed_name_returns_its_points_after_a_rename(monkeypatch):
    series, state = renamed()
    monkeypatch.setattr(test_server, "SERIES", series)
    monkeypatch.setattr(test_server, "STATE", state)
    listed = await call_tool("hydros_list_series")
    assert [r["name"] for r in listed["series"] if r["type"] == "Sal"] == ["salinity"]   # the list shows the old spelling

    out = await call_tool("hydros_history", {"names": ["salinity"], "hours": 24})
    assert "noDataFor" not in out
    s = out["series"][0]
    assert s["name"] == "salinity" and s["loggedAs"] == ["Salinity"]
    assert s["pointCount"] == 23 and s["latest"] == 35.0 and s["unit"] == "PSU"


async def test_a_window_across_the_rename_joins_both_spellings(monkeypatch):
    series, state = renamed()
    monkeypatch.setattr(test_server, "SERIES", series)
    monkeypatch.setattr(test_server, "STATE", state)
    out = await call_tool("hydros_history", {"names": ["SALINITY", "salinity", "Temperature 1"], "days": 20,
                                             "max_points_per_series": 500})
    assert [s["name"] for s in out["series"]] == ["SALINITY", "Temperature 1"]    # asked twice, answered once
    s = out["series"][0]
    assert s["loggedAs"] == ["salinity", "Salinity"]
    assert s["pointCount"] == 9 + 239
    assert s["min"] == 34.11 and s["max"] == 35.0
    assert "loggedAs" not in out["series"][1]


async def test_spellings_still_work_when_the_live_state_cannot_be_read(monkeypatch):
    series, state = renamed()
    monkeypatch.setattr(test_server, "SERIES", series)
    FAKE["state_down"] = True
    out = await call_tool("hydros_history", {"names": ["Salinity"], "days": 20})
    assert out["series"][0]["loggedAs"] == ["salinity", "Salinity"]


async def test_spellings_are_looked_up_once_per_few_minutes():
    async with Client(make_server()) as c:
        for _ in range(3):
            await c.call_tool("hydros_history", {"names": ["Temperature 1"], "hours": 2}, raise_on_error=False)
    assert len([c for c in calls if c[1] == "/api/v1/device/logs/series"]) == 1
    assert len([c for c in calls if c[1] == "/api/v1/device/state/session"]) == 1


async def test_no_data_says_why(monkeypatch):
    out = await call_tool("hydros_history", {"names": ["Nope", "Leak"], "hours": 2})
    assert out["noDataFor"] == ["Nope", "Leak"]       # Leak is listed, but last reported nine days ago
    assert "lastSeen" in out["noDataNote"]
    out = await call_tool("hydros_on_periods", {"names": ["Nope"], "days": 1})
    assert out["noDataFor"] == ["Nope"] and "noDataNote" in out


def test_merge_spellings():
    old = {"type": "Sal", "sensorType": "analog", "points": [[1, 34.0], [2, 34.1]]}
    new = {"type": "Sal", "sensorType": "analog", "points": [[3, 35.0]]}
    merged = analysis.merge_spellings([("Salinity", new), ("salinity", old)])
    assert merged["points"] == [[1, 34.0], [2, 34.1], [3, 35.0]]
    assert merged["loggedAs"] == ["salinity", "Salinity"] and merged["type"] == "Sal"
    assert analysis.merge_spellings([]) == {}


# ------------------------------------------------------- the event log

async def test_events_say_alerts_are_not_logged(monkeypatch):
    monkeypatch.setattr(test_server, "EVENTS", {
        "Water Change": {"type": "Sch", "sensorType": "event", "points": [
            [NOW - 50 * MIN, 0, "Draining"], [NOW - 20 * MIN, 0, "Filling"], [NOW - 5 * MIN, 0, "Idle"]]},
        "Boot": {"type": "Imp", "sensorType": "event", "points": [[NOW - 3 * HOUR, 0, ""]]},
    })
    out = await call_tool("hydros_events", {"contains": "alert"})
    assert out["count"] == 0
    assert "does not log alerts" in out["note"] and "hydros_current_state" in out["note"]
    out = await call_tool("hydros_events")
    assert out["sources"] == {"Water Change": 3, "Boot": 1}
    assert [e["text"] for e in out["events"]] == ["Idle", "Filling", "Draining", None]

    async with Client(make_server()) as c:
        tools = {t.name: t.description for t in await c.list_tools()}
    described = instructions_for(True)
    assert "Alerts are NOT in this log" in tools["hydros_events"]
    assert "alerts and similar" not in described and "Alerts are not in it" in described
    assert "display units" in tools["hydros_current_state"] and "display" in described
