"""Small protections: oversized form posts, the caps on device keys, odd input, the version on the health check."""

from __future__ import annotations

import asyncio

import httpx2 as httpx
import pytest
from starlette.requests import Request
from starlette.testclient import TestClient

from hydros_mcp import __version__
from hydros_mcp.access import MAX_KEYS_PER_PERSON
from hydros_mcp.config import Settings
from hydros_mcp.hydros import HydrosClient, HydrosError
from hydros_mcp.server import _window, create_server
from hydros_mcp.setup_page import MAX_BODY, read_form

from test_admin import admin_sign_in
from test_multiuser import BASE, FRIEND, OWNER, csrf_of, net, settings, sign_in
from test_server import DEVICE, FRIEND_DEVICE, PROVIDER, calls, reset_fake


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


def build(**over):
    mcp = create_server(settings(**over), transport=httpx.MockTransport(net))
    return mcp.http_app(path="/mcp", stateless_http=True)


# ------------------------------------------------------------- form posts

def request_with(chunks: list[bytes], headers: dict[str, str] | None = None):
    """A POST whose body arrives in the given pieces; `taken` counts the pieces read."""
    taken = {"n": 0}
    queue = list(chunks)

    async def receive():
        taken["n"] += 1
        body = queue.pop(0)
        return {"type": "http.request", "body": body, "more_body": bool(queue)}

    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {"type": "http", "method": "POST", "path": "/setup/key", "headers": raw, "query_string": b""}
    return Request(scope, receive), taken


def test_a_small_form_is_read_as_before():
    request, _ = request_with([b"csrf=abc&device_", b"key=hello+there&empty="])
    assert asyncio.run(read_form(request)) == {"csrf": "abc", "device_key": "hello there", "empty": ""}


def test_a_post_that_says_it_is_too_big_is_refused_without_reading_any_of_it():
    request, taken = request_with([b"x" * 1000] * 50, {"Content-Length": str(MAX_BODY + 1)})
    assert asyncio.run(read_form(request)) is None
    assert taken["n"] == 0


def test_a_post_that_hides_its_size_is_dropped_once_it_passes_the_limit():
    # 32 MB in 1 KB pieces, with no (or a false) Content-Length.
    for headers in ({}, {"Content-Length": "10"}, {"Content-Length": "not a number"}):
        request, taken = request_with([b"x" * 1024] * (32 * 1024), headers)
        assert asyncio.run(read_form(request)) is None
        assert taken["n"] <= MAX_BODY // 1024 + 1  # stopped after about 4 KB, not 32 MB


def test_the_pages_turn_away_an_oversized_post_signed_in_or_not():
    app = build()
    big = {"csrf": "x", "device_key": "k" * (MAX_BODY + 100)}
    with TestClient(app, base_url=BASE) as tc:
        for path in ("/setup/key", "/setup/key/delete", "/admin/users/add", "/admin/provider"):
            assert tc.post(path, data=big).status_code == 403, path
        sign_in(tc, OWNER)
        token = csrf_of(tc.get("/setup").text)
        assert tc.post("/setup/key", data={"csrf": token, "device_key": "k" * (MAX_BODY + 100)}).status_code == 403
        assert "No device key saved yet" in tc.get("/setup").text


# ------------------------------------------------------- cap on device keys

def save(tc: TestClient, email: str, key: str):
    sign_in(tc, email)
    return tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": key},
                   follow_redirects=False)


def test_a_new_key_is_refused_once_the_server_holds_its_limit():
    app = build(max_device_keys=1)
    with TestClient(app, base_url=BASE) as tc:
        assert save(tc, OWNER, DEVICE).status_code == 303
    with TestClient(app, base_url=BASE) as tc:
        refused = save(tc, FRIEND, FRIEND_DEVICE)
        assert refused.status_code == 400 and "limit of 1 saved device keys" in refused.text
        assert "No device key saved yet" in tc.get("/setup").text  # nothing was stored
    with TestClient(app, base_url=BASE) as tc:
        # Replacing a key you already have is not a new one.
        assert save(tc, OWNER, DEVICE).status_code == 303
        assert admin_sign_in(tc, OWNER).status_code == 303
        page = tc.get("/admin").text
        assert "<b>1 of 1</b>" in page and "Nobody new can save a key" in page
        # Deleting one makes room again.
        tc.post("/setup/key/delete", data={"csrf": csrf_of(tc.get("/setup").text)})
    with TestClient(app, base_url=BASE) as tc:
        assert save(tc, FRIEND, FRIEND_DEVICE).status_code == 303
        assert "Friend Tank" in tc.get("/setup").text


def test_the_default_limit_is_twenty_and_zero_means_none(monkeypatch):
    assert settings().max_device_keys == 20
    app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert save(tc, OWNER, DEVICE).status_code == 303
        assert admin_sign_in(tc, OWNER).status_code == 303
        page = tc.get("/admin").text
        assert "<b>1 of 20</b>" in page and "Nobody new" not in page

    app = build(max_device_keys=0)
    with TestClient(app, base_url=BASE) as tc:
        assert save(tc, OWNER, DEVICE).status_code == 303
    with TestClient(app, base_url=BASE) as tc:
        assert save(tc, FRIEND, FRIEND_DEVICE).status_code == 303
        assert admin_sign_in(tc, OWNER).status_code == 303
        assert "saved<b>2</b>" in tc.get("/admin").text

    monkeypatch.setenv("HYDROS_PROVIDER_KEY", PROVIDER)
    monkeypatch.delenv("MAX_DEVICE_KEYS", raising=False)
    assert Settings.from_env().max_device_keys == 20
    monkeypatch.setenv("MAX_DEVICE_KEYS", "5")
    assert Settings.from_env().max_device_keys == 5
    monkeypatch.setenv("MAX_DEVICE_KEYS", "-1")
    with pytest.raises(SystemExit):
        Settings.from_env()


