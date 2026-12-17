"""Shared-server tests: each signed-in person reads only their own controller."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx2 as httpx
import pytest
from fastmcp import Client
from starlette.testclient import TestClient

from hydros_mcp import server as server_mod
from hydros_mcp.config import Settings
from hydros_mcp.server import create_server
from hydros_mcp.tenants import check_device_key_format

from test_server import DEVICE, FRIEND_DEVICE, PROVIDER, calls, handler

BASE = "https://hydros-mcp-test.a.run.app"
CLIENT_ID = "test.apps.googleusercontent.com"
OWNER = "owner@example.com"
FRIEND = "friend@example.com"
STRANGER = "stranger@example.com"


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def fake_id_token(email: str, **over) -> str:
    claims = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "exp": int(time.time()) + 600,
              "email": email, "email_verified": True, **over}
    return f"{_b64({'alg': 'none'})}.{_b64(claims)}.sig"


google_codes: dict[str, str] = {}


def net(request: httpx.Request) -> httpx.Response:
    if request.url.host == "oauth2.googleapis.com":
        form = parse_qs(request.content.decode())
        code = form.get("code", [""])[0]
        if form.get("client_secret") != ["test-secret"] or not form.get("code_verifier") or code not in google_codes:
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"id_token": google_codes[code]})
    return handler(request)


def settings(**over) -> Settings:
    # HYDROS_DEVICE_KEY is set here on purpose: with sign-in on it must never be used.
    values = dict(
        provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="google", storage="memory",
        base_url=BASE, google_client_id=CLIENT_ID, google_client_secret="test-secret",
        allowed_emails=[OWNER, FRIEND], server_secret="s" * 48,
    )
    values.update(over)
    return Settings(**values)


@pytest.fixture
def as_user(monkeypatch):
    who = {"email": None}
    monkeypatch.setattr(server_mod, "caller_email", lambda: who["email"])
    return who


async def device_name(mcp) -> object:
    async with Client(mcp) as c:
        res = await c.call_tool("hydros_device_info", {}, raise_on_error=False)
    return json.loads(res.content[0].text)


def sign_in(tc: TestClient, email: str) -> None:
    login = tc.get("/setup/login", follow_redirects=False)
    assert login.status_code == 302
    q = parse_qs(urlparse(login.headers["location"]).query)
    assert q["redirect_uri"] == [f"{BASE}/setup/callback"]
    assert q["code_challenge_method"] == ["S256"] and q["scope"] == ["openid email"]
    code = f"code-{email}"
    google_codes[code] = fake_id_token(email)
    tc.get(f"/setup/callback?code={code}&state={q['state'][0]}", follow_redirects=False)


def csrf_of(page: str) -> str:
    return page.split("name=csrf value='")[1].split("'")[0]


# ---------------------------------------------------------------- tool calls

async def test_owner_has_no_default_key(as_user):
    # The owner gets what everyone gets: no saved key, no tank, even with
    # HYDROS_DEVICE_KEY set on the server. Nothing is sent to HYDROS.
    as_user["email"] = OWNER
    calls.clear()
    out = await device_name(create_server(settings(), transport=httpx.MockTransport(net)))
    assert "No HYDROS device key is saved" in out["error"]
    assert f"at {BASE}/," in out["error"]
    assert calls == []


async def test_friend_without_key_is_sent_to_setup_page(as_user):
    as_user["email"] = FRIEND
    out = await device_name(create_server(settings(), transport=httpx.MockTransport(net)))
    assert "No HYDROS device key is saved" in out["error"]
    assert f"at {BASE}/," in out["error"]


async def test_owner_emails_gives_no_key_only_default_admins(as_user):
    st = settings(owner_emails=[FRIEND])
    assert st.admins == {FRIEND} and st.local_device_key is None
    as_user["email"] = FRIEND
    mcp = create_server(st, transport=httpx.MockTransport(net))
    assert "No HYDROS device key" in (await device_name(mcp))["error"]


def test_server_key_setting_is_ignored_with_sign_in(caplog):
    assert settings().signed_in and settings().local_device_key is None
    with caplog.at_level("WARNING", logger="hydros_mcp"):
        create_server(settings(), transport=httpx.MockTransport(net))
    assert "HYDROS_DEVICE_KEY is set but is not used" in caplog.text and DEVICE not in caplog.text
    caplog.clear()
    with caplog.at_level("WARNING", logger="hydros_mcp"):
        create_server(settings(device_key=None), transport=httpx.MockTransport(net))
    assert "HYDROS_DEVICE_KEY" not in caplog.text


def test_a_revoked_key_sends_the_person_to_their_page(as_user, monkeypatch):
    """A saved key HYDROS no longer accepts gets plain words and the page's address,
    not the operator's wording about provider and device key secrets."""
    import asyncio

    import test_server

    mcp = create_server(settings(), transport=httpx.MockTransport(net))
    with TestClient(mcp.http_app(path="/mcp", stateless_http=True), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        token = csrf_of(tc.get("/setup").text)
        tc.post("/setup/key", data={"csrf": token, "device_key": FRIEND_DEVICE}, follow_redirects=False)
    monkeypatch.delitem(test_server.DEVICE_NAMES, FRIEND_DEVICE)
    as_user["email"] = FRIEND
    out = asyncio.run(device_name(mcp))
    assert out["status"] == 401
    assert "didn't accept your device key" in out["error"] and f"at {BASE}/," in out["error"]
    assert "provider key" not in out["error"]


async def test_no_signed_in_email_is_refused(as_user):
    as_user["email"] = None
    out = await device_name(create_server(settings(), transport=httpx.MockTransport(net)))
    assert out["status"] == 401


# ---------------------------------------------------------------- setup page

def test_setup_page_full_flow(as_user):
    mcp = create_server(settings(), transport=httpx.MockTransport(net))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        first = tc.get("/setup")
        assert "Sign in with Google" in first.text
        assert first.headers["cache-control"] == "no-store"

        sign_in(tc, FRIEND)
        page = tc.get("/setup").text
        assert FRIEND in page and "No device key saved yet" in page
        token = csrf_of(page)

        # Wrong key: HYDROS refuses it, nothing is stored.
        bad = tc.post("/setup/key", data={"csrf": token, "device_key": "device_WRONG_TESTONLY"})
        assert bad.status_code == 400 and "accept that key" in bad.text

        # Missing or wrong CSRF token is refused.
        assert tc.post("/setup/key", data={"device_key": FRIEND_DEVICE}).status_code == 403
        assert tc.post("/setup/key", data={"csrf": "x", "device_key": FRIEND_DEVICE}).status_code == 403
        assert tc.post("/setup/key", data={"csrf": token, "device_key": FRIEND_DEVICE},
                       headers={"Origin": "https://evil.example.com"}).status_code == 403

        saved = tc.post("/setup/key", data={"csrf": token, "device_key": FRIEND_DEVICE}, follow_redirects=False)
        assert saved.status_code == 303
        page = tc.get("/setup?msg=saved").text
        assert "Friend Tank" in page and FRIEND_DEVICE not in page

    # The friend's tool calls now use the friend's key. The owner has saved
    # nothing yet, so the owner has no tank: there is no default key.
    import asyncio

    as_user["email"] = FRIEND
    assert asyncio.run(device_name(mcp))[0]["friendlyName"] == "Friend Tank"
    as_user["email"] = OWNER
    assert "No HYDROS device key" in asyncio.run(device_name(mcp))["error"]

    # The owner onboards on the same page, the same way.
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, OWNER)
        page = tc.get("/setup").text
        assert "No device key saved yet" in page
        assert "default device key" not in page and "Secret Manager" not in page
        saved = tc.post("/setup/key", data={"csrf": csrf_of(page), "device_key": DEVICE}, follow_redirects=False)
        assert saved.status_code == 303
        page = tc.get("/setup").text
        assert "Test Tank" in page and DEVICE not in page
    as_user["email"] = OWNER
    assert asyncio.run(device_name(mcp))[0]["friendlyName"] == "Test Tank"
    as_user["email"] = FRIEND
    assert asyncio.run(device_name(mcp))[0]["friendlyName"] == "Friend Tank"

    # Deleting it leaves the owner with nothing again, not with a fallback.
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, OWNER)
        tc.post("/setup/key/delete", data={"csrf": csrf_of(tc.get("/setup").text)})
    as_user["email"] = OWNER
    assert "No HYDROS device key" in asyncio.run(device_name(mcp))["error"]

    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        token = csrf_of(tc.get("/setup").text)
        gone = tc.post("/setup/key/delete", data={"csrf": token}, follow_redirects=False)
        assert gone.status_code == 303

    as_user["email"] = FRIEND
    assert "No HYDROS device key" in asyncio.run(device_name(mcp))["error"]


