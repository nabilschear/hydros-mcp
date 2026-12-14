"""The setup guide at /guide: from an invitation to asking Claude about a tank.

A public, static page like the home and privacy pages: no sign-in, no cookies,
nothing read from the request, the same look and security headers (it goes
through `render`). The home page links to it. The code and the issues page
stay on GitHub; this is the page to send an invited person.

Three things keep it easy to keep right:

- Addresses. Every address on the page comes from `addresses`, which builds
  them from `Settings.site` (the BASE_URL setting) and `MCP_PATH`. Moving the
  server to another domain changes BASE_URL and nothing here.
- The steps people take on the setup page are quoted from the setup page: its
  button names and messages are the constants below, and
  `tests/test_guide_page.py` fails if the setup page or the server stops
  saying them. If you change those words, change them here too.
- Reading versus changing has its own function, `_changes_section`, because
  it is the part most likely to change. It must match what the setup page and
  the write tools do today.
"""

from __future__ import annotations

import html

from starlette.requests import Request
from starlette.responses import Response

from .config import MCP_PATH, Settings
from .public_pages import TITLE, UNOFFICIAL, _CAN_CHANGE, _source_links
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
QUOTED = {
    "setup_page.py": (SIGN_IN_BUTTON, SAVE_BUTTON, DELETE_BUTTON, SAVED_NOTE,
                      NOT_ON_LIST, KEY_REFUSED, SESSION_EXPIRED),
    "tenants.py": (NO_KEY_YET,),
    "hydros.py": (READ_ONLY_KEY,),
}


def addresses(settings: Settings) -> dict[str, str]:
    """Every address the guide shows, escaped, built from the one BASE_URL setting."""
    site = html.escape(settings.site, quote=True)
    return {
        "home": f"{site}/",
        "guide": f"{site}{GUIDE_PATH}",
        "setup": f"{site}/setup",
        "connector": f"{site}{MCP_PATH}",
        "privacy": f"{site}/privacy",
    }


def _provider(settings: Settings) -> str:
    """How the guide names the provider to pick in the HYDROS app."""
    name = " ".join((settings.provider_name or "").split())[:60]
    if name:
        return f"pick <b>{html.escape(name)}</b> from the list of providers, which is in alphabetical order"
    return ("pick this server's provider from the list of providers (the person who invited you "
            "can tell you its name)")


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
        "<p>The key you made in this guide is <b>Read only</b>, so Claude can only read your "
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
            "set <b>Permissions</b> to <b>Read only</b>. It may already show Read &amp; write, so "
            "check it. Read only is all you need to ask questions, and it means nothing on your "
            "controller can be changed with this key"
        )
        changes_row = (
            f"<tr><td>Claude says &ldquo;{READ_ONLY_KEY}&rdquo;</td><td>You asked for a change "
            "and your key is a Read only one, so nothing was changed. See "
            "<a href='#changes'>Letting Claude change things</a>.</td></tr>"
        )
    else:
        access = ("set <b>Permissions</b> to <b>Read only</b>, which is all this server uses. It may "
                  "already show Read &amp; write, so check it")
        changes_row = ""
    return (
        "<p>This guide is for people invited to this server. It takes you from an invitation "
        "to asking Claude about your tank.</p>"
        + UNOFFICIAL +

        "<h2>Addresses</h2>"
        "<table>"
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
        "<li>A Google account. The person who runs this server adds it to the server's list; "
        "until then nothing here lets you in.</li>"
        "<li>A Claude account that can add a custom connector.</li>"
        "</ul>"

        "<h2>Set it up</h2><ol>"
        "<li><b>Get on the list.</b> Tell the person who invited you which Google address you "
        "will sign in with, and wait until they say it is added.</li>"
        "<li><b>Make a device key in the HYDROS app.</b> On the app's main screen open the "
        "menu at the top right and tap <b>Device Properties</b>. Scroll to the bottom of that "
        "screen and tap <b>Manage Device Keys</b> (some versions of the app call it Manage API "
        "Keys), then add a key. On the "
        f"<b>Issue Device Key</b> screen, {_provider(settings)}. Type a <b>Key Name</b> such as "
        f"Claude, and {access}. Then press <b>Issue Key</b> and copy the key. "
        "One key covers a whole collective.</li>"
        f"<li><b>Save the key on the setup page.</b> Open the <a href='/setup'>setup page</a>, "
        f"press <b>{SIGN_IN_BUTTON}</b>, sign in with the address from step 1, paste the key "
        f"and press <b>{SAVE_BUTTON}</b>. The server checks the key with one read and stores it "
        f"encrypted. You should see &ldquo;{SAVED_NOTE}&rdquo;</li>"
        "<li><b>Add the connector in Claude.</b> In Claude open <b>Customize</b>, then "
        "<b>Connectors</b>, then <b>Add custom connector</b>. Name it Hydros, paste the "
        "connector address from the table above, and add it. Then press <b>Connect</b> and "
        "sign in with the same Google account. Claude moves these menus now and then; look "
        "for Connectors in its settings if yours differ.</li>"
        "<li><b>Try it.</b> In a new chat, ask &ldquo;What is my tank's temperature right "
        "now?&rdquo; Claude should answer with your controller's own reading.</li>"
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
        "a different Google address from the one you gave, or it hasn't been added yet. Ask "
        "the person who invited you.</td></tr>"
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
        "<p>Ask the person who invited you first. For a bug or an idea, open an issue on the "
        f"project's <a href='{contact}'>GitHub page</a>. Issues are public, so don't put keys "
        "or personal details in one.</p>"
        "<p class=note>HYDROS is a trademark of CoralVue. Claude is made by Anthropic.</p>"
    )


def add_guide_routes(mcp, settings: Settings) -> None:
    guide = guide_body(settings)

    @mcp.custom_route(GUIDE_PATH, methods=["GET"])
    async def guide_page(_: Request) -> Response:
        return render(guide, title=GUIDE_TITLE)
