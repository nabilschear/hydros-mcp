"""Small protections: oversized form posts, the cap on saved device keys, the version on the health check."""

from __future__ import annotations

import asyncio

import httpx2 as httpx
import pytest
from starlette.requests import Request
from starlette.testclient import TestClient

from hydros_mcp import __version__
from hydros_mcp.config import Settings
from hydros_mcp.server import create_server
from hydros_mcp.setup_page import MAX_BODY, read_form

from test_admin import admin_sign_in
from test_multiuser import BASE, FRIEND, OWNER, csrf_of, net, settings, sign_in
from test_server import DEVICE, FRIEND_DEVICE, PROVIDER, reset_fake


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
