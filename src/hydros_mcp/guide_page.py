"""The setup guide at /guide: from asking for access to asking Claude about a tank.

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
to type in Claude, and a first question. A sketch is plain text in a frame, never a real link,
button or box, so nothing in it can be pressed or typed in. The setup page
sketches use the quoted constants below, so they change with the setup page.
The Claude sketch is deliberately not a copy of Claude's own screen, which
differs between accounts and changes.
"""

from __future__ import annotations

import html
from typing import NamedTuple

from starlette.requests import Request
from starlette.responses import Response

from .brand import _HEADERS as _PICTURE_HEADERS, SVG_PATH, _asset
from .config import DEFAULT_PROVIDER_NAME, MCP_PATH, Settings
from .public_pages import TITLE, UNOFFICIAL, _CAN_CHANGE, _source_links
from .request_page import ASK_BUTTON, NOTE_LABEL, ON_THE_LIST, REQUEST_PATH, REQUEST_TITLE, SENT
from .setup_page import render

GUIDE_PATH = "/guide"
GUIDE_TITLE = f"{TITLE} setup guide"

# Words the setup page and the server use, quoted on this page. The test
# `test_guide_quotes_what_the_server_really_says` checks each is still in the code.
SIGN_IN_BUTTON = "Sign in with Google"
SAVE_BUTTON = "Save key"
DELETE_BUTTON = "Delete my key from this server"
SAVED_NOTE = "Saved. Claude now reads this controller for your account."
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
    caption: str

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
        "the second entry under Account, is outlined.",
        "The menu at the top right of the main screen."),
    "manage": Shot(
        "guide-app-manage-keys.png", 744, 508,
        "The buttons at the bottom of the Device Properties screen. Manage Device Keys, the "
        "last one on the right, is outlined.",
        "The bottom of the Device Properties screen."),
    "add": Shot(
        "guide-app-add-key.png", 593, 196,
        "The bottom right corner of the Device Keys screen, with the round plus button outlined.",
        "The bottom right corner of the Device Keys screen."),
    "provider": Shot(
        "guide-app-provider.png", 762, 138,
        "HYDROS MCP as it appears in the list of providers.",
        "This server's entry in the list of providers."),
    "form": Shot(
        "guide-app-issue-key.png", 762, 740,
        "The Issue Device Key screen: the provider HYDROS MCP at the top, then Key Name, then "
        "Permissions showing Read and write, which is outlined, then the Issue Key button.",
        "The form as it opens. Permissions shows Read &amp; write until you change it."),
}
SHOT_WIDTH = 360  # shown this wide (CSS pixels) or narrower; the files are about twice that


def _shot(key: str) -> str:
    shot = SHOTS[key]
    height = round(shot.height * SHOT_WIDTH / shot.width)
    return (
        f"<figure class=shot><img src='{shot.path}' width={SHOT_WIDTH} height={height} "
        f"loading=lazy alt='{html.escape(shot.alt, quote=True)}'>"
        f"<figcaption>{shot.caption}</figcaption></figure>"
    )


def _sketch(label: str, body: str, caption: str) -> str:
    """A drawing made of page markup: read aloud as one picture, nothing in it works."""
    return (
        f"<figure class=shot><div class=sketch role=img aria-label='{html.escape(label, quote=True)}'>"
        f"{body}</div><figcaption>{caption}</figcaption></figure>"
    )


# The setup page's heading, as `render` draws it, at sketch size.
_SETUP_HEAD = f"<span class=head><img src='{SVG_PATH}' width=24 height=24 alt=''>{SETUP_TITLE}</span>"


