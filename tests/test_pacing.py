"""Reads are paced to stay inside HYDROS's per-device limits.

CoralVue limits each device: history 20 requests a minute, live state 10,
override metadata 10, device details 60, and 5 new state sessions an hour.
The client stays a little under each, waits a short while for a free slot,
and past that says how long to wait without sending anything. Changes are
never held up by it. Time here is a fake clock, so nothing really waits.
"""

from __future__ import annotations

import httpx2 as httpx
import pytest

from hydros_mcp import hydros
from hydros_mcp.hydros import HydrosClient, HydrosError, Pace
from test_server import DEVICE, MIN, NOW, PROVIDER, calls, handler, reset_fake


class Clock:
    """A clock that only moves when something sleeps on it."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def fresh_fake():
    reset_fake()
    yield
    reset_fake()


def client(clock: Clock, transport=None) -> HydrosClient:
    return HydrosClient(PROVIDER, DEVICE, transport=transport or httpx.MockTransport(handler),
                        clock=clock, sleep=clock.sleep)


def sent(path: str) -> int:
    return sum(1 for _, p, _ in calls if p == path)


# ------------------------------------------------------------------ the pace

async def test_pace_lets_the_limit_through_then_waits_for_the_oldest_to_age_out():
    clock = Clock()
    pace = Pace(3, 60.0, clock, clock.sleep)
    for _ in range(3):
        assert await pace.take(20) is None
    assert clock.slept == []
    clock.now += 45  # the first three are 45 s old: 15 s until one frees
    assert await pace.take(20) is None
    assert clock.slept == [15]
    # Those three went at the same moment, so the next two go straight away.
    assert await pace.take(20) is None and await pace.take(20) is None
    assert clock.slept == [15]


async def test_pace_turns_away_a_wait_that_is_too_long_and_takes_nothing():
    clock = Clock()
    pace = Pace(2, 60.0, clock, clock.sleep)
    assert await pace.take(20) is None and await pace.take(20) is None
    assert await pace.take(20) == 60
    assert clock.slept == []
    clock.now += 60
    # Nothing was taken by the refusal, so both slots are free again.
    assert await pace.take(0) is None and await pace.take(0) is None
    assert await pace.take(0) == 60


async def test_pace_counts_the_whole_wait_not_each_step():
    clock = Clock()
    pace = Pace(1, 60.0, clock, clock.sleep)
    assert await pace.take(20) is None
    clock.now += 50
    assert await pace.take(20) is None  # 10 s
    clock.now += 30
    assert await pace.take(20) == 30  # 30 s is more than 20
    assert clock.slept == [10]


def test_the_paces_sit_under_the_limits_coralvue_publishes():
    published = {"logs": (20, 60), "state": (10, 60), "overrides": (10, 60), "device": (60, 60),
                 "session": (5, 3600)}
    assert set(hydros._PACE) == set(published) == set(hydros._PACE_WORDS)
    for kind, (limit, window) in hydros._PACE.items():
        assert 0 < limit < published[kind][0], kind
        assert window == published[kind][1], kind


# ---------------------------------------------------------------- the client

async def test_history_requests_stop_before_the_hydros_limit_and_say_how_long():
    clock = Clock()
    hc = client(clock)
    limit, _ = hydros._PACE["logs"]
    for _ in range(limit):
        await hc.query_logs(NOW - 60 * MIN, NOW, "10m", ["Tank Temp"])
    assert sent("/api/v1/device/logs") == limit
    with pytest.raises(HydrosError) as err:
        await hc.query_logs(NOW - 60 * MIN, NOW, "10m", ["Tank Temp"])
    assert err.value.status is None
    assert "history requests a minute" in err.value.message and "about 60 seconds" in err.value.message
    assert "Nothing is wrong with the controller" in err.value.message
    assert sent("/api/v1/device/logs") == limit  # nothing more went to HYDROS
    assert clock.slept == []
    await hc.aclose()


async def test_a_short_wait_is_waited_out_and_the_request_goes():
    clock = Clock()
    hc = client(clock)
    limit, _ = hydros._PACE["logs"]
    for _ in range(limit):
        await hc.query_logs(NOW - 60 * MIN, NOW, "10m", ["Tank Temp"])
    clock.now += 48  # 12 s until the first one is a minute old
    data = await hc.query_logs(NOW - 60 * MIN, NOW, "10m", ["Tank Temp"])
    assert clock.slept == [12] and isinstance(data, dict)
    assert sent("/api/v1/device/logs") == limit + 1
    await hc.aclose()


async def test_the_series_list_shares_the_history_allowance():
    clock = Clock()
    hc = client(clock)
    limit, _ = hydros._PACE["logs"]
    for _ in range(limit - 1):
        await hc.list_series()
    await hc.query_logs(NOW - 60 * MIN, NOW, "10m", ["Tank Temp"])
    with pytest.raises(HydrosError):
        await hc.list_series()
    assert sent("/api/v1/device/logs/series") == limit - 1
    await hc.aclose()


async def test_each_kind_of_read_has_its_own_allowance():
    clock = Clock()
    hc = client(clock)
    for _ in range(hydros._PACE["logs"][0]):
        await hc.list_series()
    # History is used up; device details and the outputs list still go.
    assert await hc.get_device()
    await hc.get_overrides()
    await hc.aclose()


async def test_live_state_is_paced_when_the_cache_is_not_used():
    clock = Clock()
    hc = client(clock)
    limit, _ = hydros._PACE["state"]
    for _ in range(limit):
        await hc.get_state(max_age_seconds=0)
    with pytest.raises(HydrosError) as err:
        await hc.get_state(max_age_seconds=0)
    assert "live state requests a minute" in err.value.message
    # One session served every poll.
    assert sent("/api/v1/device/state/session") == 1
    await hc.aclose()


async def test_new_state_sessions_are_never_waited_for():
    """A token HYDROS keeps rejecting must not burn the hour's five sessions."""
    clock = Clock()
    started = 0

    def rejecting(request: httpx.Request) -> httpx.Response:
        nonlocal started
        if request.url.path == "/api/v1/device/state/session":
            started += 1
            return httpx.Response(200, json={
                "pollUrl": "https://api.coralvuehydros.com/api/v1/device/state?id=fake", "pollToken": f"t{started}",
                "expiresAt": "2099-01-01T00:00:00Z", "pollIntervalSeconds": 30})
        return httpx.Response(401, json={"error": "expired"})

    hc = client(clock, httpx.MockTransport(rejecting))
    limit, _ = hydros._PACE["session"]
    messages = []
    for _ in range(limit + 2):
        with pytest.raises(HydrosError) as err:
            await hc.get_state(max_age_seconds=0)
        messages.append(err.value.message)
        clock.now += 61  # keep the live state pace out of it
    assert started == limit
    assert "new live state sessions an hour" in messages[-1] and "minutes" in messages[-1]
    assert clock.slept == []
    await hc.aclose()


async def test_the_lookup_before_a_change_is_counted_but_never_held_up():
    clock = Clock()
    hc = client(clock)
    limit, _ = hydros._PACE["overrides"]
    for _ in range(limit):
        await hc.get_overrides()
    with pytest.raises(HydrosError):
        await hc.get_overrides()
    # The read tools are out of room, yet finding an output for a change still works.
    before = sent("/api/v1/device/overrides/metadata")
    entry = await hc.find_control("Return")
    assert entry["key"] and sent("/api/v1/device/overrides/metadata") == before + 1
    assert clock.slept == []
    await hc.aclose()
