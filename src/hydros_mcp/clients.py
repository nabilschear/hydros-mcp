"""Which assistants may finish a sign-in: the return addresses the server accepts.

An assistant signs a person in by sending them to this server, which sends
them to Google and then back to the assistant at its return address (its OAuth
redirect URI) with a one-time code. Whoever receives that code can act as the
person, and with a write key that means changing real equipment. So the server
sends codes only to addresses on this list: each known assistant's own return
address, the person's own computer (for desktop and command-line tools), and
whatever the owner adds with EXTRA_REDIRECT_URIS.

The list is deliberately not open. With an open list anyone could register a
client whose return address is their own site and send a person a sign-in link
that ends there. The consent page (which names the client and where the code
goes) stays on as a second check, not the only one.

An address here is a pattern in FastMCP's form: the scheme and host are exact,
`:*` is any port, and `*` in the path is any text. An assistant whose
registration lists even one address that is not here is refused, so each entry
holds every address that assistant is known to send.
"""

from __future__ import annotations

from typing import Iterable
from urllib.parse import urlparse

# Each assistant's return addresses, as its maker documents them where it does
# (Claude, ChatGPT, Perplexity, Copilot Studio, Cursor, VS Code) and as people
# who have connected servers to it report where it doesn't (Gemini, Mistral,
# Grok). A wrong entry lets nobody in: that assistant's sign-in is refused
# until the entry is corrected.
KNOWN: dict[str, tuple[str, ...]] = {
    "Claude": (
        "https://claude.ai/api/mcp/auth_callback",
        "https://claude.com/api/mcp/auth_callback",
    ),
    "ChatGPT": (
        "https://chatgpt.com/connector_platform_oauth_redirect",
        "https://chatgpt.com/connector/oauth/*",
    ),
    # The Gemini app's address is made per person and per server. The prefix
    # has underscores, which a Google Cloud project name can't, so it can't
    # collide with the project-named addresses on the same host.
    "Gemini": (
        "https://oauth-redirect.googleusercontent.com/r/user_bound_custom-mcp-*",
    ),
    "Mistral": (
        "https://callback.mistral.ai/v1/integrations_auth/oauth2_callback",
    ),
    "Perplexity": (
        "https://www.perplexity.ai/rest/connections/oauth_callback",
        "https://enterprise.perplexity.ai/rest/connections/oauth_callback",
    ),
    # Reported with the closing slash; the same page without it is no wider.
    "Grok": (
        "https://grok.com/connectors-oauth-exchange-code/",
        "https://grok.com/connectors-oauth-exchange-code",
    ),
    "Microsoft Copilot Studio": (
        "https://global.consent.azure-apim.net/redirect/*",
    ),
    "Cursor": (
        "cursor://anysphere.cursor-mcp/oauth/callback",
        "https://www.cursor.com/agents/mcp/oauth/callback",
    ),
    "VS Code": (
        "https://vscode.dev/redirect",
        "https://insiders.vscode.dev/redirect",
    ),
}

# The person's own computer: desktop and command-line tools (Claude Code,
# Gemini CLI, Codex, VS Code, Cursor and others) listen on a local port, which
# changes from run to run. Only that computer can receive what is sent there.
THIS_COMPUTER: tuple[str, ...] = (
    "http://localhost:*",
    "http://127.0.0.1:*",
    "http://[::1]:*",
)

EXTRA_SETTING = "EXTRA_REDIRECT_URIS"
_EXTRA_HELP = (
    f"{EXTRA_SETTING}: each entry must be one https address with a path, such as "
    "https://assistant.example/oauth/callback. A * is allowed only in the path, after some fixed text."
)


def split_extra(raw: str | None) -> list[str]:
    """The entries of EXTRA_REDIRECT_URIS, which are separated by commas or spaces."""
    return [part for part in (raw or "").replace(",", " ").split() if part]


def check_extra(address: str) -> str:
    """One owner-added return address, or SystemExit when it is too loose to be safe.

    It must be a full https address on a named host with a path. A wildcard may
    stand only in the path and only after some fixed text, so an entry can never
    cover a whole site, every site, or plain http.
    """
    try:
        parsed = urlparse(address)
        port = parsed.port
    except ValueError:
        raise SystemExit(_EXTRA_HELP) from None
    host = parsed.hostname or ""
    fixed_path = parsed.path.split("*", 1)[0]
    ok = (
        parsed.scheme == "https"
        and "." in host
        and "*" not in parsed.netloc
        and "@" not in parsed.netloc
        and "\\" not in address
        and port in (None, 443)
        and len(fixed_path) > 1
        and not parsed.query
        and not parsed.fragment
        and "#" not in address
        and "?" not in address
    )
    if not ok:
        raise SystemExit(_EXTRA_HELP)
    return address


def allowed_redirects(extra: Iterable[str] = ()) -> list[str]:
    """Every return address the sign-in accepts, in a fixed order with no repeats."""
    out: list[str] = []
    for group in (*KNOWN.values(), THIS_COMPUTER, [check_extra(a) for a in extra]):
        for address in group:
            if address not in out:
                out.append(address)
    return out
