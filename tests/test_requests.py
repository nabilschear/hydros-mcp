"""The request page: ask for access with a Google sign-in, and an admin approves or declines."""

from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import parse_qs, urlparse

import httpx2 as httpx
import pytest
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.google import GoogleProvider
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

from hydros_mcp import request_page
from hydros_mcp.access import (DECLINED_DAYS, MAX_DECLINED, MAX_PENDING, NEW_PER_HOUR, PENDING_DAYS,
                               AccessRequests)
from hydros_mcp.auth import build_admin_storage
from hydros_mcp.config import Settings
from hydros_mcp.server import create_server
from hydros_mcp.setup_page import MAX_BODY

from test_admin import admin_sign_in
from test_multiuser import BASE, FRIEND, OWNER, STRANGER, csrf_of, fake_id_token, google_codes, net, settings, sign_in
from test_server import DEVICE, FRIEND_DEVICE, PROVIDER, reset_fake

OTHER = "another@example.com"
DAY = 86400


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


def build(**over):
    mcp = create_server(settings(**over), transport=httpx.MockTransport(net))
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


_n = {"n": 0}


def ask(tc: TestClient, email: str, note: str = "", **claims) -> str:
    """Press the app page's button and sign in with Google as `email`.

    Returns the outcome code the page shows ("sent", "closed", "failed"...), or, when the
    page shows none, where the signed-in person now stands: "waiting", "declined" or "in".
    The form has only the button; `note` is text a stranger might post with it anyway,
    which the server must drop.
    """
    start = tc.post("/request/login", data={"note": note}, follow_redirects=False)
    assert start.status_code == 303
    assert start.headers["location"].startswith("https://accounts.google.com/")
    q = parse_qs(urlparse(start.headers["location"]).query)
    assert q["redirect_uri"] == [f"{BASE}/setup/callback"]  # no extra redirect URI needed
    assert q["scope"] == ["openid email"] and q["prompt"] == ["select_account"]
    assert note not in start.headers["location"] or not note  # posted text never goes to Google
    assert note not in start.headers.get("set-cookie", "") or not note
    _n["n"] += 1
    code = f"request-code-{_n['n']}"
    google_codes[code] = fake_id_token(email, **claims)
    done = tc.get(f"/setup/callback?code={code}&state={q['state'][0]}", follow_redirects=False)
    assert done.status_code == 303, done.text
    cookies = done.headers.get("set-cookie", "")
    where = urlparse(done.headers["location"])
    # Admins open on the Admin tab; everyone else on the app page.
    assert where.path == ("/admin" if email == OWNER else "/")
    outcome = parse_qs(where.query).get("r", [""])[0]
    if outcome == "failed":
        # Nobody Google didn't vouch for is remembered.
        assert "hydros_session=" not in cookies and "hydros_admin=" not in cookies
        return outcome
    # The verified address stays signed in on this browser. One sign-in serves both tabs;
    # admin rights come from ADMIN_EMAILS on every request, never from a cookie.
    assert "hydros_session=" in cookies and "Path=/;" in cookies.split("hydros_session=")[1]
    assert "hydros_admin=" not in cookies.replace('hydros_admin=""', "")
    if outcome:
        return outcome
    page = tc.get("/?view=setup").text
    if request_page.WAITING in page:
        return "waiting"
    if request_page.DECLINED in page:
        return "declined"
    assert "class=kw" in page or "class=keyline" in page, page
    return "in"


def admin_page(tc: TestClient) -> str:
    admin_sign_in(tc, OWNER)
    return tc.get("/admin").text


def waiting_part(page: str) -> str:
    return page.split("<h2>Access requests</h2>")[1].split("<h2>People</h2>")[0]


# ------------------------------------------------------------ the page itself

def test_the_ask_button_is_on_the_public_app_page():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        home = tc.get("/")
    assert home.status_code == 200 and "set-cookie" not in home.headers
    assert home.headers["cache-control"] == "no-store"
    assert "<form method=post action='/request/login' class=start>" in home.text
    # Only the button: nothing to type, and no line under it.
    form = home.text.split("action='/request/login'")[1].split("</section>")[0]
    assert "<input" not in form and "name=note" not in home.text and "New here?" not in home.text
    assert "href='/privacy'" in home.text and "<script" not in home.text
    for secret in (OWNER, FRIEND, PROVIDER, DEVICE, "test-secret"):
        assert secret not in home.text


