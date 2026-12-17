"""The setup guide at /guide: from asking for access to asking an assistant about a tank.

A public, static page like the home and privacy pages: no sign-in, no cookies,
nothing read from the request, the same look and security headers (it goes
through `render`). The home page links to it. The code and the issues page
stay on GitHub; this is the page to send someone who wants to use the server.

Three things keep it easy to keep right:

- Addresses. Every address on the page comes from `addresses`, which builds
  them from `Settings.site` (the BASE_URL setting) and `MCP_PATH`. Moving the
  server to another domain changes BASE_URL and nothing here.
- The steps people take on the request page and the setup page are quoted
  from those pages: their button names and messages are the constants below
  (the request page's own are imported from `request_page.py`), and
  `tests/test_guide_page.py` fails if the setup page or the server stops
  saying them. If you change those words, change them here too.
- Reading versus changing has its own function, `_changes_section`, because
  it is the part most likely to change. It must match what the setup page and
  the write tools do today.

The device key step shows pictures of the HYDROS app (`SHOTS`). They are small
PNG files in the package (static/guide-app-*.png), served from fixed addresses
under /guide/ like the logo: no sign-in, no cookies, nothing read from the
request, and never a file name taken from the address. Each was cut from a
screenshot of the app so that it shows only the app's own labels. This is a
public repo: a picture must never show a device or collective name, a serial
number, a reading, a key or its name, or an account. Look at every pixel of a
new one before it is committed.

The other steps show sketches (`_sketch`) drawn by the page itself, with no
image file: the request page, the setup page before and after sign-in, what
to type in an assistant, and a first question. A sketch is plain text in a frame, never a real link,
button or box, so nothing in it can be pressed or typed in. The setup page
sketches use the quoted constants below, so they change with the setup page.
The connector sketch is deliberately not a copy of any assistant's own screen,
which differs between assistants and accounts and changes.

The page says "your assistant" and names one only where a step is that
assistant's own: the table in step 4 (`CONNECT`), which says where each one
keeps its "add a connector" screen. Each row is tied to that assistant's entry
in `clients.KNOWN`, the list of assistants the sign-in accepts, so the guide
never sends someone to an assistant the server would refuse (a test checks).
"""

from __future__ import annotations

import html
from typing import NamedTuple

from starlette.requests import Request
from starlette.responses import Response

from .brand import _HEADERS as _PICTURE_HEADERS, SVG_PATH, _asset
from .clients import KNOWN
from .config import DEFAULT_PROVIDER_NAME, MCP_PATH, Settings
from .public_pages import MARKS, TITLE, UNOFFICIAL, _CAN_CHANGE, _source_links, contact_link
from .request_page import ASK_BUTTON, NOTE_LABEL, ON_THE_LIST, REQUEST_PATH, REQUEST_TITLE, SENT
from .setup_page import render

GUIDE_PATH = "/guide"
GUIDE_TITLE = f"{TITLE} setup guide"

