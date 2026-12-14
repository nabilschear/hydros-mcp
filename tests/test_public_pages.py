"""The public home page (/) and privacy policy (/privacy) that Google's Branding page links to."""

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
    assert "read-only" in page
    assert "href='/privacy'" in page and "href='/setup'" in page
    assert f"href='{DEFAULT_SOURCE_URL}'" in page


def test_pages_say_what_the_server_can_change():
    with TestClient(app_for(), base_url=BASE) as tc:
        home, privacy = tc.get("/").text, tc.get("/privacy").text
    assert "write access" in home and "override an output" in home
    assert "What the server reads and changes" in privacy and "switch the operating mode" in privacy
    assert "never makes a change on its own" in privacy
    with TestClient(app_for(write_tools=False), base_url=BASE) as tc:
        home, privacy = tc.get("/").text, tc.get("/privacy").text
    assert "It can't change outputs, modes or settings" in home and "write access" not in home
    assert "The server never changes anything on your controller." in privacy
    assert "write access" not in privacy


def test_setup_page_explains_key_access():
    from test_multiuser import FRIEND, sign_in

    with TestClient(app_for(), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        page = tc.get("/setup").text
    assert "Read only</b> is the safe choice" in page and "write access" in page
    with TestClient(app_for(write_tools=False), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        page = tc.get("/setup").text
    assert "is all this server uses" in page and "write access" not in page


def test_privacy_page_covers_what_is_kept_and_how_to_delete_it():
    with TestClient(app_for(), base_url=BASE) as tc:
        page = tc.get("/privacy").text
    for words in ("email address", "device key", "encrypted", "Deleting your data",
                  "Nothing is sold", f"{DEFAULT_SOURCE_URL}/issues"):
        assert words in page, words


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
        assert tc.get("/healthz").json() == {"ok": True}


def test_public_pages_only_on_the_signed_in_server():
    local = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                     host="127.0.0.1", storage="memory")
    with TestClient(create_server(local).http_app(path="/mcp", stateless_http=True)) as tc:
        assert tc.get("/privacy").status_code == 404