def test_what_the_page_says_comes_only_from_fixed_codes():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        plain = tc.get("/request").text
        for code, (_, words) in request_page.OUTCOMES.items():
            assert words in tc.get(f"/request?r={code}").text, code
            assert words not in plain
        # Anything else in the address puts nothing on the page.
        for crafted in ("<script>alert(1)</script>", "You have won", "sent<b>", ""):
            assert tc.get("/request", params={"r": crafted}).text == plain


def test_old_request_links_lead_to_the_app_page():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        for path, where in (("/request", "/"), ("/request?r=sent", "/?r=sent"),
                            ("/request?r=<b>won</b>", "/"), ("/request?r=waiting", "/")):
            r = tc.get(path, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] == where, path
            assert "set-cookie" not in r.headers
        assert "request for access" in tc.get("/privacy").text


def test_request_page_only_on_the_signed_in_server():
    local = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                     host="127.0.0.1", storage="memory")
    with TestClient(create_server(local).http_app(path="/mcp", stateless_http=True)) as tc:
        assert tc.get("/request").status_code == 404
        assert tc.post("/request/login", data={}).status_code == 404


# ------------------------------------------------------------ asking and approving

def test_ask_then_approve_lets_the_person_in(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, "Dana from the reef club") == "sent"
        # Asking again never files a second request, and lets nobody in.
        assert ask(tc, STRANGER, "a second note") == "waiting"
    assert not allowed(mcp, STRANGER)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, STRANGER)
        page = tc.get("/setup").text
        assert request_page.WAITING in page and "name=device_key" not in page  # still not on the list

    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        part = waiting_part(page)
        assert "1 waiting" in part and STRANGER in part and "Dana from the reef club" not in part
        assert "<th>Note</th>" not in part and part.count("<tr><td data-label=") == 1
        r = tc.post("/admin/requests/approve", data={"csrf": csrf_of(page), "email": STRANGER},
                    follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin?msg=approved"
        page = tc.get("/admin?msg=approved").text
        assert "No requests are waiting." in waiting_part(page)
        assert "Approved. They can set up now" in page
        # They are on the People list now.
        assert STRANGER in page.split("<h2>People</h2>")[1]
    assert allowed(mcp, STRANGER)

    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "in"
        # The approved person can save a key on the setup page like anyone on the list.
        sign_in(tc, STRANGER)
        page = tc.get("/setup").text
        assert STRANGER in page
        saved = tc.post("/setup/key", data={"csrf": csrf_of(page), "device_key": FRIEND_DEVICE},
                        follow_redirects=False)
        assert saved.status_code == 303


def test_someone_already_on_the_list_files_nothing():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, FRIEND, "let me in") == "in"
        assert ask(tc, OWNER) == "in"
        assert "No requests are waiting." in waiting_part(admin_page(tc))


def test_decline_blocks_asking_again_until_forgotten(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, "hello") == "sent"
        page = admin_page(tc)
        token = csrf_of(page)
        r = tc.post("/admin/requests/decline", data={"csrf": token, "email": STRANGER}, follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=declined"
        page = tc.get("/admin").text
        assert "No requests are waiting." in page and "<h3>Turned down</h3>" in page
        turned_down = page.split("<h3>Turned down</h3>")[1].split("<h2>People</h2>")[0]
        assert STRANGER in turned_down and "hello" not in page
        # A second decline or an approve of a request that isn't waiting does nothing.
        for path in ("/admin/requests/decline", "/admin/requests/approve"):
            r = tc.post(path, data={"csrf": token, "email": STRANGER}, follow_redirects=False)
            assert r.headers["location"] == "/admin?err=norequest", path
    assert not allowed(mcp, STRANGER)

    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, "please") == "declined"
        assert "No requests are waiting." in waiting_part(admin_page(tc))

    with TestClient(app, base_url=BASE) as tc:
        token = csrf_of(admin_page(tc))
        r = tc.post("/admin/requests/forget", data={"csrf": token, "email": STRANGER}, follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=forgotten"
        assert "<h3>Turned down</h3>" not in tc.get("/admin").text
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, "third time") == "sent"
    assert not allowed(mcp, STRANGER)


def test_approve_only_works_for_an_address_that_is_waiting(google_says):
    # The approve button can't be used to add an address nobody verified.
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        token = csrf_of(admin_page(tc))
        r = tc.post("/admin/requests/approve", data={"csrf": token, "email": OTHER}, follow_redirects=False)
        assert r.headers["location"] == "/admin?err=norequest"
        assert "That request isn&#x27;t waiting any more." in tc.get("/admin?err=norequest").text
    assert not allowed(mcp, OTHER)


