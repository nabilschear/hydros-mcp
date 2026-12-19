"""The app page at /: one page from asking to using it, that remembers who you are."""

from __future__ import annotations

import asyncio
import logging
import re

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from hydros_mcp import app_page, request_page
from hydros_mcp.config import MCP_PATH
from hydros_mcp.server import create_server
from hydros_mcp.setup_page import OLD_ADMIN_COOKIE, OLD_SESSION_COOKIE, SESSION_COOKIE, SESSION_SECONDS

from test_admin import admin_sign_in
from test_multiuser import (BASE, FRIEND, OWNER, STRANGER, as_user, csrf_of, device_name,  # noqa: F401
                            net, settings, sign_in)
from test_requests import allowed, ask, google_says  # noqa: F401 - the fixture is used by name
from test_server import DEVICE, FRIEND_DEVICE, PROVIDER, reset_fake


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


def build(**over):
    mcp = create_server(settings(**over), transport=httpx.MockTransport(net))
    return mcp, mcp.http_app(path=MCP_PATH, stateless_http=True)


def current_step(page: str) -> str:
    """The label of the step the step row lights."""
    row = page.split("<ol class=stepper>")[1].split("</ol>")[0]
    now = [li for li in row.split("<li")[1:] if "aria-current=step" in li]
    assert len(now) == 1, row
    return now[0].split("<span class=lbl>")[1].split("</span>")[0]


def save_key(tc: TestClient, key: str = FRIEND_DEVICE):
    return tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/").text), "device_key": key},
                   follow_redirects=False)


# ------------------------------------------------------------ signed out

def test_signed_out_it_is_the_public_home_page():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        resp = tc.get("/")
        privacy = tc.get("/privacy")
    assert resp.status_code == 200 and "set-cookie" not in resp.headers
    assert resp.headers["cache-control"] == "no-store"
    for header in ("content-security-policy", "x-content-type-options", "referrer-policy", "x-frame-options"):
        assert resp.headers.get(header) == privacy.headers.get(header), header
    page = resp.text
    assert "<title>Hydros MCP</title>" in page and "<script" not in page
    # No tagline under the headline: the tiles say what it does.
    assert "<p class=lead>Manage your reef tank with AI</p><ul class=tiles>" in page
    # How it works is a heading of the same size as the headline.
    assert "<h2 class=lead>How it works</h2><ol class=mini>" in page
    assert "can read your HYDROS controller.</span>" in page
    # The third tile: control is optional, and only on the person's word.
    assert "<b>Optional control</b><span>With a write key, your AI can also turn outputs on or off" in page
    assert "only when you ask.</span>" in page and "Read only, unless" not in page
    # Free and open source, and the official API, as two tiles of their own under How it works.
    assert page.count("<ul class=tiles>") == 2
    assert "<b>Free and open source</b><span>MIT licensed, with the <a href='" in page
    assert f"<b>Official HYDROS API</b><span>{app_page.OFFICIAL_API}</span>" in page
    # One button: it signs in, and asks for access if the address isn't on the list.
    assert page.count("<form method=post action='/request/login' class=start>") == 1
    assert f"<b>{app_page.READY}<svg " in page and page.index(app_page.READY) < page.index("class=gsi")
    # Google's own button: its G and its words, as a plain submit button (no Google script).
    assert "<button type=submit class=gsi><svg " in page
    assert f"<span>{app_page.SIGN_IN_BUTTON}</span></button>" in page
    # What happens next, as the five steps, with no step row yet.
    assert "<ol class=stepper>" not in page and page.count("<ol class=mini>") == 1
    for _, label, _ in app_page.STEPS:
        assert f"<span>{label}</span>" in page, label
    # The order: headline, what it does, how it works, free and official, then the button.
    assert (page.index("class=lead") < page.index("<ul class=tiles>") < page.index("How it works")
            < page.index("<ol class=mini>") < page.index("<b>Free and open source</b>")
            < page.index("action='/request/login'") < page.index("Safe and private"))
    # The safety card: three short lines, then one link to the security page.
    card = page.split("<h2>Safe and private</h2>")[1].split("</section>")[0]
    for line in ("<b>Your key stays locked</b> Stored encrypted and never shown to anyone.",
                 "<b>Only your own tank</b> Each person's AI can reach only their own controller.",
                 "<b>Nothing kept</b> Readings pass through and aren't saved. No ads, no tracking."):
        assert line in card, line
    assert card.count("<a ") == 1 and "<a href='/security'>Learn more on the security page</a>" in card
    assert "of the key they saved" not in page
    # The foot: one row of links, then one note that says unofficial and whose names these are.
    foot = page.split("<footer class=foot>")[1].split("</footer>")[0]
    assert page.count("<footer") == 1 and page.count("Unofficial") == 1 and page.count("trademark of CoralVue") == 1
    for link in (">Source on GitHub</a>", "/blob/HEAD/LICENSE'>MIT License</a>", "href='/security'>Security</a>",
                 "href='/privacy'>Privacy</a>", "href='/terms'>Terms</a>"):
        assert link in foot, link
    assert "<b>Unofficial.</b>" in foot and "not affiliated with or endorsed by CoralVue" in foot
    assert "The AI assistants named here belong to their makers." in foot and "Copyright" not in page and "&copy;" not in page
    assert "<nav class=tabs>" not in page and "/admin" not in page