def browser_origin(page) -> str:
    """The Origin header a browser sends with a form POST from this page to its own site.

    Fetch standard: `null` when the page was served with Referrer-Policy: no-referrer,
    the site's own origin under the other policies these pages could use.
    """
    return "null" if page.headers["referrer-policy"] == "no-referrer" else BASE


def test_saving_a_key_works_the_way_a_browser_posts_the_form(as_user):
    # The setup page used to be served with Referrer-Policy: no-referrer. Browsers then
    # send `Origin: null` with its form, the page took that for another site, and every
    # real save ended in "Your session expired. Start again", in a loop.
    mcp = create_server(settings(), transport=httpx.MockTransport(net))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, OWNER)
        page = tc.get("/setup")
        saved = tc.post("/setup/key", data={"csrf": csrf_of(page.text), "device_key": DEVICE},
                        headers={"Origin": browser_origin(page)}, follow_redirects=False)
        assert saved.status_code == 303, saved.text
        assert "Test Tank" in tc.get("/setup").text
    as_user["email"] = OWNER
    assert asyncio.run(device_name(mcp))[0]["friendlyName"] == "Test Tank"


def test_hidden_origin_still_needs_the_form_token(as_user):
    mcp = create_server(settings(), transport=httpx.MockTransport(net))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        page = tc.get("/setup")
        # The page lets the browser name its own site as the origin, and no other site
        # gets a referrer.
        assert page.headers["referrer-policy"] == "same-origin"
        token = csrf_of(page.text)
        hidden = {"Origin": "null"}  # a browser or privacy setting that hides the origin
        assert tc.post("/setup/key", data={"device_key": FRIEND_DEVICE}, headers=hidden).status_code == 403
        assert tc.post("/setup/key", data={"csrf": "x", "device_key": FRIEND_DEVICE},
                       headers=hidden).status_code == 403
        assert tc.post("/setup/key", data={"csrf": token, "device_key": FRIEND_DEVICE},
                       headers={"Origin": "https://evil.example.com"}).status_code == 403
        saved = tc.post("/setup/key", data={"csrf": token, "device_key": FRIEND_DEVICE},
                        headers=hidden, follow_redirects=False)
        assert saved.status_code == 303
    with TestClient(app, base_url=BASE) as tc:  # signed out: the token alone is not enough
        assert tc.post("/setup/key", data={"csrf": token, "device_key": FRIEND_DEVICE},
                       headers=hidden).status_code == 403