def test_adding_someone_directly_answers_their_request(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "sent"
        page = admin_page(tc)
        tc.post("/admin/users/add", data={"csrf": csrf_of(page), "email": STRANGER})
        assert "No requests are waiting." in waiting_part(tc.get("/admin").text)
    assert allowed(mcp, STRANGER)


def test_request_buttons_need_an_admin_and_the_form_token(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "sent"
        token = csrf_of(admin_page(tc))
        paths = ("/admin/requests/approve", "/admin/requests/decline", "/admin/requests/forget",
                 "/admin/requests/open")
        for path in paths:
            assert tc.post(path, data={"email": STRANGER, "open": "no"}).status_code == 403, path
            assert tc.post(path, data={"csrf": "x", "email": STRANGER, "open": "no"}).status_code == 403, path
            assert tc.post(path, data={"csrf": token, "email": STRANGER, "open": "no"},
                           headers={"Origin": "https://evil.example.com"}).status_code == 403, path
            assert tc.post(path, data={"csrf": token, "email": "e" * (MAX_BODY + 10)}).status_code == 403, path
    with TestClient(app, base_url=BASE) as tc:  # not an admin: a setup-page session isn't enough
        sign_in(tc, FRIEND)
        for path in paths:
            assert tc.post(path, data={"csrf": token, "email": STRANGER, "open": "no"}).status_code == 403, path
    assert not allowed(mcp, STRANGER)
    with TestClient(app, base_url=BASE) as tc:
        part = waiting_part(admin_page(tc))
        assert "1 waiting" in part and "Stop taking requests" in part  # nothing changed


def test_approving_waits_when_every_device_key_is_in_use(google_says):
    mcp, app = build(max_device_keys=1)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": FRIEND_DEVICE})
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "sent"
        page = admin_page(tc)
        assert "All 1 device keys are in use, so approving waits" in waiting_part(page)
        token = csrf_of(page)
        r = tc.post("/admin/requests/approve", data={"csrf": token, "email": STRANGER}, follow_redirects=False)
        assert r.headers["location"] == "/admin?err=nokeyroom"
        assert not allowed(mcp, STRANGER)
        assert "1 waiting" in waiting_part(tc.get("/admin").text)  # the request is still there
        # Once a key is deleted there is room, and the same press works.
        tc.post("/admin/users/key/delete", data={"csrf": token, "email": FRIEND})
        r = tc.post("/admin/requests/approve", data={"csrf": token, "email": STRANGER}, follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=approved"
    assert allowed(mcp, STRANGER)


def test_the_owner_can_stop_and_restart_taking_requests():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "sent"
        token = csrf_of(admin_page(tc))
        r = tc.post("/admin/requests/open", data={"csrf": token, "open": "no"}, follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=requestsoff"
        page = tc.get("/admin").text
        assert "New requests for access are off" in page and "Take requests again" in page
        assert "request page" not in page
        assert "1 waiting" in waiting_part(page)  # what was already asked stays
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, OTHER) == "closed"
        assert ask(tc, STRANGER) == "waiting"  # still told where theirs stands
        assert ask(tc, FRIEND) == "in"
        assert request_page.CLOSED in tc.get("/request?r=closed").text
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        assert OTHER not in page
        tc.post("/admin/requests/open", data={"csrf": csrf_of(page), "open": "yes"})
        assert "Stop taking requests" in tc.get("/admin").text
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, OTHER) == "sent"


# ------------------------------------------------------------ what a stranger can't do

def test_only_an_address_google_verified_can_ask():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, email_verified=False) == "failed"
        assert ask(tc, STRANGER, aud="someone-else.apps.googleusercontent.com") == "failed"
        assert ask(tc, STRANGER, iss="https://evil.example.com") == "failed"
        assert ask(tc, STRANGER, exp=1) == "failed"
        assert ask(tc, "not an address") == "failed"
        # A sign-in Google didn't complete files nothing either.
        start = tc.post("/request/login", data={"note": "x"}, follow_redirects=False)
        state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
        done = tc.get(f"/setup/callback?code=never-issued&state={state}", follow_redirects=False)
        assert done.status_code == 303 and done.headers["location"] == "/?r=failed"
        # A callback with a state this browser never got is refused outright.
        assert tc.get("/setup/callback?code=x&state=made-up", follow_redirects=False).status_code == 400
        assert "No requests are waiting." in waiting_part(admin_page(tc))


def test_text_posted_with_the_form_is_dropped():
    _, app = build()
    nasty = "<script>alert(1)</script> <a href='https://evil.example.com'>click</a>\r\n\x00line two"
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, nasty) == "sent"
        assert ask(tc, OTHER, "x" * 3000) == "sent"
        part = waiting_part(admin_page(tc))
    assert STRANGER in part and OTHER in part
    assert "script" not in part and "evil" not in part and "line two" not in part and "xxxx" not in part