def test_the_page_works_on_a_phone():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        out = tc.get("/").text
        sign_in(tc, FRIEND)
        page = tc.get("/").text
    for text in (out, page):
        assert "<meta name=viewport content='width=device-width,initial-scale=1" in text
    style = page.split("<style>")[1].split("</style>")[0]
    # On a narrow screen the step row keeps only the current step's label, and side by
    # side parts stack.
    narrow = style.split("@media (max-width:30rem)")[1]
    assert ".stepper .lbl{display:none}.stepper .now .lbl{display:block}" in narrow
    # The How it works steps have an arrow between each two, and stay on one row on a phone.
    assert ".mini .arr{position:absolute" in style and out.count("<svg class=arr") == 5
    assert ".mini{flex-wrap:nowrap" in narrow
    # The start line's Google button is the standard one scaled up as a whole.
    assert ".start .gsi{margin:0;height:52px" in style and ".start .gsi svg{width:26px;height:26px}" in style
    # The pictures shrink to fit, one at a time, and nothing scrolls sideways.
    assert "overflow-x:auto" not in style.split(".kw{")[1].split(".picker")[0]
    assert ".slide img{width:100%" in style and "max-width:100%" in style


# ------------------------------------------------------------ staying signed in

def test_signing_in_is_remembered_for_thirty_days_on_this_browser():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        login = tc.get("/setup/login", follow_redirects=False)
        state = login.headers["location"].split("state=")[1].split("&")[0]
        from test_multiuser import fake_id_token, google_codes
        google_codes["remember"] = fake_id_token(FRIEND)
        done = tc.get(f"/setup/callback?code=remember&state={state}", follow_redirects=False)
        assert done.status_code == 303 and done.headers["location"] == "/"
        cookies = done.headers.get_list("set-cookie")
        session = [c for c in cookies if c.startswith(f"{SESSION_COOKIE}=")]
        assert len(session) == 1
        flags = session[0].lower()
        assert f"max-age={SESSION_SECONDS}" in flags and SESSION_SECONDS == 30 * 86400
        assert "path=/;" in flags and "httponly" in flags and "secure" in flags and "samesite=lax" in flags
        # The cookie names who Google verified, signed; it holds no key and is not readable text.
        value = session[0].split("=", 1)[1].split(";")[0]
        assert FRIEND not in value and FRIEND_DEVICE not in value
        # A friend is no admin: no admin session.
        assert not any(c.startswith(f"{OLD_ADMIN_COOKIE}=") and "max-age=0" not in c.lower() for c in cookies)
        # Coming back later lands on their own step, with no new sign-in.
        page = tc.get("/").text
        assert FRIEND in page and current_step(page) == "Device key"


