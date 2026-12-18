"""The public home page (/, the app page signed out) and privacy policy (/privacy) that
Google's Branding page links to."""

from __future__ import annotations

import httpx2 as httpx
from starlette.testclient import TestClient

from hydros_mcp.config import DEFAULT_SOURCE_URL, Settings
from hydros_mcp.server import create_server

from test_multiuser import BASE, OWNER, net, settings
from test_server import DEVICE, PROVIDER


def app_for(**over):
    return create_server(settings(**over), transport=httpx.MockTransport(net)).http_app(
        path="/mcp", stateless_http=True)


def test_home_and_privacy_are_public_with_security_headers():
    with TestClient(app_for(), base_url=BASE) as tc:
        for path in ("/", "/privacy"):
            resp = tc.get(path, follow_redirects=False)
            assert resp.status_code == 200, path
            assert resp.headers["content-type"].startswith("text/html")
            assert "frame-ancestors 'none'" in resp.headers["content-security-policy"]
            assert resp.headers["x-frame-options"] == "DENY"
            assert resp.headers["x-content-type-options"] == "nosniff"
            assert "set-cookie" not in resp.headers


def test_home_page_links_privacy_setup_and_source():
    with TestClient(app_for(), base_url=BASE) as tc:
        page = tc.get("/").text
    assert "Optional control" in page and "Sign in with Google" in page
    assert "href='/privacy'>Privacy</a>" in page and "href='/security'>Security</a>" in page
    assert f"href='{DEFAULT_SOURCE_URL}'" in page


def test_pages_say_what_the_server_can_change():
    with TestClient(app_for(), base_url=BASE) as tc:
        home, privacy = tc.get("/").text, tc.get("/privacy").text
    assert "With a write key" in home and "turn outputs on or off and switch modes" in home
    assert "What the server reads and changes" in privacy and "switch the operating mode" in privacy
    assert "never makes a change on its own" in privacy
    with TestClient(app_for(write_tools=False), base_url=BASE) as tc:
        home, privacy = tc.get("/").text, tc.get("/privacy").text
    assert "<b>Read only</b>" in home and "It can't change outputs, modes or settings" in home
    assert "write key" not in home and "Optional control" not in home
    assert "The server never changes anything on your controller." in privacy
    assert "write access" not in privacy