# Words the setup page and the server use, quoted on this page. The test
# `test_guide_quotes_what_the_server_really_says` checks each is still in the code.
SIGN_IN_BUTTON = "Sign in with Google"
SAVE_BUTTON = "Save key"
DELETE_BUTTON = "Delete my key from this server"
SAVED_NOTE = "Saved. Your assistant now reads this controller for your account."
NOT_ON_LIST = "This Google account isn't on this server's list."
KEY_REFUSED = "HYDROS didn't accept that key with this server's provider."
NO_KEY_YET = "No HYDROS device key is saved for this account yet."
READ_ONLY_KEY = "HYDROS refused the change because this device key is read-only."
SESSION_EXPIRED = "Your session expired."
SETUP_TITLE = "HYDROS connector"
NO_KEY_SAVED = "No device key is saved for your account yet."
QUOTED = {
    "setup_page.py": (SIGN_IN_BUTTON, SAVE_BUTTON, DELETE_BUTTON, SAVED_NOTE,
                      NOT_ON_LIST, KEY_REFUSED, SESSION_EXPIRED, SETUP_TITLE, NO_KEY_SAVED),
    "request_page.py": (ASK_BUTTON, NOTE_LABEL, SENT, ON_THE_LIST, REQUEST_TITLE),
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


def _shot(key: str) -> str:
    shot = SHOTS[key]
    height = round(shot.height * SHOT_WIDTH / shot.width)
    return (
        f"<figure class=shot><img src='{shot.path}' width={SHOT_WIDTH} height={height} "
        f"loading=lazy alt='{html.escape(shot.alt, quote=True)}'></figure>"
    )


def _sketch(label: str, body: str) -> str:
    """A drawing made of page markup: read aloud as one picture, nothing in it works."""
    return (
        f"<figure class=shot><div class=sketch role=img aria-label='{html.escape(label, quote=True)}'>"
        f"{body}</div></figure>"
    )


# The setup page's heading, as `render` draws it, at sketch size.
_SETUP_HEAD = f"<span class=head><img src='{SVG_PATH}' width=24 height=24 alt=''>{SETUP_TITLE}</span>"


def _setup_sketches() -> tuple[str, str, str]:
    """The setup page before sign-in, with the key box, and after saving."""
    before = _sketch(
        f"The setup page before you sign in, with the {SIGN_IN_BUTTON} link outlined.",
        _SETUP_HEAD + f"<span class='line link mark'>{SIGN_IN_BUTTON}</span>")
    box = _sketch(
        f"The setup page after you sign in: a box for your device key and the {SAVE_BUTTON} "
        "button, which is outlined.",
        _SETUP_HEAD + f"<span class=line>{NO_KEY_SAVED}</span>"
        "<span class=line>Your device key</span>"
        "<span class=box>&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;"
        "&bull;&bull;&bull;&bull;</span>"
        f"<span class='press mark'>{SAVE_BUTTON}</span>")
    saved = _sketch(
        "The setup page after saving, with a green line that says the key is saved.",
        _SETUP_HEAD + f"<span class='line ok'>{SAVED_NOTE}</span>")
    return before, box, saved


def _request_sketch() -> str:
    """The request page as it opens: the note box and the one button."""
    return _sketch(
        f"The request page: a box for an optional note and the {ASK_BUTTON} button, which is outlined.",
        f"<span class=head><img src='{SVG_PATH}' width=24 height=24 alt=''>{REQUEST_TITLE}</span>"
        f"<span class=line>{NOTE_LABEL}</span>"
        "<span class=box>&nbsp;</span>"
        f"<span class='press mark'>{ASK_BUTTON}</span>")


# Step 4: where each assistant keeps its "add a connector" screen, in its own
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


def _connect_table() -> str:
    rows = "".join(f"<tr><th>{html.escape(name)}</th><td>{way}</td></tr>"
                   for known, name, way in CONNECT if known in KNOWN)
    return f"<table>{rows}</table>"


def _connector_sketch(connector: str) -> str:
    return _sketch(
        "A sketch of what every assistant asks for: the name Hydros and this server's "
        "connector address.",
        "<span class=head>Add a connector</span>"
        "<span class=line>Name</span><span class=box>Hydros</span>"
        f"<span class=line>Server address</span><span class='box mono'>{connector}</span>"
        "<span class='press mark'>Add</span>")


_TRY_SKETCH = _sketch(
    "A chat with an assistant. The question asks for the tank's temperature in Fahrenheit, and "
    "the assistant answers with a reading.",
    "<span class='bubble me'>What is my tank's temperature right now, in Fahrenheit?</span>"
    "<span class=bubble>Your tank is at 77.9 &deg;F right now.</span>")


def addresses(settings: Settings) -> dict[str, str]:
    """Every address the guide shows, escaped, built from the one BASE_URL setting."""
    site = html.escape(settings.site, quote=True)
    return {
        "home": f"{site}/",
        "guide": f"{site}{GUIDE_PATH}",
        "request": f"{site}{REQUEST_PATH}",
        "setup": f"{site}/setup",
        "connector": f"{site}{MCP_PATH}",
        "privacy": f"{site}/privacy",
    }


def _provider_name(settings: Settings) -> str:
    return " ".join((settings.provider_name or "").split())[:60]


def _provider(settings: Settings) -> str:
    """How the guide names the provider to pick in the HYDROS app."""
    name = _provider_name(settings)
    if name:
        return f"pick <b>{html.escape(name)}</b> from the list of providers"
    return ("pick this server's provider from the list of providers (the person who runs this "
            "server can tell you its name)")


def _changes_section(settings: Settings) -> str:
    """Reading versus changing, as the setup page and the write tools work today.

    Today: a device key is made Read only or with write access in the HYDROS
    app, and that is the whole choice. The server has no switch of its own; it
    learns which kind a key is from HYDROS's answer to the first change the
    person asks for, and the setup page shows it from then on. If that changes,
    this is the one part of the guide to rewrite (with the setup page note and
    the home and privacy pages).
    """
    if not settings.write_tools:
        return (
            "<h2>Reading only</h2>"
            "<p>This server only reads. Your assistant can't change anything on your controller through "
            "it, whatever access your device key has, so a <b>Read only</b> key is all you "
            "need.</p>"
        )
    return (
        "<h2>Letting your assistant change things</h2>"
        "<p>If the key you made in step 2 is <b>Read only</b>, your assistant can only read your "
        "controller. Reading is enough for every question about what your tank has been "
        "doing.</p>"
        "<p>The access you pick for the device key is the whole choice; this server has no "
        "switch of its own. Your assistant can change something on your controller only when both of "
        "these are true:</p><ol>"
        "<li>The key you saved was made with write access in the HYDROS app (<b>Read &amp; "
        "write</b> rather than <b>Read only</b>). With a Read only key HYDROS itself refuses "
        "every change. A key's access can't be changed later, so this means making a new key "
        "and saving it on the <a href='/setup'>setup page</a> in place of the old one.</li>"
        "<li>You ask your assistant for that change in your conversation.</li>"
        "</ol>"
        f"<p>Then your assistant can {_CAN_CHANGE}. It can't change schedules or settings. The server "
        "keeps a record of each change and limits how many can be sent in a short time.</p>"
        "<p>HYDROS doesn't tell this server which kind a key is until a change is asked for. "
        "After the first one, the setup page shows whether your key is read only or can make "
        "changes.</p>"
        "<p>To go back to reading only, make a Read only key, save it in place of the write "
        "one, and revoke the write key in the HYDROS app.</p>"
        "<p>Think before you save a key with write access. An override stays until it is "
        "cleared, and HYDROS applies it without the controller's usual safety checks, so a "
        "wrong one can harm livestock or equipment (a heater forced on, a return pump forced "
        "off). Your assistant can ask you before each change: leave that on.</p>"
    )


def guide_body(settings: Settings, mail_on: bool = False) -> str:
    a = addresses(settings)
    _, contact = _source_links(settings)
    mail = contact_link(settings)
    if settings.write_tools:
        access = (
            "<p>Then choose <b>Permissions</b>, which starts on Read &amp; write. Pick "
            "<b>Read only</b> if you only want to ask your assistant about your tank. "
            "Keep <b>Read &amp; write</b> if you also want your assistant to "
            "act on your controller when you ask: force an output on, off or to a level until "
            "you clear it, send an output's one-off command, or switch the operating mode. It "
            "can't change schedules or settings. <a href='#changes'>Letting your assistant change "
            "things</a> says what can go wrong. A key's access can't be changed later.</p>"
        )
        changes_row = (
            f"<tr><td>Your assistant says &ldquo;{READ_ONLY_KEY}&rdquo;</td><td>You asked for a change "
            "and your key is a Read only one, so nothing was changed. See "
            "<a href='#changes'>Letting your assistant change things</a>.</td></tr>"
        )
    else:
        access = ("<p><b>Permissions</b> starts on Read &amp; write, so change it to "
                  "<b>Read only</b>, which is all this server uses.</p>")
        changes_row = ""
    # The last two pictures show this project's own provider name.
    ours = _provider_name(settings) == DEFAULT_PROVIDER_NAME
    provider_shot = _shot("provider") if ours else ""
    form_shot = _shot("form") if ours else ""
    before, box, saved = _setup_sketches()
    return (
        "<p>How to connect your own HYDROS controller to your AI assistant through this server.</p>"
        + UNOFFICIAL +

        "<h2>Addresses</h2>"
        "<table>"
        f"<tr><th>Request page</th><td><a href='{REQUEST_PATH}'>{a['request']}</a><br>"
        "<span class=note>Where you ask for access and check on it.</span></td></tr>"
        f"<tr><th>Setup page</th><td><a href='/setup'>{a['setup']}</a><br>"
        "<span class=note>Where you save your device key.</span></td></tr>"
        f"<tr><th>Connector address</th><td><code>{a['connector']}</code><br>"
        "<span class=note>The one you paste into your assistant in step 4.</span></td></tr>"
        f"<tr><th>Privacy policy</th><td><a href='/privacy'>{a['privacy']}</a></td></tr>"
        "</table>"

        "<h2>What you need</h2><ul>"
        "<li>A CoralVue HYDROS controller and the HYDROS app.</li>"
        "<li>A Google account. You ask for access with it in step 1.</li>"
        "<li>An AI assistant that can add a custom connector: Claude, ChatGPT, Gemini, Grok, "
        "Perplexity and others. Step 4 lists them.</li>"
        "</ul>"

        "<h2>Set it up</h2><ol class=steps>"
        "<li><b>Get on the list.</b>"
        f"<p>Open the <a href='{REQUEST_PATH}'>request page</a>, add a note if you like, and "
        f"press <b>{ASK_BUTTON}</b>. Use the same Google account in every step.</p>"
        + _request_sketch()
        + (f"<p>You'll see &ldquo;{SENT}&rdquo; and get an email saying so. You'll get another "
           "email once you're approved, with a link back here. Then go to step 2.</p></li>"
           if mail_on else
           f"<p>You'll see &ldquo;{SENT}&rdquo; No email comes, so check back: press the same "
           f"button again. Once it says &ldquo;{ON_THE_LIST}&rdquo; go to step 2.</p></li>") +
        "<li><b>Make a device key in the HYDROS app.</b> If you have a collective, one key "
        "covers the whole thing. If you have a single controller, the key covers that one."
        "<p>On the app's main screen open the menu at the top right and tap "
        "<b>Device Properties</b>.</p>"
        + _shot("menu") +
        "<p>Scroll to the bottom of that screen and tap <b>Manage Device Keys</b>.</p>"
        + _shot("manage") +
        "<p>On the <b>Device Keys</b> screen, tap the <b>+</b> at the bottom.</p>"
        + _shot("add") +
        f"<p>On the <b>Issue Device Key</b> screen, {_provider(settings)}.</p>"
        + provider_shot +
        "<p>Pick a <b>Key Name</b>, anything that helps you remember it.</p>"
        + form_shot + access +
        "<p>Then press <b>Issue Key</b> and copy the key.</p></li>"
        "<li><b>Save the key on the setup page.</b>"
        f"<p>Open the <a href='/setup'>setup page</a>, press <b>{SIGN_IN_BUTTON}</b> and sign "
        "in with the Google account from step 1.</p>"
        + before +
        f"<p>Paste the key and press <b>{SAVE_BUTTON}</b>.</p>"
        + box +
        f"<p>You should see &ldquo;{SAVED_NOTE}&rdquo;</p>"
        + saved +
        "</li>"
        "<li><b id=connect>Add the connector in your assistant.</b>"
        "<p>Every assistant asks for the same two things: a name (Hydros) and the connector "
        "address from the table above. Leave any client ID or secret box empty.</p>"
        + _connector_sketch(a["connector"]) +
        "<p>Where to add it:</p>"
        + _connect_table() +
        "<p>Then connect and sign in with the same Google account. A page from this server "
        "asks you to allow the assistant: check that it names yours, then allow it. Only "
        "Claude has been tried from start to finish so far. Menus change, so if yours looks "
        "different, look for connectors, apps or MCP in its settings.</p></li>"
        "<li><b>Try it.</b>"
        "<p>In a new chat, ask &ldquo;What is my tank's temperature right now, in Fahrenheit?&rdquo; "
        "Your assistant should answer with your controller's own reading.</p>"
        + _TRY_SKETCH +
        "</li>"
        "</ol>"

        "<h2>Things to try</h2><ul>"
        "<li>&ldquo;Look at my water changes over the last month. Are the drain and fill "
        "getting slower, and what's the likely cause?&rdquo;</li>"
        "<li>&ldquo;Is my top-off pump short cycling? Suggest minimum on and off times and a "
        "maximum on time I could set in the HYDROS app.&rdquo;</li>"
        "<li>&ldquo;My alkalinity has been drifting down. Does it line up with my "
        "dosing?&rdquo;</li>"
        "<li>&ldquo;Which of my level sensors look stuck, bouncing or dead?&rdquo;</li>"
        "<li>&ldquo;How has my pH moved over the last week, and does anything look off?&rdquo;</li>"
        "</ul>"
        "<p>Your assistant works from live readings, logged history, how long each output ran and the "
        "event log. HYDROS keeps no history of past alerts.</p>"

        "<div id=changes>" + _changes_section(settings) + "</div>"

        "<h2>What the server keeps</h2>"
        "<p>Your email address, your device key (encrypted, "
        "and never shown back to anyone) and when you last used the connector. It passes your "
        "tank's readings to your assistant and doesn't store them. The "
        "<a href='/privacy'>privacy policy</a> has the details, including who else sees "
        "what.</p>"
        + (f"<p>A saved key that goes {settings.key_idle_days} days without use is switched off. "
           "Using it, or signing in to the setup page, starts the count again"
           + (", and you'll get an email a few days before." if mail_on else ".")
           + " If it does switch off, save a key again.</p>" if settings.key_idle_days else "") +
        "<p>To stop: on the setup page press "
        f"<b>{DELETE_BUTTON}</b>, revoke the key in the HYDROS app, and remove the connector "
        "in your assistant.</p>"

        "<h2>If something goes wrong</h2>"
        "<table>"
        f"<tr><td>The setup page says &ldquo;{NOT_ON_LIST}&rdquo;</td><td>Your request hasn't "
        "been approved yet, or you signed in with a different Google account. Check on the "
        f"<a href='{REQUEST_PATH}'>request page</a>.</td></tr>"
        f"<tr><td>The setup page says &ldquo;{KEY_REFUSED}&rdquo;</td><td>The key was made for "
        "another provider, or it was revoked. Make a new key in the HYDROS app and pick the "
        "provider again in step 2.</td></tr>"
        f"<tr><td>The setup page says &ldquo;{SESSION_EXPIRED}&rdquo;</td><td>The page was "
        "open too long. Start again from the setup page and paste the key once more.</td></tr>"
        f"<tr><td>Your assistant says &ldquo;{NO_KEY_YET}&rdquo;</td><td>You signed in to the "
        "connector with a Google account that has no key saved. Use the same account in both "
        "places, or save a key for this one on the setup page.</td></tr>"
        + changes_row +
        "<tr><td>Your assistant can't connect, or asks you to sign in again and again</td><td>Check "
        "that the connector address ends in <code>" + html.escape(MCP_PATH) + "</code> and has "
        "no spaces, then remove the connector and add it again.</td></tr>"
        "<tr><td>An assistant that isn't in step 4 can't sign in</td><td>This server finishes a "
        "sign-in only with assistants it knows. Ask the person who runs it to add "
        "yours.</td></tr>"
        "</table>"

        "<h2>Questions</h2>"
        + (f"<p>Email {mail}. For a bug or an idea, you can also open an issue on the "
           if mail else
           "<p>If someone invited you, ask them first. For a bug or an idea, open an issue on the ") +
        f"project's <a href='{contact}'>GitHub page</a>. Issues are public, so don't put keys "
        "or personal details in one.</p>"
        f"<p class=note>{MARKS}</p>"
    )


def add_guide_routes(mcp, settings: Settings, mail_on: bool = False) -> None:
    guide = guide_body(settings, mail_on)

    @mcp.custom_route(GUIDE_PATH, methods=["GET"])
    async def guide_page(_: Request) -> Response:
        return render(guide, title=GUIDE_TITLE)

    def picture(body: bytes):
        async def guide_picture(_: Request) -> Response:
            return Response(body, media_type="image/png", headers=_PICTURE_HEADERS)
        return guide_picture

    # One fixed address for each picture; the file name never comes from the request.
    for shot in SHOTS.values():
        mcp.custom_route(shot.path, methods=["GET"])(picture(_asset(shot.file)))
