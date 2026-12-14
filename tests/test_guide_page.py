"""The setup guide at /guide: public, static, and in step with the pages it describes."""

from __future__ import annotations

from importlib.resources import files

import httpx2 as httpx
from starlette.testclient import TestClient

from hydros_mcp import guide_page
from hydros_mcp.config import DEFAULT_SOURCE_URL, MCP_PATH, Settings
from hydros_mcp.server import create_server

from test_multiuser import BASE, OWNER, net, settings
from test_server import DEVICE, PROVIDER


def app_for(**over):
    return create_server(settings(**over), transport=httpx.MockTransport(net)).http_app(
        path=MCP_PATH, stateless_http=True)


def page(path="/guide", **over) -> str:
    with TestClient(app_for(**over), base_url=BASE) as tc:
        resp = tc.get(path)
        assert resp.status_code == 200, path
        return resp.text


def test_guide_is_public_static_and_looks_like_the_other_pages():
    with TestClient(app_for(), base_url=BASE) as tc:
        resp = tc.get("/guide", headers={"cookie": "hydros_setup=anything"})
        home = tc.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert "set-cookie" not in resp.headers
    # Same shell as the home page: same security headers, same logo, same styles.
    for header in ("content-security-policy", "x-content-type-options", "referrer-policy"):
        assert resp.headers.get(header) == home.headers.get(header), header
    assert "default-src 'none'" in resp.headers["content-security-policy"]
    assert "<h1>Hydros MCP setup guide</h1>" in resp.text
    assert "/logo.svg" in resp.text or "/logo.png" in resp.text
    assert resp.text.split("<style>")[1].split("</style>")[0] == home.text.split("<style>")[1].split("</style>")[0]
    assert "<script" not in resp.text


def test_home_page_links_to_the_guide():
    assert "href='/guide'" in page("/")
    assert "href='/guide'" in page("/", write_tools=False)


def test_unofficial_line_is_on_the_home_page_and_the_guide():
    for path in ("/", "/guide"):
        for over in ({}, {"write_tools": False}):
            text = page(path, **over)
            assert "<b>Unofficial.</b>" in text, path
            assert "not affiliated with, made by or endorsed by CoralVue" in text, path


def test_every_address_comes_from_the_base_url_setting():
    text = page()
    assert f"{BASE}/setup" in text and f"<code>{BASE}/mcp</code>" in text and f"{BASE}/privacy" in text
    # Another domain is one setting, with or without a trailing slash.
    moved = page(base_url="https://reef.example.org/")
    assert "<code>https://reef.example.org/mcp</code>" in moved
    assert "https://reef.example.org/setup" in moved and "https://reef.example.org/privacy" in moved
    assert BASE not in moved and "run.app" not in moved
    assert "//mcp" not in moved.replace("https://", "")


def test_addresses_are_built_in_one_place():
    a = guide_page.addresses(settings(base_url="https://reef.example.org/"))
    assert a == {
        "home": "https://reef.example.org/",
        "guide": "https://reef.example.org/guide",
        "setup": "https://reef.example.org/setup",
        "connector": "https://reef.example.org/mcp",
        "privacy": "https://reef.example.org/privacy",
    }
    assert settings(base_url="https://reef.example.org/").site == "https://reef.example.org"
    assert Settings(provider_key=PROVIDER, device_key=None).site == ""


def test_guide_names_the_provider_the_app_lists(monkeypatch):
    # This project's own listing is the default, as the HYDROS app shows it.
    assert "pick <b>HYDROS MCP</b> from the list of providers" in page()
    assert "pick this server's provider" not in page()
    # A copy with its own provider key names its own.
    named = page(provider_name="  Reef   Helper <b>  ")
    assert "pick <b>Reef Helper &lt;b&gt;</b> from the list of providers" in named
    assert "HYDROS MCP</b>" not in named and "pick this server's provider" not in named
    # Set to nothing, the guide names none.
    unnamed = page(provider_name="")
    assert "pick this server's provider from the list of providers" in unnamed
    assert "HYDROS MCP</b>" not in unnamed

    monkeypatch.setenv("HYDROS_PROVIDER_KEY", PROVIDER)
    monkeypatch.delenv("PROVIDER_NAME", raising=False)
    assert Settings.from_env().provider_name == "HYDROS MCP"
    monkeypatch.setenv("PROVIDER_NAME", "  Reef Helper ")
    assert Settings.from_env().provider_name == "Reef Helper"
    monkeypatch.setenv("PROVIDER_NAME", "")
    assert Settings.from_env().provider_name == ""


def test_guide_walks_the_app_screens_as_they_are_labelled():
    for text in (page(), page(write_tools=False)):
        for words in ("<b>Device Properties</b>", "<b>Manage Device Keys</b>", "Manage API Keys",
                      "<b>Issue Device Key</b>", "<b>Key Name</b>", "<b>Permissions</b>",
                      "<b>Read only</b>", "<b>Issue Key</b>", "Read &amp; write"):
            assert words in text, words


def test_guide_follows_the_write_tools_setting():
    on = page()
    assert "Letting Claude change things" in on and "this server has no switch of its own" in on
    assert "this device key is read-only" in on
    # The switch is gone: the key's access is the whole choice.
    for words in ("Allow changes", "Switch changes off", "unticked", "Changes are switched off"):
        assert words not in on, words
    off = page(write_tools=False)
    assert "This server only reads" in off
    for words in ("Letting Claude change things", "write access", "this device key is read-only",
                  "no switch of its own"):
        assert words not in off, words
    # Either way the first key is a Read only one.
    assert "<b>Read only</b>" in on and "<b>Read only</b>" in off


def test_guide_quotes_what_the_server_really_says():
    """The guide repeats button names and messages from other modules. If one of
    them changes there, change it in guide_page.py too."""
    package = files("hydros_mcp")
    for module, quotes in guide_page.QUOTED.items():
        source = package.joinpath(module).read_text()
        for words in quotes:
            assert words in source, f"{module} no longer says {words!r}; update guide_page.py"
    text = page()
    for quotes in guide_page.QUOTED.values():
        for words in quotes:
            assert words in text, words


def test_guide_shows_no_personal_or_deployment_details():
    text = page()
    for secret in (OWNER, "friend@example.com", PROVIDER, DEVICE, "s" * 48, "test-secret",
                   "test.apps.googleusercontent.com"):
        assert secret not in text


def test_guide_links_to_the_issues_page_of_the_source():
    assert f"href='{DEFAULT_SOURCE_URL}/issues'" in page()
    assert "https://github.com/someone/hydros-mcp/issues" in page(source_url="https://github.com/someone/hydros-mcp/")


def test_guide_only_on_the_signed_in_server():
    local = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                     host="127.0.0.1", storage="memory")
    with TestClient(create_server(local).http_app(path=MCP_PATH, stateless_http=True)) as tc:
        assert tc.get("/guide").status_code == 404