def test_setup_page_explains_key_access():
    from test_multiuser import FRIEND, sign_in

    with TestClient(app_for(), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        page = tc.get("/?step=key&k=9").text
    assert "The safe pick" in page and "<b>Read &amp; write</b>" in page and "write access" in page
    with TestClient(app_for(write_tools=False), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        page = tc.get("/?step=key&k=9").text
    assert "That's all this server uses" in page and "Read &amp; write" not in page


def test_privacy_page_covers_what_is_kept_and_how_to_delete_it():
    with TestClient(app_for(), base_url=BASE) as tc:
        page = tc.get("/privacy").text
    for words in ("email address", "device key", "encrypted", "Deleting your data",
                  "Nothing is sold", f"{DEFAULT_SOURCE_URL}/issues"):
        assert words in page, words


def test_privacy_page_says_changes_are_logged_and_limited_only_when_they_can_be_made():
    with TestClient(app_for(), base_url=BASE) as tc:
        page = tc.get("/privacy").text
    for words in ("written to the server's log", "a keyed hash", "not its name", "limits how many",
                  "Changes sent to a controller are logged too"):
        assert words in page, words
    assert "stores none of it" not in page
    with TestClient(app_for(write_tools=False), base_url=BASE) as tc:
        page = tc.get("/privacy").text
    assert "written to the server's log" not in page and "logged too" not in page


def test_pages_show_no_personal_or_deployment_details():
    with TestClient(app_for(), base_url=BASE) as tc:
        pages = tc.get("/").text + tc.get("/privacy").text
    for secret in (OWNER, "friend@example.com", PROVIDER, DEVICE, "s" * 48, "test-secret",
                   "test.apps.googleusercontent.com"):
        assert secret not in pages


def test_source_url_can_point_at_a_fork_but_must_be_https():
    with TestClient(app_for(source_url="https://github.com/someone/hydros-mcp/"), base_url=BASE) as tc:
        page = tc.get("/privacy").text
    assert "https://github.com/someone/hydros-mcp/issues" in page
    with TestClient(app_for(source_url="javascript:alert(1)"), base_url=BASE) as tc:
        page = tc.get("/").text
    assert "javascript:" not in page and DEFAULT_SOURCE_URL in page


def test_mcp_endpoint_and_oauth_routes_still_work_beside_the_home_page():
    with TestClient(app_for(), base_url=BASE) as tc:
        assert tc.post("/mcp", json={}).status_code == 401
        assert tc.get("/.well-known/oauth-authorization-server").status_code == 200
        assert tc.get("/healthz").json()["ok"] is True


def test_public_pages_only_on_the_signed_in_server():
    local = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                     host="127.0.0.1", storage="memory")
    with TestClient(create_server(local).http_app(path="/mcp", stateless_http=True)) as tc:
        assert tc.get("/privacy").status_code == 404


# ------------------------------------------------------------------- logo


def test_logo_files_are_served_by_the_app_itself():
    from importlib.resources import files

    static = files("hydros_mcp").joinpath("static")
    svg, png = static.joinpath("logo.svg").read_bytes(), static.joinpath("logo.png").read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and svg.lstrip().startswith(b"<svg")
    # Nothing in the drawing may load from, or link to, another host.
    assert b"href" not in svg and b"<script" not in svg and b"<image" not in svg
    with TestClient(app_for(), base_url=BASE) as tc:
        for path, kind, body in (("/logo.svg", "image/svg+xml", svg), ("/logo.png", "image/png", png),
                                 ("/favicon.ico", "image/png", png),
                                 ("/apple-touch-icon.png", "image/png", png)):
            resp = tc.get(path, follow_redirects=False)
            assert resp.status_code == 200, path
            assert resp.headers["content-type"].startswith(kind), path
            assert resp.content == body, path
            assert resp.headers["x-content-type-options"] == "nosniff"
            assert "default-src 'none'" in resp.headers["content-security-policy"]
            assert "set-cookie" not in resp.headers


def test_every_page_shows_the_logo_and_a_tab_icon():
    from test_admin import admin_sign_in
    from test_multiuser import FRIEND, sign_in

    def check(resp, path):
        assert resp.status_code == 200, path
        page = resp.text
        assert "<img src='/logo.svg'" in page, path
        assert "<link rel=icon type='image/svg+xml' href='/logo.svg'>" in page, path
        assert "<link rel=icon type='image/png' sizes='512x512' href='/logo.png'>" in page, path
        assert "<link rel=apple-touch-icon href='/logo.png'>" in page, path
        # Images come only from the server's own address; nothing else is loosened.
        csp = resp.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "img-src 'self'" in csp, path
        for other in ("http://", "https://", "//"):
            assert f"src='{other}" not in page and f'src="{other}' not in page, path

    with TestClient(app_for(), base_url=BASE) as tc:
        for path in ("/", "/privacy"):
            check(tc.get(path, follow_redirects=False), path)
        sign_in(tc, FRIEND)
        check(tc.get("/"), "/ signed in")
    with TestClient(app_for(), base_url=BASE) as tc:
        admin_sign_in(tc, OWNER)
        check(tc.get("/admin"), "/admin")


async def test_server_tells_clients_its_icon_only_when_it_has_a_public_address():
    from fastmcp import Client

    from test_server import make_server

    signed_in = create_server(settings(), transport=httpx.MockTransport(net))
    async with Client(signed_in) as c:
        info = c.server_info
    assert [(i.src, i.mime_type) for i in info.icons] == [
        (f"{BASE}/logo.svg", "image/svg+xml"), (f"{BASE}/logo.png", "image/png")]
    assert info.website_url == BASE
    async with Client(make_server()) as c:
        info = c.server_info
    assert not info.icons and not info.website_url


def test_contact_address_shows_only_when_set_and_only_a_plain_address():
    paths = ("/", "/privacy", "/guide", "/request")
    with TestClient(app_for(), base_url=BASE) as tc:
        for path in paths:
            assert "mailto:" not in tc.get(path).text, path
    # The foot of every page links it as Contact; the privacy policy also spells it out.
    with TestClient(app_for(contact_email=" reef-help@example.org "), base_url=BASE) as tc:
        for path in paths:
            assert "<a href='mailto:reef-help@example.org'>Contact</a>" in tc.get(path).text, path
        assert "<a href='mailto:reef-help@example.org'>reef-help@example.org</a>" in tc.get("/privacy").text
    # Anything that isn't one plain address is left out, so it can't put markup on a page.
    for bad in ("not an address", "a@b", "x@example.org, y@example.org", "x@example.org'><b>",
                "<script>@example.org", "x" * 300 + "@example.org"):
        with TestClient(app_for(contact_email=bad), base_url=BASE) as tc:
            for path in paths:
                text = tc.get(path).text
                assert "mailto:" not in text and "<b>'" not in text, (bad, path)


def test_contact_address_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)
    assert Settings.from_env().contact_email == ""
    monkeypatch.setenv("CONTACT_EMAIL", " reef-help@example.org ")
    assert Settings.from_env().contact_email == "reef-help@example.org"


