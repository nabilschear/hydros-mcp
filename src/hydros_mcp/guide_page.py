"""The setup guide's pictures and pieces, shown inside the app page's wizard.

The guide used to be its own page; now its steps are the wizard on the app
page (app_page.py, at /), and /guide leads there (the approval email links to
it). This module keeps what the wizard shows:

- `SHOTS`: pictures of the HYDROS app for the device key step. They are small
  PNG files in the package (static/guide-app-*.png), served from fixed
  addresses under /guide/ like the logo: no sign-in, no cookies, nothing read
  from the request, and never a file name taken from the address. Each was
  cut from a screenshot of the app so that it shows only the app's own labels.
  This is a public repo: a picture must never show a device or collective
  name, a serial number, a reading, a key or its name, or an account. Look at
  every pixel of a new one before it is committed.
- Sketches (`_sketch`) drawn by the page itself, with no image file: what to
  type in an assistant, and a first question. A sketch is plain text in a
  frame, never a real link, button or box, and deliberately not a copy of any
  assistant's own screen.
- `CONNECT`: where each assistant keeps its "add a connector" screen. Each row
  is tied to that assistant's entry in `clients.KNOWN`, the list of assistants
  the sign-in accepts, so the wizard never sends someone to an assistant the
  server would refuse (a test checks). The page says "your assistant" and
  names one only there.
- `changes_section`: reading versus changing, the part most likely to change.
  It must match what the app page and the write tools do today.

Every address comes from `addresses`, built from `Settings.site` (BASE_URL)
and `MCP_PATH`.
"""

from __future__ import annotations

import html
from typing import NamedTuple

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from .brand import _HEADERS as _PICTURE_HEADERS, _asset
from .clients import KNOWN
from .config import DEFAULT_PROVIDER_NAME, MCP_PATH, Settings
from .public_pages import _CAN_CHANGE

GUIDE_PATH = "/guide"
READ_ONLY_KEY = "HYDROS refused the change because this device key is read-only."
NO_KEY_YET = "No HYDROS device key is saved for this account yet."
# Words the server says elsewhere, quoted in the wizard's help. The test
# `test_wizard_quotes_what_the_server_really_says` checks each is still in the code.
QUOTED = {
    "tenants.py": (NO_KEY_YET,),
    "hydros.py": (READ_ONLY_KEY,),
}

class Shot(NamedTuple):
    """One picture of the HYDROS app: its file in static/, its size, and its words."""

    file: str
    width: int
    height: int
    alt: str

    @property
    def path(self) -> str:
        return f"{GUIDE_PATH}/{self.file.removeprefix('guide-')}"


# The pictures in the device key step, in the order the app shows the screens.
# The last two show this project's own provider name, so `guide_body` leaves
# them out when PROVIDER_NAME names another one.
SHOTS = {
    "menu": Shot(
        "guide-app-menu.png", 762, 390,
        "The HYDROS app's main screen with the menu at the top right open. Device Properties, "
        "the second entry under Account, is outlined."),
    "manage": Shot(
        "guide-app-manage-keys.png", 744, 508,
        "The buttons at the bottom of the Device Properties screen. Manage Device Keys, the "
        "last one on the right, is outlined."),
    "add": Shot(
        "guide-app-add-key.png", 593, 196,
        "The bottom of the Device Keys screen, with the plus button outlined."),
    "provider": Shot(
        "guide-app-provider.png", 762, 138,
        "HYDROS MCP as it appears in the list of providers."),
    "form": Shot(
        "guide-app-issue-key.png", 762, 740,
        "The Issue Device Key screen: the provider HYDROS MCP at the top, then Key Name, then "
        "Permissions showing Read and write, which is outlined, then the Issue Key button."),
}
SHOT_WIDTH = 360  # shown this wide (CSS pixels) or narrower; the files are about twice that


def shot(key: str, step: str) -> str:
    """One slide of the device key step: its number and words, then the picture."""
    pic = SHOTS[key]
    height = round(pic.height * SHOT_WIDTH / pic.width)
    return (
        f"<li class=slide><p>{step}</p>"
        f"<img src='{pic.path}' width={SHOT_WIDTH} height={height} "
        f"loading=lazy alt='{html.escape(pic.alt, quote=True)}'></li>"
    )


def _sketch(label: str, body: str) -> str:
    """A drawing made of page markup: read aloud as one picture, nothing in it works."""
    return (
        f"<figure class=shot><div class=sketch role=img aria-label='{html.escape(label, quote=True)}'>"
        f"{body}</div></figure>"
    )


# Where each assistant keeps its "add a connector" screen, in its own
# menu names as its maker's help pages give them. Each row: the assistant's
# entry in clients.KNOWN, the name shown, and the way there.
CONNECT: tuple[tuple[str, str, str], ...] = (
    ("Claude", "Claude",
     "<b>Customize</b>, then <b>Connectors</b>, then <b>Add custom connector</b>."),
    ("ChatGPT", "ChatGPT",
     "On the web, open <b>Plugins</b>, press the plus button, then <b>Add custom MCP server</b>. "
     "Choose OAuth, press <b>Create as a plugin</b>, then install it."),
    ("Gemini", "Gemini",
     "On the web, <b>Settings</b>, then <b>Connected Apps</b>, then <b>Add a custom app</b>. "
     "Google offers this to personal accounts in the US for now. Gemini Enterprise won't work."),
    ("Grok", "Grok",
     "Open <b>Connectors</b>, then <b>New Connector</b>, then <b>Custom</b>."),
    ("Perplexity", "Perplexity",
     "<b>Plugins</b>, then <b>Add custom</b>, <b>Connector</b>, <b>Add MCP connector</b>, "
     "<b>Remote</b>. Choose OAuth 2.0 and Streamable HTTP."),
    ("Mistral", "Mistral (Le Chat, Vibe)",
     "<b>Connectors</b>, then <b>Add Connector</b>, then <b>Custom MCP Connector</b>. "
     "The name can't have spaces."),
    ("Microsoft Copilot Studio", "Copilot Studio",
     "<b>Tools</b>, then <b>Add a tool</b>, then <b>Model Context Protocol</b>. Choose OAuth 2.0 "
     "with Dynamic discovery."),
    ("Cursor", "Cursor, VS Code and command-line tools",
     "Add the address as a remote MCP server in the tool's MCP settings."),
)