def _setup_sketches() -> tuple[str, str, str]:
    """The setup page before sign-in, with the key box, and after saving."""
    before = _sketch(
        f"The setup page before you sign in, with the {SIGN_IN_BUTTON} link outlined.",
        _SETUP_HEAD + f"<span class='line link mark'>{SIGN_IN_BUTTON}</span>",
        "The setup page before you sign in.")
    box = _sketch(
        f"The setup page after you sign in: a box for your device key and the {SAVE_BUTTON} "
        "button, which is outlined.",
        _SETUP_HEAD + f"<span class=line>{NO_KEY_SAVED}</span>"
        "<span class=line>Your device key</span>"
        "<span class=box>&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;&bull;"
        "&bull;&bull;&bull;&bull;</span>"
        f"<span class='press mark'>{SAVE_BUTTON}</span>",
        "After you sign in. The key shows as dots when you paste it.")
    saved = _sketch(
        "The setup page after saving, with a green line that says the key is saved.",
        _SETUP_HEAD + f"<span class='line ok'>{SAVED_NOTE}</span>",
        "After you save.")
    return before, box, saved


def _request_sketch() -> str:
    """The request page as it opens: the note box and the one button."""
    return _sketch(
        f"The request page: a box for an optional note and the {ASK_BUTTON} button, which is outlined.",
        f"<span class=head><img src='{SVG_PATH}' width=24 height=24 alt=''>{REQUEST_TITLE}</span>"
        f"<span class=line>{NOTE_LABEL}</span>"
        "<span class=box>&nbsp;</span>"
        f"<span class='press mark'>{ASK_BUTTON}</span>",
        "The request page. The note is optional.")


def _claude_sketch(connector: str) -> str:
    return _sketch(
        "A sketch of what to type in Claude: the name Hydros and this server's connector "
        "address, then Add.",
        "<span class=head>Add custom connector</span>"
        "<span class=line>Name</span><span class=box>Hydros</span>"
        f"<span class=line>Server address</span><span class='box mono'>{connector}</span>"
        "<span class='press mark'>Add</span>",
        "What to type. Claude's own box looks different, and it may ask for the address first.")


_TRY_SKETCH = _sketch(
    "A chat with Claude. The question asks for the tank's temperature right now, and Claude "
    "answers with a reading.",
    "<span class='bubble me'>What is my tank's temperature right now?</span>"
    "<span class=bubble>Your tank is at 25.5 &deg;C right now.</span>",
    "An example. Your answer has your own controller's reading.")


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
        return f"pick <b>{html.escape(name)}</b> from the list of providers, which is in alphabetical order"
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
            "<p>This server only reads. Claude can't change anything on your controller through "
            "it, whatever access your device key has, so a <b>Read only</b> key is all you "
            "need.</p>"
        )
    return (
        "<h2>Letting Claude change things</h2>"
        "<p>If the key you made in step 2 is <b>Read only</b>, Claude can only read your "
        "controller. Reading is enough for every question about what your tank has been "
        "doing.</p>"
        "<p>The access you pick for the device key is the whole choice; this server has no "
        "switch of its own. Claude can change something on your controller only when both of "
        "these are true:</p><ol>"
        "<li>The key you saved was made with write access in the HYDROS app (<b>Read &amp; "
        "write</b> rather than <b>Read only</b>). With a Read only key HYDROS itself refuses "
        "every change. A key's access can't be changed later, so this means making a new key "
        "and saving it on the <a href='/setup'>setup page</a> in place of the old one.</li>"
        "<li>You ask Claude for that change in your conversation.</li>"
        "</ol>"
        f"<p>Then Claude can {_CAN_CHANGE}. It can't change schedules or settings. The server "
        "keeps a record of each change and limits how many can be sent in a short time.</p>"
        "<p>HYDROS doesn't tell this server which kind a key is until a change is asked for. "
        "After the first one, the setup page shows whether your key is read only or can make "
        "changes.</p>"
        "<p>To go back to reading only, make a Read only key, save it in place of the write "
        "one, and revoke the write key in the HYDROS app.</p>"
        "<p>Think before you save a key with write access. An override stays until it is "
        "cleared, and HYDROS applies it without the controller's usual safety checks, so a "
        "wrong one can harm livestock or equipment (a heater forced on, a return pump forced "
        "off). Claude's apps can ask you before each change: leave that on.</p>"
    )