def test_pages_speak_of_your_assistant_and_say_who_gets_the_answers():
    for over in ({}, {"write_tools": False}):
        with TestClient(app_for(**over), base_url=BASE) as tc:
            home, privacy = tc.get("/").text, tc.get("/privacy").text
        assert "Claude, ChatGPT, Gemini and others can read your HYDROS controller" in home
        assert "your AI assistant" in home and "your AI assistant" in privacy
        # Whichever assistant someone connects, its maker receives what the server answers.
        assert "<b>The company behind your AI assistant</b>" in privacy
        for maker in ("Anthropic for Claude", "OpenAI for ChatGPT", "Google for Gemini"):
            assert maker in privacy, maker
        assert "under the terms of your own account with it" in privacy
        assert "Sign-in records for your AI assistant" in privacy


def test_security_page_is_public_and_linked_from_every_page():
    with TestClient(app_for(), base_url=BASE) as tc:
        resp = tc.get("/security", follow_redirects=False)
        home = tc.get("/").text
    assert resp.status_code == 200 and "set-cookie" not in resp.headers
    assert "frame-ancestors 'none'" in resp.headers["content-security-policy"]
    page = resp.text
    for words in ("Who can get in", "Google sign-in", "device key", "Copy buttons"):
        assert words in page, words
    assert f"href='{DEFAULT_SOURCE_URL}'" in page and "href='/privacy'" in page
    # The app page's footer links it beside the privacy policy.
    assert "<a href='/security'>Security</a><a href='/privacy'>Privacy</a>" in home
    for secret in (PROVIDER, DEVICE, OWNER):
        assert secret not in page


def test_security_page_says_read_only_when_the_server_cant_change_things():
    with TestClient(app_for(write_tools=False), base_url=BASE) as tc:
        page = tc.get("/security").text
    assert "never changes anything on your controller" in page
    assert "write key" not in page


def test_home_page_says_how_it_is_kept_safe():
    with TestClient(app_for(), base_url=BASE) as tc:
        home = tc.get("/").text
    card = home.split("<h2>Safe and private</h2>")[1].split("</section>")[0]
    assert "Stored encrypted" in card and "Only your own tank" in card
    # One link, to the security page; the privacy policy is in the footer.
    assert "<a href='/security'>Learn more on the security page</a>" in card and "href='/privacy'" not in card


def test_the_only_script_is_the_sites_own_copy_buttons():
    with TestClient(app_for(), base_url=BASE) as tc:
        js = tc.get("/copy.js")
        home = tc.get("/")
    assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
    assert "navigator.clipboard" in js.text and "data-copy" in js.text
    # Nothing in it sends anything anywhere.
    for words in ("fetch(", "XMLHttpRequest", "sendBeacon", "http", "eval(", "innerHTML"):
        assert words not in js.text, words
    csp = home.headers["content-security-policy"]
    assert "script-src 'self';" in csp


def test_terms_page_is_public_short_and_linked():
    with TestClient(app_for(), base_url=BASE) as tc:
        resp = tc.get("/terms", follow_redirects=False)
        home = tc.get("/").text
    assert resp.status_code == 200 and "set-cookie" not in resp.headers
    page = resp.text
    for words in ("no warranty", "Not CoralVue", "Access can end", "your call", "href='/privacy'"):
        assert words in page, words
    assert "without the controller's usual safety checks" in page
    assert "<a href='/terms'>Terms</a>" in home
    for secret in (PROVIDER, DEVICE, OWNER):
        assert secret not in page