def test_a_tampered_or_old_cookie_is_no_sign_in():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        page = tc.get("/").text
        assert FRIEND in page
    for value in ("not-a-signed-value", "eyJlbWFpbCI6ImZyaWVuZEBleGFtcGxlLmNvbSJ9.forged"):
        with TestClient(app, base_url=BASE) as tc:
            resp = tc.get("/", headers={"cookie": f"{SESSION_COOKIE}={value}"})
            assert app_page.SIGN_IN_BUTTON in resp.text and FRIEND not in resp.text
    with TestClient(app, base_url=BASE) as tc:
        # The setup page's cookie from before is cleared, and is no sign-in here.
        resp = tc.get("/", headers={"cookie": f"{OLD_SESSION_COOKIE}=anything"})
        assert app_page.SIGN_IN_BUTTON in resp.text
        assert any(c.startswith(f"{OLD_SESSION_COOKIE}=") and "max-age=0" in c.lower()
                   for c in resp.headers.get_list("set-cookie"))


def test_signing_out_forgets_the_browser_and_needs_the_form_token():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, OWNER)
        page = tc.get("/").text
        # Without the page's token nothing happens.
        tc.post("/setup/logout", data={"csrf": "x"})
        assert OWNER in tc.get("/").text
        out = tc.post("/setup/logout", data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert out.status_code == 303 and out.headers["location"] == "/"
        gone = out.headers.get_list("set-cookie")
        for name in (SESSION_COOKIE, OLD_ADMIN_COOKIE):
            assert any(c.startswith(f"{name}=") and "max-age=0" in c.lower() for c in gone), name
        assert app_page.SIGN_IN_BUTTON in tc.get("/").text
        assert "Sign in with Google" in tc.get("/admin").text


def test_someone_removed_from_the_list_loses_the_steps_with_their_session():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        assert save_key(tc).status_code == 303
        admin_sign_in(tc, OWNER)
        tc.post("/admin/users/remove", data={"csrf": csrf_of(tc.get("/admin").text), "email": FRIEND})
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        page = tc.get("/").text
        # Signing in again only asks again: the allow-list is read afresh every time.
        assert "name=device_key" not in page and "class=keyline" not in page
        assert save_key(tc).status_code == 403


# ------------------------------------------------------------ where each person stands

def test_each_person_lands_on_their_own_step(as_user, google_says):  # noqa: F811
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        # Asked and waiting.
        assert ask(tc, STRANGER) == "sent"
        page = tc.get("/").text
        assert current_step(page) == "Approval" and request_page.WAITING in page
        assert "name=device_key" not in page
        # Approved: the device key step, with the pictures.
        admin_sign_in(tc, OWNER)
        tc.post("/admin/requests/approve", data={"csrf": csrf_of(tc.get("/admin").text), "email": STRANGER})
        sign_in(tc, STRANGER)
        page = tc.get("/").text
        assert current_step(page) == "Device key" and request_page.ON_THE_LIST in page
        assert app_page.NO_KEY_SAVED in page and "class=kw" in page and "Step 1 of 6" in page
        # Saved: on to connecting, with the controller named and the key never shown.
        saved = save_key(tc)
        assert saved.headers["location"] == "/?msg=saved&step=connect"
        page = tc.get(saved.headers["location"]).text
        assert current_step(page) == "Connect" and app_page.SAVED_NOTE in page
        assert "<b>Friend Tank</b> saved" in page and FRIEND_DEVICE not in page
        assert f"<code>{BASE}/mcp</code>" in page
        assert current_step(tc.get("/").text) == "Connect"
    # Once their assistant has used the key, they land on "Done", all done.
    as_user["email"] = STRANGER
    assert asyncio.run(device_name(mcp))[0]["friendlyName"] == "Friend Tank"
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, STRANGER)
        page = tc.get("/").text
        assert current_step(page) == "Done" and "You're all set." in page
        row = page.split("<ol class=stepper>")[1].split("</ol>")[0]
        assert row.count("class='done'") == 4


