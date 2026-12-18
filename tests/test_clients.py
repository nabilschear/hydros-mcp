"""Which AI assistants may finish a sign-in: the return addresses the server accepts.

The list in clients.py is what stands between a person's sign-in and a
stranger's site, so these tests pin both sides: every known assistant gets
through, with the addresses it really sends, and nothing else does.
"""

from __future__ import annotations

import httpx2 as httpx
import pytest
from fastmcp.server.auth.redirect_validation import validate_redirect_uri
from starlette.testclient import TestClient

from hydros_mcp import clients
from hydros_mcp.config import MCP_PATH, Settings
from hydros_mcp.server import create_server

from test_multiuser import BASE, net, settings
from test_server import PROVIDER

# What each AI assistant sends as its return address when it signs someone in:
# every address of its registration, as its maker documents them or as people
# who connected servers to it report. The ids in the paths are made up.
SENDS = {
    "Claude": ["https://claude.ai/api/mcp/auth_callback", "https://claude.com/api/mcp/auth_callback"],
    "ChatGPT": ["https://chatgpt.com/connector_platform_oauth_redirect",
                "https://chatgpt.com/connector/oauth/AbC123_made-up"],
    "Gemini": ["https://oauth-redirect.googleusercontent.com/r/"
               "user_bound_custom-mcp-000000000000000000000-hydros-mcp-test_a_run_app"],
    "Mistral": ["https://callback.mistral.ai/v1/integrations_auth/oauth2_callback"],
    "Perplexity": ["https://www.perplexity.ai/rest/connections/oauth_callback",
                   "https://enterprise.perplexity.ai/rest/connections/oauth_callback"],
    "Grok": ["https://grok.com/connectors-oauth-exchange-code/"],
    "Grok, without the closing slash": ["https://grok.com/connectors-oauth-exchange-code"],
    "Microsoft Copilot Studio": ["https://global.consent.azure-apim.net/redirect/"
                                 "cr000-5fhydros-5f00000000000000"],
    "Cursor": ["cursor://anysphere.cursor-mcp/oauth/callback",
               "https://www.cursor.com/agents/mcp/oauth/callback", "http://localhost:53124/callback"],
    # VS Code registers all four at once; one refused would refuse the lot.
    "VS Code": ["https://insiders.vscode.dev/redirect", "https://vscode.dev/redirect",
                "http://127.0.0.1/", "http://127.0.0.1:33418/"],
    # Desktop and command-line tools listen on the person's own computer.
    "this computer": ["http://localhost:8976/oauth/callback", "http://127.0.0.1:41000/callback",
                      "http://[::1]:41000/callback", "http://localhost/callback"],
}

# Addresses that must never receive a sign-in, each a way a stranger might try.
STRANGERS = [
    "https://evil.example/callback",
    "https://evil.example/api/mcp/auth_callback",
    # A look-alike host, a host that only starts or ends like a known one.
    "https://claude.ai.evil.example/api/mcp/auth_callback",
    "https://evilclaude.ai/api/mcp/auth_callback",
    "https://chatgpt.com.evil.example/connector/oauth/x",
    "https://sub.chatgpt.com/connector/oauth/x",
    # A known host, but another path on it.
    "https://chatgpt.com/share/anything",
    "https://chatgpt.com/",
    "https://claude.ai/api/mcp/auth_callback/extra",
    "https://grok.com/connectors-oauth-exchange-code/elsewhere",
    "https://grok.com/connectors",
    "https://www.perplexity.ai/rest/connections/other",
    "https://vscode.dev/redirect/elsewhere",
    # Google's shared host: any project can have an address there, by its project name.
    "https://oauth-redirect.googleusercontent.com/r/some-project-id",
    "https://oauth-redirect.googleusercontent.com/r/",
    # Plain http to a known host, and a known host hidden in the user part or the path.
    "http://claude.ai/api/mcp/auth_callback",
    "http://chatgpt.com/connector_platform_oauth_redirect",
    "https://claude.ai@evil.example/api/mcp/auth_callback",
    "http://localhost@evil.example/callback",
    "https://evil.example/https://claude.ai/api/mcp/auth_callback",
    # Stepping out of an allowed path.
    "https://chatgpt.com/connector/oauth/../../share/x",
    "https://global.consent.azure-apim.net/redirect/../other",
    # A name that only looks local, and schemes that run code or read files.
    "http://localhost.evil.example/callback",
    "http://192.168.1.10:8080/callback",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "cursor://someone.else/oauth/callback",
    "vscode://anything/callback",
]