# ------------------------------------------------------------ health check

def test_health_names_the_serving_revision_only_on_cloud_run(monkeypatch):
    monkeypatch.delenv("K_REVISION", raising=False)
    with TestClient(build(), base_url=BASE) as tc:
        assert tc.get("/health").json() == {"ok": True, "version": __version__}
    monkeypatch.setenv("K_REVISION", "hydros-mcp-00042-abc")
    with TestClient(build(), base_url=BASE) as tc:
        assert tc.get("/health").json() == {"ok": True, "version": __version__, "revision": "hydros-mcp-00042-abc"}
        assert tc.get("/healthz").json()["revision"] == "hydros-mcp-00042-abc"


# ------------------------------------------- odd input must not be an error

def test_a_cookie_token_or_state_with_odd_characters_is_just_wrong_not_an_error():
    # hmac.compare_digest raises on a str outside ASCII; anyone could have used
    # that to make the server log an error on demand.
    app = build()
    with TestClient(app, base_url=BASE, raise_server_exceptions=True) as tc:
        odd = {"Cookie": b"hydros_session=abc.d\xe9f"}
        assert tc.get("/", headers=odd).status_code == 200
        assert tc.get("/admin", headers=odd, follow_redirects=False).status_code in (200, 302, 303, 403)
        tc.get("/setup/login", follow_redirects=False)  # sets a real state cookie
        assert tc.get("/setup/callback?code=x&state=%C3%A9").status_code == 400
        sign_in(tc, FRIEND)
        assert tc.post("/setup/key", data={"csrf": "\u00e9", "device_key": FRIEND_DEVICE}).status_code == 403
        assert admin_sign_in(tc, OWNER).status_code == 303
        assert tc.post("/admin/users/add", data={"csrf": "\u00e9", "email": "x@example.com"}).status_code == 403


def test_a_step_number_that_only_looks_like_a_digit_is_ignored():
    app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert save(tc, FRIEND, FRIEND_DEVICE).status_code == 303
        for address in ("/?step=key&k=%C2%B2", "/?step=connect&app=claude&s=%C2%B2", "/?step=key&k=999999999999",
                        "/?step=key&k=2", "/?step=connect&app=claude&s=2"):
            assert tc.get(address).status_code == 200, address


def test_pages_ask_browsers_to_stay_on_https():
    with TestClient(build(), base_url=BASE) as tc:
        for address in ("/", "/privacy", "/security"):
            assert tc.get(address).headers["strict-transport-security"] == "max-age=31536000", address


# ------------------------------------- how many keys one person can try

def test_one_person_cannot_run_up_the_count_of_keys_by_replacing_theirs(monkeypatch):
    # CoralVue counts every key HYDROS answers for in a quarter, so a person
    # who keeps saving different keys is stopped, before HYDROS is asked.
    monkeypatch.setattr("hydros_mcp.app_page.MAX_KEYS_PER_PERSON", 1)
    app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert save(tc, FRIEND, FRIEND_DEVICE).status_code == 303
        calls.clear()
        refused = save(tc, FRIEND, DEVICE)
        assert refused.status_code == 400 and "different device keys this quarter" in refused.text
        assert calls == []                                        # HYDROS never heard of the second key
        assert "Friend Tank" in tc.get("/setup").text             # and the saved one is untouched
        assert save(tc, FRIEND, FRIEND_DEVICE).status_code == 303  # the same key again is not another key
    with TestClient(app, base_url=BASE) as tc:
        # An admin pays the bill, so the limit is not theirs.
        assert save(tc, OWNER, DEVICE).status_code == 303
        assert save(tc, OWNER, FRIEND_DEVICE).status_code == 303


def test_the_default_is_five_different_keys_a_quarter():
    assert MAX_KEYS_PER_PERSON == 5


def test_keys_cannot_be_tried_one_after_another_without_end():
    app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        token = csrf_of(tc.get("/setup").text)
        calls.clear()
        answers = [tc.post("/setup/key", data={"csrf": token, "device_key": f"device_WRONG_{n}_TESTONLY"})
                   for n in range(7)]
        assert all(a.status_code == 400 for a in answers)
        assert "wasn't accepted" in answers[4].text or "provider" in answers[4].text
        assert "a lot of keys in a short time" in answers[5].text and "a lot of keys" in answers[6].text
        assert len(calls) == 5   # the sixth and seventh never reached HYDROS


# ------------------------------------------------ odd values from elsewhere

@pytest.mark.parametrize("hours, days", [(float("nan"), None), (float("inf"), None), (1e308, None),
                                         (None, float("nan")), (None, 1e308), (0, None), (-3, None)])
def test_a_window_that_is_not_a_sensible_length_is_refused_in_plain_words(hours, days):
    with pytest.raises(HydrosError, match="window"):
        _window(hours, days, None, None, default_hours=24)


async def test_an_override_key_that_would_change_the_address_is_left_out():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"key": ".."}, {"key": "."}, {"key": "output/3"}, {"key": ""}])
    hc = HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(handler))
    assert [e["key"] for e in await hc.get_override_metadata()] == ["output/3"]