async def test_a_note_stored_before_is_left_alone_and_not_shown():
    # Requests filed while the form had a note box may still hold one. It stays in the
    # record until the request is answered or ages out; no page shows it any more.
    requests = AccessRequests(None)
    requests._memory = {"open": True, "declined": [],
                        "pending": [{"email": "old@example.com", "note": "from before", "at": int(time.time())}]}
    assert await requests.ask("new@example.com") == "sent"
    waiting = await requests.pending()
    assert waiting[0]["note"] == "from before" and "note" not in waiting[1]


def test_a_post_from_another_site_or_an_oversized_one_starts_nothing():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        r = tc.post("/request/login", data={"note": "hi"}, headers={"Origin": "https://evil.example.com"},
                    follow_redirects=False)
        assert r.status_code == 400 and "set-cookie" not in r.headers
        r = tc.post("/request/login", data={"note": "n" * (MAX_BODY + 100)}, follow_redirects=False)
        assert r.status_code == 400 and "set-cookie" not in r.headers
        # The button is a form post: opening the address does nothing.
        assert tc.get("/request/login", follow_redirects=False).status_code in (404, 405)


def test_a_new_request_is_logged_without_the_address(caplog):
    _, app = build()
    with caplog.at_level(logging.INFO):
        with TestClient(app, base_url=BASE) as tc:
            assert ask(tc, STRANGER, "a private note") == "sent"
            assert ask(tc, STRANGER, "a private note") == "waiting"
            token = csrf_of(admin_page(tc))
            tc.post("/admin/requests/decline", data={"csrf": token, "email": STRANGER})
    lines = [r for r in caplog.records if r.getMessage() == "access_request"]
    assert len(lines) == 1 and lines[0].fields == {"waiting": 1}  # one line for the one new request
    for record in caplog.records:
        text = record.getMessage() + repr(getattr(record, "fields", ""))
        assert STRANGER not in text and "a private note" not in text and "stranger" not in text


# ------------------------------------------------------------ the store and its limits

class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


async def test_at_most_so_many_wait_and_so_many_arrive_in_an_hour():
    clock = Clock()
    requests = AccessRequests(None, clock=clock)
    for i in range(NEW_PER_HOUR):
        assert await requests.ask(f"p{i}@example.com") == "sent"
    assert await requests.ask("late@example.com") == "busy"
    assert await requests.ask("p0@example.com") == "waiting"  # checking is never limited
    clock.now += 3601
    assert await requests.ask("late@example.com") == "sent"

    crowded = AccessRequests(None, clock=clock, per_hour=0)
    for i in range(MAX_PENDING):
        assert await crowded.ask(f"q{i}@example.com") == "sent"
    assert await crowded.ask("one-more@example.com") == "full"
    assert len(await crowded.pending()) == MAX_PENDING
    assert await crowded.decline("q0@example.com")
    assert await crowded.ask("one-more@example.com") == "sent"


async def test_requests_age_out_of_storage():
    clock = Clock()
    base = MemoryStore()
    st = Settings(provider_key=None, device_key=None, storage="memory", server_secret="s" * 48)
    requests = AccessRequests(build_admin_storage(st, base), clock=clock)
    assert await requests.ask("old@example.com") == "sent"
    assert await requests.ask("no@example.com") == "sent"
    assert await requests.decline("no@example.com")
    clock.now += (PENDING_DAYS - 1) * DAY
    assert [r["email"] for r in await requests.pending()] == ["old@example.com"]
    clock.now += 2 * DAY
    assert await requests.pending() == []  # nobody answered in 30 days: gone
    assert [r["email"] for r in await requests.declined()] == ["no@example.com"]
    assert await requests.ask("no@example.com") == "declined"
    assert await requests.ask("old@example.com") == "sent"  # may ask afresh
    clock.now += DECLINED_DAYS * DAY
    assert await requests.declined() == [] and await requests.pending() == []
    # Gone from what is stored, not only from what is shown.
    again = AccessRequests(build_admin_storage(st, base), clock=lambda: 0.0)
    assert await again.pending() == [] and await again.declined() == []
    assert await requests.ask("no@example.com") == "sent"


