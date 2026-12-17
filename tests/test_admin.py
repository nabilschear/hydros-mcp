"""Admin page tests: editable allow-list, per-user status, provider key."""

from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlparse

import httpx2 as httpx
import pytest
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.google import GoogleProvider
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

from hydros_mcp.access import AccessList, ProviderKeyStore, UsageLog, normalize_email
from hydros_mcp.server import create_server

from test_multiuser import (BASE, FRIEND, OWNER, STRANGER, as_user, csrf_of, device_name, fake_id_token,  # noqa: F401
                            google_codes, net, settings, sign_in)
from test_server import DEVICE, FRIEND_DEVICE, NEW_PROVIDER, PROVIDER

NEWBIE = "newbie@example.com"


def admin_sign_in(tc: TestClient, email: str):
    login = tc.get("/admin/login", follow_redirects=False)
    assert login.status_code == 302
    q = parse_qs(urlparse(login.headers["location"]).query)
    assert q["redirect_uri"] == [f"{BASE}/setup/callback"]  # no extra redirect URI needed
    code = f"admin-code-{email}"
    google_codes[code] = fake_id_token(email)
    return tc.get(f"/setup/callback?code={code}&state={q['state'][0]}", follow_redirects=False)


def build():
    mcp = create_server(settings(), transport=httpx.MockTransport(net))
    return mcp, mcp.http_app(path="/mcp", stateless_http=True)


@pytest.fixture
def google_says(monkeypatch):
    """Make the Google provider's own token check pass, so only the allow-list decides."""
    async def fake(self, token):
        email, _, _ = token.partition("|")
        return AccessToken(token=token, client_id="c", scopes=["openid", "email"],
                           claims={"email": email, "email_verified": True})
    monkeypatch.setattr(GoogleProvider, "load_access_token", fake)


def allowed(mcp, email: str) -> bool:
    return asyncio.run(mcp.auth.load_access_token(f"{email}|t")) is not None


# ------------------------------------------------------------ sign-in rules

def test_only_admins_get_the_admin_page():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert "Sign in with Google" in tc.get("/admin").text
        r = admin_sign_in(tc, FRIEND)
        assert r.status_code == 403 and "hydros_admin" not in r.headers.get("set-cookie", "")
        assert "Sign in with Google" in tc.get("/admin").text
        # A setup-page session is not an admin session.
        sign_in(tc, FRIEND)
        assert "Sign in with Google" in tc.get("/admin").text
        assert admin_sign_in(tc, STRANGER).status_code == 403

    with TestClient(app, base_url=BASE) as tc:
        r = admin_sign_in(tc, OWNER)
        assert r.status_code == 303 and r.headers["location"] == "/admin"
        page = tc.get("/admin")
        assert page.headers["cache-control"] == "no-store"
        assert OWNER in page.text and FRIEND in page.text and "<span class=pill>admin</span>" in page.text


def test_one_sign_in_opens_both_tabs_for_an_admin():
    _, app = build()
    # An admin signing in on the setup page gets the Admin tab and the admin page, no second sign-in.
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, OWNER)
        setup = tc.get("/setup").text
        assert "<nav class=tabs>" in setup and "href='/admin'" in setup
        page = tc.get("/admin").text
        assert "Sign in with Google" not in page and "<nav class=tabs>" in page
        assert "Your own device key" not in page
        # And the other way: signing in on the admin page opens the setup tab too.
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        assert "<div class=me><span>" + OWNER in tc.get("/?view=setup").text
        # Sign out on either tab signs out of both.
        tc.post("/setup/logout", data={"csrf": csrf_of(tc.get("/setup").text)})
        assert "Sign in with Google" in tc.get("/admin").text
        assert "Sign in with Google" in tc.get("/setup").text
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        tc.post("/admin/logout", data={"csrf": csrf_of(tc.get("/admin").text)})
        assert "Sign in with Google" in tc.get("/setup").text
    # Someone who isn't an admin sees no tabs and gets no admin session.
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        assert "<nav class=tabs>" not in tc.get("/setup").text
        assert "Sign in with Google" in tc.get("/admin").text


def test_admin_emails_setting_picks_admins():
    mcp = create_server(settings(admin_emails=[FRIEND]), transport=httpx.MockTransport(net))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        assert admin_sign_in(tc, OWNER).status_code == 403
        assert admin_sign_in(tc, FRIEND).status_code == 303