def guide_body(settings: Settings) -> str:
    a = addresses(settings)
    _, contact = _source_links(settings)
    if settings.write_tools:
        access = (
            "<p>Then choose <b>Permissions</b>, which starts on Read &amp; write. Pick "
            "<b>Read only</b> if you only want to ask Claude about your tank: it can look but "
            "never change anything. Keep <b>Read &amp; write</b> if you also want Claude to "
            "act on your controller when you ask: force an output on, off or to a level until "
            "you clear it, send an output's one-off command, or switch the operating mode. It "
            "can't change schedules or settings. <a href='#changes'>Letting Claude change "
            "things</a>, further down, has the detail and what can go wrong. A key's access "
            "can't be changed later, only replaced by a new key.</p>"
        )
        changes_row = (
            f"<tr><td>Claude says &ldquo;{READ_ONLY_KEY}&rdquo;</td><td>You asked for a change "
            "and your key is a Read only one, so nothing was changed. See "
            "<a href='#changes'>Letting Claude change things</a>.</td></tr>"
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
        "<p>This guide is for people who want to use this server with their own HYDROS "
        "controller. It takes you from asking for access to asking Claude about your tank.</p>"
        + UNOFFICIAL +

        "<h2>Addresses</h2>"
        "<table>"
        f"<tr><th>Request page</th><td><a href='{REQUEST_PATH}'>{a['request']}</a><br>"
        "<span class=note>Where you ask to be let in, and see whether you have been.</span></td></tr>"
        f"<tr><th>Setup page</th><td><a href='/setup'>{a['setup']}</a><br>"
        "<span class=note>Where you save your device key.</span></td></tr>"
        f"<tr><th>Connector address</th><td><code>{a['connector']}</code><br>"
        "<span class=note>The one you paste into Claude. It isn't a page to open in a "
        "browser.</span></td></tr>"
        f"<tr><th>Privacy policy</th><td><a href='/privacy'>{a['privacy']}</a></td></tr>"
        "</table>"

        "<h2>What you need</h2><ul>"
        "<li>A CoralVue HYDROS controller, and the HYDROS app signed in to the account that "
        "owns it.</li>"
        "<li>A Google account. You ask for access with it in step 1, and the person who runs "
        "this server adds it to the server's list; until then nothing here lets you in.</li>"
        "<li>A Claude account that can add a custom connector.</li>"
        "</ul>"

        "<h2>Set it up</h2><ol class=steps>"
        "<li><b>Get on the list.</b>"
        f"<p>Open the <a href='{REQUEST_PATH}'>request page</a>. Type a note if you like, saying "
        f"who you are, then press <b>{ASK_BUTTON}</b> and sign in with the Google account you "
        "will use with Claude. That sends your address to the person who runs this server as "
        "a request.</p>"
        + _request_sketch() +
        f"<p>You should see &ldquo;{SENT}&rdquo; The page sends no email. To see where your "
        "request stands, come back and press the same button with the same Google account; it "
        f"never sends a second request. When it says &ldquo;{ON_THE_LIST}&rdquo; go on to step "
        "2. If the person who runs the server told you they already added your address, the "
        "page says so the first time.</p></li>"
        "<li><b>Make a device key in the HYDROS app.</b> One key covers a whole collective."
        "<p>On the app's main screen open the menu at the top right and tap "
        "<b>Device Properties</b>.</p>"
        + _shot("menu") +
        "<p>Scroll to the bottom of that screen and tap <b>Manage Device Keys</b> (some "
        "versions of the app call it Manage API Keys).</p>"
        + _shot("manage") +
        "<p>The <b>Device Keys</b> screen lists any keys you have already made. Tap the round "
        "<b>+</b> at the bottom right to add one.</p>"
        + _shot("add") +
        f"<p>On the <b>Issue Device Key</b> screen, {_provider(settings)}.</p>"
        + provider_shot +
        "<p>Type a <b>Key Name</b> such as Claude.</p>"
        + form_shot + access +
        "<p>Then press <b>Issue Key</b> and copy the key.</p></li>"
        "<li><b>Save the key on the setup page.</b>"
        f"<p>Open the <a href='/setup'>setup page</a>, press <b>{SIGN_IN_BUTTON}</b> and sign "
        "in with the Google account from step 1.</p>"
        + before +
        f"<p>Paste the key and press <b>{SAVE_BUTTON}</b>. The server checks the key with one "
        "read and stores it encrypted.</p>"
        + box +
        f"<p>You should see &ldquo;{SAVED_NOTE}&rdquo;</p>"
        + saved +
        "</li>"
        "<li><b>Add the connector in Claude.</b>"
        "<p>In Claude open <b>Customize</b>, then <b>Connectors</b>, then <b>Add custom "
        "connector</b>. Name it Hydros, paste the connector address from the table above, and "
        "add it. If Claude shows a choice of how to sign in, keep the one it picked.</p>"
        + _claude_sketch(a["connector"]) +
        "<p>Then press <b>Connect</b> and sign in with the same Google account. Claude moves "
        "these menus now and then; look for Connectors in its settings if yours differ.</p></li>"
        "<li><b>Try it.</b>"
        "<p>In a new chat, ask &ldquo;What is my tank's temperature right now?&rdquo; Claude "
        "should answer with your controller's own reading.</p>"
        + _TRY_SKETCH +
        "</li>"
        "</ol>"

        "<h2>Things to ask</h2><ul>"
        "<li>&ldquo;Are any alerts active on my controller?&rdquo;</li>"
        "<li>&ldquo;How has my pH moved over the last week?&rdquo;</li>"
        "<li>&ldquo;Which level sensors have been flapping this month?&rdquo;</li>"
        "<li>&ldquo;How long did each water change drain run last week?&rdquo;</li>"
        "<li>&ldquo;What did the event log record last night?&rdquo;</li>"
        "</ul>"
        "<p>Claude can read live readings and output levels, the alerts active now, logged "
        "history, how long each output or switch stayed on, and the event log. HYDROS keeps no "
        "history of past alerts, so Claude can't list those.</p>"

        "<div id=changes>" + _changes_section(settings) + "</div>"

        "<h2>What the server keeps</h2>"
        "<p>Your email address (to check it against the list), your device key (encrypted, "
        "and never shown back to anyone) and when you last used the connector. It passes your "
        "tank's readings to Claude and doesn't store them. The "
        "<a href='/privacy'>privacy policy</a> has the details, including who else sees "
        "what.</p>"
        "<p>To stop: on the setup page press "
        f"<b>{DELETE_BUTTON}</b>, revoke the key in the HYDROS app, and remove the connector "
        "in Claude.</p>"

        "<h2>If something goes wrong</h2>"
        "<table>"
        f"<tr><td>The setup page says &ldquo;{NOT_ON_LIST}&rdquo;</td><td>You signed in with "
        "a different Google account from the one you asked with, or your request hasn't been "
        f"approved yet. The <a href='{REQUEST_PATH}'>request page</a> shows where it stands.</td></tr>"
        f"<tr><td>The setup page says &ldquo;{KEY_REFUSED}&rdquo;</td><td>The key was made for "
        "another provider, or it was revoked. Make a new key in the HYDROS app and pick the "
        "provider again in step 2.</td></tr>"
        f"<tr><td>The setup page says &ldquo;{SESSION_EXPIRED}&rdquo;</td><td>The page was "
        "open too long. Start again from the setup page and paste the key once more.</td></tr>"
        f"<tr><td>Claude says &ldquo;{NO_KEY_YET}&rdquo;</td><td>You signed in to Claude's "
        "connector with a Google account that has no key saved. Use the same account in both "
        "places, or save a key for this one on the setup page.</td></tr>"
        + changes_row +
        "<tr><td>Claude can't connect, or asks you to sign in again and again</td><td>Check "
        "that the connector address ends in <code>" + html.escape(MCP_PATH) + "</code> and has "
        "no spaces, then remove the connector in Claude and add it again.</td></tr>"
        "</table>"

        "<h2>Questions</h2>"
        "<p>If someone invited you, ask them first. For a bug or an idea, open an issue on the "
        f"project's <a href='{contact}'>GitHub page</a>. Issues are public, so don't put keys "
        "or personal details in one.</p>"
        "<p class=note>HYDROS is a trademark of CoralVue. Claude is made by Anthropic.</p>"
    )


def add_guide_routes(mcp, settings: Settings) -> None:
    guide = guide_body(settings)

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