def allowed(address: str, extra=()) -> bool:
    return validate_redirect_uri(address, clients.allowed_redirects(extra))


def test_every_known_assistant_gets_through_with_the_addresses_it_sends():
    for name, addresses in SENDS.items():
        for address in addresses:
            assert allowed(address), (name, address)
    # Every AI assistant on the list is covered here, so a new one comes with its example.
    assert set(clients.KNOWN) <= set(SENDS)


def test_nothing_else_gets_through():
    for address in STRANGERS:
        assert not allowed(address), address


def test_the_list_is_narrow_by_construction():
    patterns = clients.allowed_redirects()
    assert len(patterns) == len(set(patterns))
    for pattern in patterns:
        scheme, rest = pattern.split("://", 1)
        host, _, path = rest.partition("/")
        if pattern in clients.THIS_COMPUTER:
            # Only the person's own computer may use plain http or any port.
            assert scheme == "http" and host.rstrip("*").rstrip(":") in ("localhost", "127.0.0.1", "[::1]")
            continue
        assert scheme in ("https", "cursor"), pattern
        # No wildcard host or port, and a wildcard path only after a fixed start.
        assert "*" not in host and ":" not in host and "@" not in host, pattern
        assert len(path.split("*")[0]) > 3, pattern
        assert "?" not in pattern and "#" not in pattern, pattern


def app_for(**over):
    return create_server(settings(**over), transport=httpx.MockTransport(net)).http_app(
        path=MCP_PATH, stateless_http=True)


def register(tc: TestClient, addresses: list[str]):
    return tc.post("/register", json={
        "client_name": "An AI assistant", "redirect_uris": addresses,
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    })


def authorize(tc: TestClient, client_id: str, address: str):
    return tc.get("/authorize", params={
        "client_id": client_id, "redirect_uri": address, "response_type": "code",
        "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", "code_challenge_method": "S256",
        "state": "abc",
    }, follow_redirects=False)


def test_each_assistant_can_register_and_start_a_sign_in_on_the_server_itself():
    with TestClient(app_for(), base_url=BASE) as tc:
        for name, addresses in SENDS.items():
            made = register(tc, addresses)
            assert made.status_code == 201, (name, made.text)
            client_id = made.json()["client_id"]
            for address in addresses:
                started = authorize(tc, client_id, address)
                # The sign-in goes on (to the page that asks the person to allow it), not to an error.
                assert started.status_code in (200, 302, 303, 307), (name, address, started.text[:200])
                assert "evil" not in started.headers.get("location", "")


def test_the_server_refuses_a_stranger_at_registration_and_at_sign_in():
    with TestClient(app_for(), base_url=BASE) as tc:
        for address in ("https://evil.example/callback", "https://chatgpt.com/share/anything",
                        "https://oauth-redirect.googleusercontent.com/r/some-project-id"):
            refused = register(tc, [address])
            assert refused.status_code == 400, address
            assert refused.json()["error"] == "invalid_redirect_uri", address
            # One address that isn't on the list refuses the whole registration.
            mixed = register(tc, ["https://claude.ai/api/mcp/auth_callback", address])
            assert mixed.status_code == 400, address
        # A client that registered honestly can't then send the code somewhere else.
        client_id = register(tc, SENDS["ChatGPT"]).json()["client_id"]
        for address in ("https://evil.example/callback", "https://chatgpt.com/share/anything"):
            swapped = authorize(tc, client_id, address)
            assert swapped.status_code == 400, address
            assert "location" not in swapped.headers, address