# ------------------------------------------------------------ the allow-list

def test_add_and_remove_people(google_says, as_user):
    mcp, app = build()
    assert not allowed(mcp, NEWBIE)
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        token = csrf_of(tc.get("/admin").text)
        assert tc.post("/admin/users/add", data={"csrf": token, "email": "not an email"}).status_code == 400
        r = tc.post("/admin/users/add", data={"csrf": token, "email": " NewBie@Example.com "},
                    follow_redirects=False)
        assert r.status_code == 303
        assert NEWBIE in tc.get("/admin?msg=added").text
    assert allowed(mcp, NEWBIE)

    # The new person can now use the setup page and save a key.
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, NEWBIE)
        page = tc.get("/setup").text
        assert NEWBIE in page
        tc.post("/setup/key", data={"csrf": csrf_of(page), "device_key": FRIEND_DEVICE})
    as_user["email"] = NEWBIE
    assert asyncio.run(device_name(mcp))[0]["friendlyName"] == "Friend Tank"

    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        page = tc.get("/admin").text
        assert "Saved for Friend Tank" in page and FRIEND_DEVICE not in page
        token = csrf_of(page)
        # Admins can't be removed from the page.
        tc.post("/admin/users/remove", data={"csrf": token, "email": OWNER})
        assert allowed(mcp, OWNER)
        r = tc.post("/admin/users/remove", data={"csrf": token, "email": NEWBIE}, follow_redirects=False)
        assert r.status_code == 303
        assert NEWBIE not in tc.get("/admin").text
    assert not allowed(mcp, NEWBIE)
    # Their saved key went with them: adding them back doesn't bring it back.
    asyncio.run(mcp.auth._access.add(NEWBIE))
    assert "No HYDROS device key" in asyncio.run(device_name(mcp))["error"]


def test_admin_forms_need_csrf_and_origin():
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        token = csrf_of(tc.get("/admin").text)
        assert tc.post("/admin/users/add", data={"email": NEWBIE}).status_code == 403
        assert tc.post("/admin/users/add", data={"csrf": "x", "email": NEWBIE}).status_code == 403
        assert tc.post("/admin/users/add", data={"csrf": token, "email": NEWBIE},
                       headers={"Origin": "https://evil.example.com"}).status_code == 403
    with TestClient(app, base_url=BASE) as tc:  # signed out
        assert tc.post("/admin/users/add", data={"csrf": token, "email": NEWBIE}).status_code == 403
    assert NEWBIE not in asyncio.run(mcp.auth._access.emails())


def test_admin_forms_work_the_way_a_browser_posts_them():
    # Same fault as the setup page had: with Referrer-Policy: no-referrer a browser sends
    # `Origin: null` with the form, and the page refused it as another site's.
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        page = tc.get("/admin")
        policy = page.headers["referrer-policy"]
        assert policy == "same-origin"
        sent = "null" if policy == "no-referrer" else BASE
        added = tc.post("/admin/users/add", data={"csrf": csrf_of(page.text), "email": NEWBIE},
                        headers={"Origin": sent}, follow_redirects=False)
        assert added.status_code == 303, added.text
        # A hidden origin is fine too, as long as the form's token is right.
        assert tc.post("/admin/users/add", data={"csrf": "x", "email": NEWBIE},
                       headers={"Origin": "null"}).status_code == 403
    assert NEWBIE in asyncio.run(mcp.auth._access.emails())


def test_error_messages_come_only_from_codes():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        assert "Call this number" not in tc.get("/admin?err=Call+this+number").text
        assert "on the list" in tc.get("/admin?err=notlisted").text


def test_delete_someones_key_and_last_used(as_user):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": FRIEND_DEVICE})
    as_user["email"] = FRIEND
    asyncio.run(device_name(mcp))
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        page = tc.get("/admin").text
        friend_row = page.split(FRIEND)[1].split("</tr>")[0]
        assert "never" not in friend_row and "Saved for Friend Tank" in friend_row
        tc.post("/admin/users/key/delete", data={"csrf": csrf_of(page), "email": FRIEND})
        assert "None yet" in tc.get("/admin").text.split(FRIEND)[1].split("</tr>")[0]
    assert "No HYDROS device key" in asyncio.run(device_name(mcp))["error"]