def test_a_turned_down_request_says_so(google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        ask(tc, STRANGER)
        admin_sign_in(tc, OWNER)
        tc.post("/admin/requests/decline", data={"csrf": csrf_of(tc.get("/admin").text), "email": STRANGER})
        assert ask(tc, STRANGER) == "declined"
        page = tc.get("/").text
        assert request_page.DECLINED in page and current_step(page) == "Approval"
        assert "name=device_key" not in page and "action='/request/login'" not in page


def test_closed_requests_say_so_before_anyone_asks(google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        tc.post("/admin/requests/open", data={"csrf": csrf_of(tc.get("/admin").text), "open": "no"})
        assert ask(tc, STRANGER) == "closed"
        page = tc.get("/").text
        assert current_step(page) == "Ask" and request_page.CLOSED in page


def test_only_open_steps_can_be_opened_from_the_address():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        # No key yet: connecting and trying aren't open, whatever the address says.
        for step in ("connect", "try", "ask", "approve", "<b>x</b>", ""):
            assert current_step(tc.get("/", params={"step": step}).text) == "Device key", step
        save_key(tc)
        assert current_step(tc.get("/?step=key").text) == "Device key"
        page = tc.get("/?step=try").text
        assert current_step(page) == "Done"
        # Every step before the one shown is ticked, even one skipped over.
        row = page.split("<ol class=stepper>")[1].split("</ol>")[0]
        assert row.count("class='done'") == 4
        assert current_step(tc.get("/?step=ask").text) == "Connect"
        # Steps that can be revisited are links; the others are not.
        row = tc.get("/").text.split("<ol class=stepper>")[1].split("</ol>")[0]
        assert "href='/?step=key'" in row and "href='/?step=try'" in row
        assert "href='/?step=ask'" not in row and "href='/?step=approve'" not in row


def test_what_the_page_says_comes_only_from_fixed_codes():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        plain = tc.get("/").text
        for code, (_, words) in request_page.OUTCOMES.items():
            assert words in tc.get("/", params={"r": code}).text, code
            assert words not in plain
        for crafted in ("<script>alert(1)</script>", "You have won", "sent<b>", "saved"):
            assert tc.get("/", params={"r": crafted, "msg": crafted}).text == plain
        sign_in(tc, FRIEND)
        mine = tc.get("/").text
        assert tc.get("/", params={"msg": "<script>x</script>", "r": "You have won"}).text.replace(
            csrf_of(mine), "") == mine.replace(csrf_of(mine), "")


# ------------------------------------------------------------ saving and deleting a key

def test_a_refused_key_stays_on_the_key_step_and_is_never_shown_back():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        bad = tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/").text),
                                          "device_key": "device_WRONG_TESTONLY"})
        assert bad.status_code == 400 and app_page.KEY_REFUSED.replace("'", "&#x27;") in bad.text
        assert "device_WRONG_TESTONLY" not in bad.text
        assert current_step(bad.text) == "Device key" and "name=device_key" in bad.text


def test_saving_and_deleting_a_key(caplog):
    _, app = build()
    with caplog.at_level(logging.INFO), TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        assert save_key(tc).status_code == 303
        page = tc.get("/?step=key").text
        # Delete asks once more first, on the page itself.
        assert "<b>Friend Tank</b>" in page and "href='/?step=key&amp;del=1#del'" in page
        assert "/setup/key/delete" not in page
        page = tc.get("/?step=key&del=1").text
        assert app_page.DELETE_ASK in page and f">{app_page.DELETE_BUTTON}</button>" in page
        assert FRIEND_DEVICE not in page
        gone = tc.post("/setup/key/delete", data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert gone.headers["location"] == "/?msg=deleted"
        page = tc.get(gone.headers["location"]).text
        assert "Your device key is deleted" in page and current_step(page) == "Device key"
    # The log says something happened and nothing about who or which key.
    for record in caplog.records:
        if not record.name.startswith("hydros_mcp"):
            continue  # the test client's own request log
        text = record.getMessage() + repr(getattr(record, "fields", ""))
        assert FRIEND not in text and FRIEND_DEVICE not in text and "Friend Tank" not in text


def test_old_setup_links_lead_to_the_app_page():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        for path, where in (("/setup", "/?view=setup"), ("/setup?msg=saved", "/?view=setup&msg=saved"),
                            ("/setup?msg=<b>x</b>", "/?view=setup"), ("/guide", "/"), ("/request", "/")):
            r = tc.get(path, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] == where, path


# ------------------------------------------------------------ the admin tab

def test_only_admins_see_the_admin_tab():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        page = tc.get("/").text
        assert "<nav class=tabs>" not in page and "/admin" not in page
        assert "Sign in with Google" in tc.get("/admin").text  # no admin session either
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, OWNER)
        # An admin opens on the Admin tab; My setup is one tap away.
        r = tc.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin"
        page = tc.get("/?view=setup").text
        tabs = page.split("<nav class=tabs>")[1].split("</nav>")[0]
        assert "<a href='/?view=setup' aria-current=page>My setup</a>" in tabs and "<a href='/admin'>Admin</a>" in tabs
        # Any other address on the app page stays there.
        assert "<a href='/admin'>Admin</a>" in tc.get("/?step=key").text
        # One sign-in opens the admin tab too.
        admin = tc.get("/admin").text
        assert "<a href='/admin' aria-current=page>Admin</a>" in admin and "Access requests" in admin