def test_owner_can_add_an_address_with_the_setting(monkeypatch):
    extra = "https://assistant.example/oauth/callback"
    assert not allowed(extra)
    assert allowed(extra, [extra])
    assert not allowed("https://assistant.example/other", [extra])
    assert allowed("https://assistant.example/oauth/x1", ["https://assistant.example/oauth/*"])
    # The built-in list stays whatever is added.
    assert clients.allowed_redirects([extra])[:-1] == clients.allowed_redirects()

    monkeypatch.setenv("HYDROS_PROVIDER_KEY", PROVIDER)
    monkeypatch.delenv("EXTRA_REDIRECT_URIS", raising=False)
    assert Settings.from_env().extra_redirect_uris == []
    monkeypatch.setenv("EXTRA_REDIRECT_URIS", f" {extra},\n https://other.example/cb ")
    assert Settings.from_env().extra_redirect_uris == [extra, "https://other.example/cb"]

    with TestClient(app_for(extra_redirect_uris=[extra]), base_url=BASE) as tc:
        assert register(tc, [extra]).status_code == 201
        assert register(tc, ["https://assistant.example/elsewhere"]).status_code == 400


@pytest.mark.parametrize("loose", [
    "http://assistant.example/callback",        # not https
    "https://assistant.example",                # a whole site
    "https://assistant.example/",
    "https://assistant.example/*",              # every path on a site
    "https://*.example/callback",               # every host of a domain
    "https://*/callback",
    "*",
    "https://assistant.example:*/callback",     # any port
    "https://assistant.example:8443/callback",
    "https://localhost/callback",               # no real host
    "https://user@assistant.example/callback",
    "https://assistant.example/callback?next=x",
    "https://assistant.example/callback#x",
    "javascript:alert(1)",
    "myapp://callback",
    "assistant.example/callback",
])
def test_a_loose_extra_address_stops_the_server_instead_of_opening_the_sign_in(loose):
    with pytest.raises(SystemExit) as stopped:
        clients.allowed_redirects([loose])
    # The message names the setting to fix.
    assert "EXTRA_REDIRECT_URIS" in str(stopped.value)
    with pytest.raises(SystemExit):
        create_server(settings(extra_redirect_uris=[loose]), transport=httpx.MockTransport(net))


def test_a_client_that_names_itself_by_url_is_held_to_the_same_list():
    """Claude's directory connectors identify themselves with a Client ID Metadata
    Document (a URL the server fetches) when the server offers it, which FastMCP does.
    Its return address must still be on the list, whatever the document lists."""
    from fastmcp.server.auth.cimd import CIMDDocument
    from fastmcp.server.auth.oauth_proxy.models import ProxyDCRClient
    from mcp.shared.auth import InvalidRedirectUriError
    from pydantic import AnyUrl

    mcp = create_server(settings(), transport=httpx.MockTransport(net))
    allowed = mcp.auth._allowed_client_redirect_uris
    assert mcp.auth._cimd_manager is not None and allowed

    def client(*addresses):
        doc = CIMDDocument(client_id="https://assistant.example/client.json", redirect_uris=list(addresses),
                           token_endpoint_auth_method="none")
        return ProxyDCRClient(client_id=str(doc.client_id), client_secret=None, redirect_uris=None,
                              allowed_redirect_uri_patterns=allowed, cimd_document=doc)

    claude = "https://claude.ai/api/mcp/auth_callback"
    assert str(client(claude).validate_redirect_uri(AnyUrl(claude))) == claude
    stranger = "https://evil.example/callback"
    with pytest.raises(InvalidRedirectUriError):
        client(stranger).validate_redirect_uri(AnyUrl(stranger))
    with pytest.raises(InvalidRedirectUriError):
        client(stranger).validate_redirect_uri(None)  # the document's only address, unasked