# ------------------------------------------------------------ provider key

def owner_row(page: str) -> str:
    # The address also appears in "Signed in as", before the table.
    return page.split("<table>")[1].split(OWNER)[1].split("</tr>")[0]


def test_replace_provider_key(as_user):
    used: list[str] = []

    def recording(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/device":
            used.append(request.headers.get("Authorization", "").partition(":")[0])
        return net(request)

    mcp = create_server(settings(), transport=httpx.MockTransport(recording))
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        page = tc.get("/admin").text
        assert "From Secret Manager" in page
        # The admin has no key of their own yet, and no server key stands in for it.
        assert "None yet" in owner_row(page) and "server's key" not in page
        token = csrf_of(page)
        r = tc.post("/admin/provider", data={"csrf": token, "provider_key": NEW_PROVIDER}, follow_redirects=False)
        assert "err=nodevice" in r.headers["location"] and used == []
        # They save one on the setup page, like everyone else (the admin sign-in opened that tab too).
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": DEVICE})
        page = tc.get("/admin").text
        assert "Saved for Test Tank" in owner_row(page)
        token = csrf_of(page)
        assert tc.post("/admin/provider", data={"csrf": token, "provider_key": "nope"}).status_code == 400
        r = tc.post("/admin/provider", data={"csrf": token, "provider_key": "hydros_provider_WRONG_TESTONLY"},
                    follow_redirects=False)
        assert "err=refused" in r.headers["location"]
        r = tc.post("/admin/provider", data={"csrf": token, "provider_key": NEW_PROVIDER},
                    follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=provider"
        page = tc.get("/admin").text
        assert "Replaced on this page" in page and NEW_PROVIDER not in page

    as_user["email"] = OWNER
    assert asyncio.run(device_name(mcp))[0]["friendlyName"] == "Test Tank"
    # The check and then the tool call both went out with the new provider key.
    assert used[-1] == NEW_PROVIDER

    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        tc.post("/admin/provider/clear", data={"csrf": csrf_of(tc.get("/admin").text)})
        assert "From Secret Manager" in tc.get("/admin").text


async def test_provider_key_store_prefers_page_key():
    store = ProviderKeyStore(MemoryStore(), PROVIDER)
    assert (await store.current())[:2] == (PROVIDER, "secret")
    await store.put(NEW_PROVIDER)
    assert (await store.current())[:2] == (NEW_PROVIDER, "page")
    await store.clear()
    assert (await store.current())[:2] == (PROVIDER, "secret")


# ------------------------------------------------------------ storage rules

async def test_allowlist_is_seeded_once():
    base = MemoryStore()
    first = AccessList(base, [OWNER, FRIEND], {OWNER})
    assert await first.emails() == sorted([OWNER, FRIEND])
    await first.remove(FRIEND)
    # A restart with the same ALLOWED_EMAILS doesn't bring FRIEND back.
    again = AccessList(base, [OWNER, FRIEND], {OWNER})
    assert await again.emails() == [OWNER]
    assert not await again.is_allowed(FRIEND)
    assert await again.is_allowed(OWNER.upper())


async def test_admins_always_allowed_and_not_removable():
    access = AccessList(MemoryStore(), [], {OWNER})
    assert await access.is_allowed(OWNER)
    assert await access.remove(OWNER) is not None
    assert not await access.is_allowed(None)


async def test_usage_is_keyed_by_hash_and_throttled():
    base = MemoryStore()
    usage = UsageLog(base, lambda e: f"hash-{len(e)}", every=600)
    await usage.touch(FRIEND)
    first = await usage.last_used(FRIEND)
    assert first
    keys = await base.keys(collection="hydros_usage")
    assert keys and all(FRIEND not in k for k in keys)
    await usage.forget(FRIEND)
    assert await usage.last_used(FRIEND) is None


def test_email_check():
    assert normalize_email(" A@B.co ")[0] == "a@b.co"
    for bad in ("", "a", "a@b", "a b@c.com", "<x>@y.com"):
        assert normalize_email(bad)[1]


def test_admin_routes_only_when_signed_in():
    from hydros_mcp.config import Settings
    local = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                     host="127.0.0.1", storage="memory")
    app = create_server(local).http_app(path="/mcp", stateless_http=True)
    with TestClient(app) as tc:
        assert tc.get("/admin").status_code == 404