def connect_table() -> str:
    rows = "".join(f"<tr><th>{html.escape(name)}</th><td>{way}</td></tr>"
                   for known, name, way in CONNECT if known in KNOWN)
    return f"<table class=where>{rows}</table>"


def connector_sketch(connector: str) -> str:
    return _sketch(
        "A sketch of what every assistant asks for: the name Hydros and this server's "
        "connector address.",
        "<span class=head>Add a connector</span>"
        "<span class=line>Name</span><span class=box>Hydros</span>"
        f"<span class=line>Server address</span><span class='box mono'>{connector}</span>"
        "<span class='press mark'>Add</span>")


TRY_SKETCH = _sketch(
    "A chat with an assistant. The question asks for the tank's temperature in Fahrenheit, and "
    "the assistant answers with a reading.",
    "<span class='bubble me'>What is my tank's temperature right now, in Fahrenheit?</span>"
    "<span class=bubble>Your tank is at 77.9 &deg;F right now.</span>")


def addresses(settings: Settings) -> dict[str, str]:
    """Every address the wizard shows, escaped, built from the one BASE_URL setting."""
    site = html.escape(settings.site, quote=True)
    return {
        "home": f"{site}/",
        "connector": f"{site}{MCP_PATH}",
        "privacy": f"{site}/privacy",
    }


def _provider_name(settings: Settings) -> str:
    return " ".join((settings.provider_name or "").split())[:60]


def _provider(settings: Settings) -> str:
    """How the wizard names the provider to pick in the HYDROS app."""
    name = _provider_name(settings)
    return f"<b>{html.escape(name)}</b>" if name else "this server's provider"


def key_slides(settings: Settings) -> str:
    """The device key step as slides: one short line and one picture each.

    The last two pictures show this project's own provider name, so they are
    left out (the slide keeps its words) when PROVIDER_NAME names another one."""
    ours = _provider_name(settings) == DEFAULT_PROVIDER_NAME

    def text_only(step: str) -> str:
        return f"<li class=slide><p>{step}</p></li>"

    pick = f"Pick {_provider(settings)}"
    issue = "Name it, choose access, tap <b>Issue Key</b>, copy the key"
    return (
        "<ol class=slides>"
        + shot("menu", "Open the menu, tap <b>Device Properties</b>")
        + shot("manage", "Tap <b>Manage Device Keys</b>")
        + shot("add", "Tap <b>+</b>")
        + (shot("provider", pick) if ours else text_only(pick))
        + (shot("form", issue) if ours else text_only(issue))
        + "</ol>"
    )


def changes_section(settings: Settings) -> str:
    """Reading versus changing, as the app page and the write tools work today.

    A device key is made Read only or with write access in the HYDROS app, and
    that is the whole choice. The server has no switch of its own; it learns
    which kind a key is from HYDROS's answer to the first change the person
    asks for, and the app page shows it from then on.
    """
    if not settings.write_tools:
        return ("<p>This server only reads. Your assistant can't change anything on your "
                "controller through it, whatever your key allows.</p>")
    return (
        "<p>With a <b>Read only</b> key your assistant can only look. With a <b>Read &amp; "
        f"write</b> key, and only when you ask it to, it can {_CAN_CHANGE}. Never schedules or "
        "settings.</p>"
        "<p>HYDROS applies an override without the controller's usual safety checks, and it "
        "stays until it's cleared, so a wrong one can harm livestock or equipment. Let your "
        "assistant ask you before each change.</p>"
        "<p>A key's access can't change. To switch, make a new key, save it here, and revoke the "
        "old one in the HYDROS app.</p>"
    )


THINGS_TO_TRY = (
    "Look at my water changes over the last month. Are the drain and fill getting slower?",
    "Is my top-off pump short cycling?",
    "My alkalinity has been drifting down. Does it line up with my dosing?",
    "Which of my level sensors look stuck, bouncing or dead?",
    "How has my pH moved over the last week?",
)


def add_guide_routes(mcp, settings: Settings) -> None:
    @mcp.custom_route(GUIDE_PATH, methods=["GET"])
    async def guide_page(_: Request) -> Response:
        # The approval email and old links point here; the steps are the app page's wizard now.
        return RedirectResponse("/", status_code=303)

    def picture(body: bytes):
        async def guide_picture(_: Request) -> Response:
            return Response(body, media_type="image/png", headers=_PICTURE_HEADERS)
        return guide_picture

    # One fixed address for each picture; the file name never comes from the request.
    for pic in SHOTS.values():
        mcp.custom_route(pic.path, methods=["GET"])(picture(_asset(pic.file)))