async def test_only_so_many_turned_down_addresses_are_remembered():
    requests = AccessRequests(None, per_hour=0)
    for i in range(MAX_DECLINED + 5):
        assert await requests.ask(f"d{i}@example.com") == "sent"
        assert await requests.decline(f"d{i}@example.com")
    assert len(await requests.declined()) == MAX_DECLINED
    assert await requests.ask("d0@example.com") == "sent" and await requests.ask("d50@example.com") == "declined"


async def test_requests_are_stored_encrypted_and_never_expire():
    base = MemoryStore()
    st = Settings(provider_key=None, device_key=None, storage="memory", server_secret="s" * 48)
    requests = AccessRequests(build_admin_storage(st, base))
    assert await requests.ask("Someone@Example.com") == "sent"
    assert [r["email"] for r in await requests.pending()] == ["someone@example.com"]
    raw, ttl = await base.ttl(key="requests", collection="hydros_admin")
    assert raw is not None and ttl is None  # kept until answered: no Firestore expiry on it
    assert "someone@example.com" not in repr(raw)


async def test_requests_survive_a_change_of_server_secret():
    base = MemoryStore()
    old = Settings(provider_key=None, device_key=None, storage="memory", server_secret="o" * 48)
    assert await AccessRequests(build_admin_storage(old, base)).ask("someone@example.com") == "sent"
    changing = Settings(provider_key=None, device_key=None, storage="memory", server_secret="n" * 48,
                        server_secret_previous="o" * 48)
    moved = AccessRequests(build_admin_storage(changing, base))
    assert [r["email"] for r in await moved.pending()] == ["someone@example.com"]
    assert await moved.decline("someone@example.com")
    new = Settings(provider_key=None, device_key=None, storage="memory", server_secret="n" * 48)
    assert [r["email"] for r in await AccessRequests(build_admin_storage(new, base)).declined()] == [
        "someone@example.com"]


# ------------------------------------------------- an AI assistant's sign-in before approval

def assistant_sign_in(monkeypatch, email: str, verified=True):
    """Google answers an AI assistant's sign-in as `email`: FastMCP files a code with the
    Google tokens and sends the AI assistant back with it. Returns the page the person sees,
    the code, and whether the code is still waiting to be exchanged."""
    from fastmcp.server.auth.oauth_proxy.models import ClientCode
    from starlette.responses import RedirectResponse

    mcp, app = build()
    provider = mcp.auth
    code = f"client-code-{email}"

    async def google_answered(self, request):
        await self._code_store.put(key=code, value=ClientCode(
            code=code, client_id="c", redirect_uri="https://claude.ai/api/mcp/auth_callback",
            code_challenge="x", code_challenge_method="S256", scopes=["openid", "email"],
            idp_tokens={"access_token": f"{email}|t"}, expires_at=9e9, created_at=0.0))
        return RedirectResponse(f"https://claude.ai/api/mcp/auth_callback?code={code}&state=s", status_code=302)

    async def verify(token):
        who, _, _ = token.partition("|")
        return AccessToken(token=token, client_id="c", scopes=["openid", "email"],
                           claims={"email": who, "email_verified": verified})

    monkeypatch.setattr(GoogleProvider, "_handle_idp_callback", google_answered)
    monkeypatch.setattr(provider._token_validator, "verify_token", verify)
    with TestClient(app, base_url=BASE) as tc:
        page = tc.get(f"{provider._redirect_path}?code=g&state=s", follow_redirects=False)
    kept = asyncio.run(provider._code_store.get(key=code)) is not None
    return page, code, kept


def test_assistant_sign_in_before_approval_shows_a_page_not_a_loop(monkeypatch):
    page, code, kept = assistant_sign_in(monkeypatch, STRANGER)
    assert page.status_code == 403
    assert "Not approved yet" in page.text and STRANGER in page.text
    assert f"href='{BASE}/'" in page.text  # the app page, where signing in asks for access
    assert code not in page.text and "location" not in page.headers
    assert not kept  # the AI assistant gets no code to try again with


def test_assistant_sign_in_on_the_list_goes_back_to_the_assistant(monkeypatch):
    page, code, kept = assistant_sign_in(monkeypatch, OWNER.upper())
    assert page.status_code == 302 and f"code={code}" in page.headers["location"]
    assert kept


def test_assistant_sign_in_with_an_unverified_address_is_stopped(monkeypatch):
    page, _, kept = assistant_sign_in(monkeypatch, OWNER, verified=False)
    assert page.status_code == 403 and "This Google account isn't" in page.text and not kept