def test_setup_refuses_accounts_not_on_the_list():
    app = create_server(settings(), transport=httpx.MockTransport(net)).http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, STRANGER)
        page = tc.get("/setup").text
        # Signing in filed a request; there is no key box until someone approves it.
        assert "Waiting for approval" in page and "name=device_key" not in page
        assert tc.post("/setup/key", data={"csrf": "x", "device_key": FRIEND_DEVICE}).status_code == 403
        token = csrf_of(page)  # the sign-out button's token is no pass to save a key
        assert tc.post("/setup/key", data={"csrf": token, "device_key": FRIEND_DEVICE}).status_code == 403


def test_setup_checks_google_token_claims():
    app = create_server(settings(), transport=httpx.MockTransport(net)).http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        login = tc.get("/setup/login", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        google_codes["c-aud"] = fake_id_token(FRIEND, aud="someone-else")
        r = tc.get(f"/setup/callback?code=c-aud&state={state}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/?r=failed"
        assert "hydros_session=" not in r.headers.get("set-cookie", "")
        google_codes["c-state"] = fake_id_token(FRIEND)
        assert tc.get("/setup/callback?code=c-state&state=wrong").status_code == 400


def test_setup_routes_only_when_signed_in():
    local = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                     host="127.0.0.1", storage="memory")
    app = create_server(local).http_app(path="/mcp", stateless_http=True)
    with TestClient(app) as tc:
        assert tc.get("/setup").status_code == 404


def test_device_key_format_checks():
    assert check_device_key_format("") is not None
    assert check_device_key_format("has space here") is not None
    assert "provider key" in check_device_key_format("hydros_provider_TESTONLY")
    assert check_device_key_format(FRIEND_DEVICE) is None


async def test_users_get_separate_state_sessions():
    from hydros_mcp.auth import build_storage
    from hydros_mcp.tenants import Tenants

    st = settings()
    store = build_storage(st)
    tenants = Tenants(st, None, store, transport=httpx.MockTransport(net))
    calls.clear()
    owner, friend = tenants.client_for_key(DEVICE), tenants.client_for_key(FRIEND_DEVICE)
    assert owner is not friend and tenants.client_for_key(DEVICE) is owner
    await owner.get_state()
    await friend.get_state()
    # Each device opens its own session; neither reuses the other's.
    assert len([x for x in calls if x[1] == "/api/v1/device/state/session"]) == 2
    assert owner._session_key.startswith("k-") and friend._session_key.startswith("k-")
    assert owner._session_key != friend._session_key


# ---------------------------------------------------------------- local modes

def local_settings(**over) -> Settings:
    values = dict(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                  host="127.0.0.1", storage="memory")
    values.update(over)
    return Settings(**values)


async def test_local_mode_reads_the_one_key_from_settings():
    # No sign-in and no setup page, so HYDROS_DEVICE_KEY is where the key comes from.
    for st in (local_settings(), local_settings(transport="stdio")):
        assert not st.signed_in and st.local_device_key == DEVICE
        out = await device_name(create_server(st, transport=httpx.MockTransport(net)))
        assert out[0]["friendlyName"] == "Test Tank"


async def test_local_mode_without_a_key_says_which_setting():
    out = await device_name(create_server(local_settings(device_key=None), transport=httpx.MockTransport(net)))
    assert "HYDROS_DEVICE_KEY is not set" in out["error"] and "setup page" not in out["error"]


def test_local_mode_keeps_its_session_slot():
    from hydros_mcp.tenants import Tenants

    tenants = Tenants(local_settings(), None, None, transport=httpx.MockTransport(net))
    assert tenants.client_for_key(DEVICE, PROVIDER)._session_key == "current"
    assert tenants.client_for_key(FRIEND_DEVICE, PROVIDER)._session_key.startswith("k-")