def test_terms_page_for_a_read_only_server_says_nothing_about_changes():
    with TestClient(app_for(write_tools=False), base_url=BASE) as tc:
        page = tc.get("/terms").text
    assert "write-access" not in page and "can be wrong" in page


def test_robots_keeps_search_engines_to_the_public_pages():
    with TestClient(app_for(), base_url=BASE) as tc:
        resp = tc.get("/robots.txt")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/plain")
    assert "Disallow: /\n" in resp.text and "Allow: /privacy" in resp.text and "Allow: /terms" in resp.text


def test_privacy_page_opens_with_a_short_summary_and_says_how_to_leave():
    with TestClient(app_for(), base_url=BASE) as tc:
        page = tc.get("/privacy").text
    summary = page.split("<div class=summary>")[1].split("</div>")[0]
    assert "aren't saved" in summary and "encrypted" in summary
    assert "Leave this server" in page


def test_pages_say_who_made_the_project_and_who_runs_this_server():
    # The author is always named; who runs a server comes from OPERATOR_NAME, and only a plain name.
    said = {
        "": "made by Nabil Schear. This server is run by an individual (the",
        "Nabil Schear": "made and run by Nabil Schear, an individual (the",
        "  Sam   Reef ": "made by Nabil Schear. This server is run by Sam Reef, an individual (the",
        "<b>Sam</b>": "This server is run by an individual (the",
        "S" * 61: "This server is run by an individual (the",
    }
    for name, words in said.items():
        with TestClient(app_for(operator_name=name), base_url=BASE) as tc:
            for path in ("/privacy", "/security"):
                page = tc.get(path).text
                assert "a free, open source project for the HYDROS community" in page, (name, path)
                assert words in page, (name, path)
                assert "<b>Sam</b>" not in page and "few friends" not in page and "a few people" not in page


def test_operator_name_comes_from_the_environment(monkeypatch):
    for key, value in (("HYDROS_PROVIDER_KEY", PROVIDER), ("OPERATOR_NAME", "Sam Reef")):
        monkeypatch.setenv(key, value)
    assert Settings.from_env().operator_name == "Sam Reef"
    monkeypatch.delenv("OPERATOR_NAME")
    assert Settings.from_env().operator_name == ""


def test_security_page_opens_with_a_summary_and_one_picture_with_details_folded():
    with TestClient(app_for(), base_url=BASE) as tc:
        page = tc.get("/security").text
    summary = page.split("<div class=summary><b>TL;DR</b>")[1].split("</div>")[0]
    assert "Kept, encrypted" in summary and "Never kept" in summary and summary.count("<li>") <= 4
    # The picture: you, your AI assistant, this server, CoralVue, drawn by the page itself.
    assert page.count("<figure class=flow ") == 1 and "<img" not in page.split("<figure")[1].split("</figure>")[0]
    picture = page.split("<figure class=flow ")[1].split("</figure>")[0]
    boxes = ["<b>You</b>", "<b>Your AI assistant</b>", "<b>Hydros MCP</b>", "<b>CoralVue's HYDROS API</b>"]
    assert [picture.index(box) for box in boxes] == sorted(picture.index(box) for box in boxes)
    assert "Kept, encrypted</span> your email address and your device key" in picture
    assert "Not kept</span> your tank's readings" in picture and picture.count("HTTPS") == 2
    # Summary first, then the picture, then the detail, folded until someone opens it.
    assert (page.index("TL;DR") < page.index("The big picture") < page.index("<figure class=flow ")
            < page.index("<details><summary>Details</summary>") < page.index("Who can get in"))
    assert "<details open" not in page


def test_privacy_page_lists_what_is_kept_in_one_table():
    with TestClient(app_for(), base_url=BASE) as tc:
        page = tc.get("/privacy").text
    summary = page.split("<div class=summary><b>TL;DR</b>")[1].split("</div>")[0]
    assert summary.count("<li>") == 4 and "Never sold" in summary
    table = page.split("<table class=rows>")[1].split("</table>")[0]
    for kept in ("email address", "request for access", "device key", "Sign-in records for your AI assistant",
                 "Cookies"):
        assert kept.lower() in table.lower(), kept
    assert "UTC" not in page