def test_the_admin_tab_is_not_granted_by_anything_on_the_page():
    _, app = build(admin_emails=[OWNER])
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        for path in ("/?step=admin", "/?admin=1"):
            assert "<nav class=tabs>" not in tc.get(path).text
        assert "Access requests" not in tc.get("/admin").text


def test_nothing_secret_is_on_the_page():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, OWNER)
        save_key(tc, DEVICE)
        for path in ("/?view=setup", "/?step=key", "/?step=key&k=6", "/?step=connect",
                     "/?step=connect&app=claude", "/?step=try"):
            page = tc.get(path).text
            for secret in (DEVICE, PROVIDER, "s" * 48, "test-secret", FRIEND):
                assert secret not in page, (path, secret)
            # The one script is the page's own Copy buttons, from this site; nothing inline.
            assert page.count("<script") == 1 and app_page.SCRIPT_TAG in page, path
            assert not re.search(r"javascript:|\son[a-z]+=", page), path
            # Copy buttons hold only addresses and questions, never a key.
            for value in re.findall(r"data-copy='([^']*)'", page):
                assert DEVICE not in value and PROVIDER not in value, path


def test_leaving_deletes_the_key_and_the_place_on_the_list():
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        assert save_key(tc).status_code == 303
        page = tc.get("/?view=setup").text
        assert "href='/?leave=1#leave'" in page and "/setup/leave" not in page
        page = tc.get("/?leave=1").text
        assert app_page.LEAVE_ASK in page
        gone = tc.post("/setup/leave", data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert gone.headers["location"] == "/?msg=left"
        assert SESSION_COOKIE in gone.headers.get("set-cookie", "")
        home = tc.get(gone.headers["location"]).text
        assert app_page.LEFT_NOTE in home and "name=device_key" not in home
    assert not allowed(mcp, FRIEND)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        page = tc.get("/?view=setup").text
        # Signed in again, they're back at the start: no key, not on the list.
        assert "Friend Tank" not in page and current_step(page) in ("Ask", "Approval")


def test_admins_are_not_offered_leaving():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        page = tc.get("/?view=setup&leave=1").text
        assert app_page.LEAVE_BUTTON not in page
        r = tc.post("/setup/leave", data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/?view=setup"


def test_every_page_has_a_home_link_skip_link_and_main_landmark():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        for path in ("/", "/privacy", "/security", "/terms"):
            page = tc.get(path).text
            assert "<a href='/' class=home aria-label='Hydros MCP home'>" in page, path
            assert "<a class=skip href='#main'>" in page and "<main id=main>" in page, path
            assert "<meta name=description" in page and "og:image" in page, path


# ------------------------------------------------------------ the approval email's page

def test_welcome_page_has_one_google_button_and_sends_the_signed_in_on():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        page = tc.get(app_page.WELCOME_PATH)
        assert page.status_code == 200
        text = page.text
        assert app_page.WELCOME_HEADING in text and app_page.WELCOME_READY in text
        # One form, the app page's own sign-in: nothing typed, nothing read.
        assert text.count("<form method=post") == 1
        assert f"<form method=post action='{request_page.REQUEST_PATH}/login' class=start>" in text
        assert "<input" not in text.split("<form method=post")[1].split("</form>")[0]
        assert "class=gsi" in text
        # Already signed in: straight on to their own step.
        sign_in(tc, FRIEND)
        on = tc.get(app_page.WELCOME_PATH, follow_redirects=False)
        assert on.status_code == 303 and on.headers["location"] == "/?view=setup"
