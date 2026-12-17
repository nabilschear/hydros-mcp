"""Public pages: a home page at / and a privacy policy at /privacy.

Google asks for both before an OAuth sign-in app can be published (Google
Auth Platform > Branding: "Application home page" and "Application privacy
policy link"). They have to be on an authorized domain, so the server serves
them itself on its own Cloud Run address.

Both pages are static: no sign-in, no cookies, nothing read from the request.
Keep the privacy policy in step with what the code stores and does; if you
change what's kept (auth.py, tenants.py, access.py) or what the server can do
on a controller (the write tools in server.py), update it and POLICY_UPDATED.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlparse

from starlette.requests import Request
from starlette.responses import Response

from .config import DEFAULT_SOURCE_URL, Settings
from .setup_page import render

TITLE = "Hydros MCP"
POLICY_UPDATED = "December 17, 2026"

# Said in plain words on the home page and the setup guide (and in the README).
UNOFFICIAL = (
    "<p><b>Unofficial.</b> Hydros MCP is an independent open source project. It is not "
    "affiliated with, made by or endorsed by CoralVue.</p>"
)

# The assistants named on the public pages: the ones the setup guide has steps for.
ASSISTANTS = "Claude, ChatGPT, Gemini and others"
MARKS = "HYDROS is a trademark of CoralVue. The assistants named here belong to their makers."

_CAN_CHANGE = (
    "override an output (force it on, off or to a level), clear an override, send an "
    "output's one-off command, or switch the operating mode"
)


def _source_links(settings: Settings) -> tuple[str, str]:
    """(source page, contact page) as escaped https URLs."""
    url = (settings.source_url or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        url = DEFAULT_SOURCE_URL
        parsed = urlparse(url)
    contact = f"{url}/issues" if parsed.netloc == "github.com" else url
    return html.escape(url, quote=True), html.escape(contact, quote=True)


_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


def contact_link(settings: Settings) -> str:
    """A mail link to CONTACT_EMAIL, or "" when it is unset or not one plain address."""
    address = (settings.contact_email or "").strip()
    if len(address) > 254 or not _ADDRESS.fullmatch(address):
        return ""
    return f"<a href='mailto:{address}'>{address}</a>"


def home_body(settings: Settings) -> str:
    source, _ = _source_links(settings)
    mail = contact_link(settings)
    if settings.write_tools:
        what = (
            "<p>Hydros MCP is a connector between a CoralVue HYDROS reef aquarium controller "
            f"and an AI assistant ({ASSISTANTS}). It lets your assistant look at a tank's live "
            "readings, logged history, output "
            "run times and event log through CoralVue's official HYDROS API, so you can ask "
            "questions like &ldquo;why is my water change taking so long?&rdquo;</p>"
            "<p>With a <b>Read only</b> HYDROS device key it is read-only: it can't change "
            "anything on the controller. If you choose to make your device key with write "
            "access, your assistant can "
            f"also, when you ask it to, {_CAN_CHANGE}. It can't change "
            "schedules or settings.</p>"
        )
        key = "HYDROS device key (read-only unless they choose write access)"
    else:
        what = (
            "<p>Hydros MCP is a <b>read-only</b> connector between a CoralVue HYDROS reef "
            f"aquarium controller and an AI assistant ({ASSISTANTS}). It lets your assistant "
            "look at a tank's live readings, "
            "logged history, output run times and event log through CoralVue's official "
            "HYDROS API, so you can ask questions like &ldquo;why is my water change taking so "
            "long?&rdquo; It can't change outputs, modes or settings on the controller.</p>"
        )
        key = "read-only HYDROS device key"
    return (
        what + UNOFFICIAL +
        "<p>This copy is run by an individual reef keeper for their own tank and a few people "
        "they invite. Only Google accounts on its allow-list can use it; if you have a HYDROS "
        "controller you can <a href='/request'>ask for access</a>. It isn't made or run "
        "by CoralVue, Google or the maker of any assistant.</p>"
        "<h2>Links</h2><ul>"
        "<li><a href='/request'>Ask for access</a>: sign in with Google to ask the person who "
        "runs this server to add you, and see where your request stands.</li>"
        "<li><a href='/guide'>Setup guide</a>: step by step, from asking for access to asking "
        "your assistant about your tank.</li>"
        "<li><a href='/privacy'>Privacy policy</a></li>"
        "<li><a href='/setup'>Setup page</a>: people on the list sign in here to save their own "
        f"{key}.</li>"
        f"<li><a href='{source}'>Source code</a>: the whole server is open source.</li>"
        + (f"<li>Contact: {mail}</li>" if mail else "") +
        "</ul>"
        f"<p class=note>{MARKS}</p>"
    )


def privacy_body(settings: Settings) -> str:
    source, contact = _source_links(settings)
    mail = contact_link(settings)
    if settings.write_tools:
        does_title = "What the server reads and changes"
        changes = (
            "</p><p><b>Changes.</b> With a device key you created as <b>Read only</b>, the server "
            "can't change anything on your controller; HYDROS itself refuses. The access you "
            "pick when you make the key is the whole choice, and to change it you replace the "
            "key. If you saved a key "
            f"with write access, then when you ask your assistant to, the server can {_CAN_CHANGE} on "
            "your controller, through the same API. It sends CoralVue the change you asked for "
            "(which output, and the value, command or mode). So that a change can be traced "
            "afterwards, each one is also written to the server's log: the time, a keyed hash "
            "standing in for your account, the output's ID on your controller (not its name), "
            "the value, command or mode, and whether the controller confirmed it. The log is "
            "kept by Google Cloud for 30 days unless the operator changes that. To prevent "
            "runaway changes, the server also limits how many one person can send in a minute "
            "and in an hour; clearing an override is never limited. It can't "
            "change schedules or settings, and it never makes a change on its own."
        )
        limit = (
            "A <b>Read only</b> device key limits that to reading your tank's data; a key with "
            "write access would also allow the changes described above. You can revoke either "
            "in the HYDROS app at any time."
        )
        sent = "request"
        logged_changes = " Changes sent to a controller are logged too, as described below."
    else:
        does_title = "What the server reads"
        changes = " The server never changes anything on your controller."
        limit = (
            "A <b>Read only</b> device key limits that to reading your tank's data, and you "
            "can revoke it in the HYDROS app at any time."
        )
        sent = "read"
        logged_changes = ""
    days = settings.key_idle_days
    idle_note = (
        f" If it goes {days} days without use, the server deletes it; using it or signing in to "
        "the setup page starts the count again. With it the server notes when it last warned "
        "you about that and when you last signed in to keep it."
    ) if days else ""
    idle_delete = (f"<li>A saved key that goes {days} days without use is deleted on its own.</li>"
                   if days else "")
    kind = "connector" if settings.write_tools else "read-only connector"
    return (
        f"<p class=note>Last updated {POLICY_UPDATED}.</p>"
        f"<p>This policy covers this Hydros MCP server, the {kind} between a HYDROS "
        "reef controller and your AI assistant at this address. It's run by an individual for "
        "their own tank and a few people they invite (the &ldquo;operator&rdquo; below), not by "
        "CoralVue, Google or the maker of any assistant.</p>"

        "<h2>What the server keeps</h2><ul>"
        "<li><b>Your email address.</b> Google sign-in asks only for your email address "
        "(the <code>openid</code> and <code>email</code> scopes), which is checked against the "
        "list of accounts the operator allowed. That list of addresses is stored encrypted.</li>"
        "<li><b>Your request for access</b>, if you make one on the <a href='/request'>request "
        "page</a>: your email address as Google gave it, the note you typed (if any) and the "
        "time, stored encrypted and shown only to the operator. Approving it moves your "
        "address onto the list and deletes the note. A request nobody answers is deleted after "
        "30 days. If it is turned down, your address is kept for 90 days, without the note, "
        "so the page can refuse a repeat; the operator can delete it sooner.</li>"
        "<li><b>Sign-in records for your assistant.</b> When you add the connector, your "
        "assistant registers with the server (its name and the address your sign-in returns "
        "to) and gets tokens to call it; the tokens Google issues for your sign-in "
        "are kept with them. All of this is stored encrypted and expires on its own.</li>"
        "<li><b>Your HYDROS device key</b>, if you save one on the setup page, with your "
        "controller's name, the date you saved it and, once you have asked for a change, "
        "whether HYDROS showed the key to be read only or able to make changes. "
        "It's stored encrypted, filed under a "
        "keyed hash of your email rather than the address, and never shown back to anyone."
        f"{idle_note}</li>"
        "<li><b>When you last used the connector</b>, filed under the same hash, so the operator "
        "can see who is active. With it, a short fingerprint of each device key you used and "
        "the quarter it was used in, because CoralVue bills the operator by the number of keys "
        "used in a quarter. A fingerprint can't be turned back into a key.</li>"
        "<li><b>A short-lived HYDROS session</b> for your controller, stored encrypted until "
        "it expires, so the server doesn't have to open a new one on every question.</li>"
        "<li><b>Cookies</b>, only to keep you signed in to the setup page (up to 8 hours) or "
        "the operator's admin page (up to 1 hour) and to finish a sign-in (up to 10 minutes; on "
        "the request page this one also holds your note while you sign in; the note is not sent to Google). No analytics, "
        "advertising or tracking cookies.</li>"
        "</ul>"
        "<p>Stored data lives in Google Cloud (Firestore), encrypted with a key only this server "
        "holds. The logs (kept by Google Cloud) record each request's time, page and IP "
        "address, which tool ran, how long it took and whether it failed, and events like "
        "&ldquo;a user saved a device key&rdquo; or &ldquo;a request for access came in&rdquo; "
        "(which the operator may be alerted to by email), and whether an email to you went. "
        "They hold no email addresses, notes, keys, "
        f"readings or sensor names.{logged_changes}</p>"

        f"<h2>{does_title}</h2>"
        "<p>When you ask your assistant something that needs your tank's data, the server reads it from "
        "CoralVue's official HYDROS API with your device key: live readings, output "
        "levels, logged history, the event log and the list of what can be controlled. It "
        "passes the answer to your assistant and doesn't store it; the latest state is held in memory "
        "for up to 30 seconds, and the list of what can be controlled for up to 5 minutes, to "
        f"avoid repeat calls.{changes}</p>"

        "<h2>Who else sees it</h2><ul>"
        "<li><b>Google</b> handles sign-in and hosts the server and its storage.</li>"
        "<li><b>CoralVue</b> receives your device key and the server's provider key with each "
        f"{sent}, as its API requires.</li>"
        "<li><b>Email.</b> If the operator has turned on email, the server writes to the address "
        "you signed in with, through a Gmail account the operator runs: once when your request "
        "comes in, once when it's approved or turned down, and, if your saved key goes unused, "
        "once a few days before it is switched off and once when it is. Nothing else is ever "
        "sent to you. When your request comes in, the operator and any admins also get an "
        "email with the address you asked with (never your note). Google carries the mail, and "
        "a copy stays in that account's sent mail, which the operator can read.</li>"
        "<li><b>The company behind your assistant</b> (Anthropic for Claude, OpenAI for "
        "ChatGPT, Google for Gemini, and so on) receives the answers the server gives your "
        "assistant in your conversations, under the terms of your own account with it. The "
        "server answers only the assistant you connected and signed in from.</li>"
        "</ul>"
        "<p>Nothing is sold, used for advertising, or shared with anyone else.</p>"
        "<p>The operator holds the server's secret, so in principle could decrypt the keys it "
        f"stores. {limit}</p>"

        "<h2>Deleting your data</h2><ul>"
        "<li>Delete your saved device key yourself on the <a href='/setup'>setup page</a>.</li>"
        f"{idle_delete}"
        "<li>A request for access that is still waiting, or was turned down: ask the operator "
        "to delete it, or wait for it to be deleted as described above.</li>"
        "<li>Ask the operator to remove your account. That deletes your allow-list entry, your "
        "saved device key and your last-used record at once, and the server stops accepting "
        "your sign-in within a minute. The fingerprint of a key you used is kept for that "
        "quarter and the next, with nothing that says it was yours, so the count of keys "
        "stays right.</li>"
        "<li>To cut off access completely, also revoke the device key in the HYDROS app, remove "
        "the connector in your assistant, and remove this app's access in your Google Account's "
        "security settings.</li>"
        "</ul>"

        "<h2>Contact</h2>"
        + (f"<p>Questions about this policy, or to ask the operator for something above: email "
           f"{mail}. You can also open an issue on the project's "
           f"<a href='{contact}'>GitHub page</a>. Issues are public, so don't put keys or "
           "personal details in one.</p>" if mail else
           f"<p>Questions about this policy: open an issue on the project's "
           f"<a href='{contact}'>GitHub page</a>. Issues are public, so don't put keys or personal "
           "details in one. If you were invited, you can also ask the person who invited you.</p>") +
        f"<p class=note>The server's full source code is <a href='{source}'>public</a>, so you "
        "can check everything above against what it actually does.</p>"
    )


def add_public_routes(mcp, settings: Settings) -> None:
    home = home_body(settings)
    privacy = privacy_body(settings)

    @mcp.custom_route("/", methods=["GET"])
    async def home_page(_: Request) -> Response:
        return render(home, title=TITLE)

    @mcp.custom_route("/privacy", methods=["GET"])
    async def privacy_page(_: Request) -> Response:
        return render(privacy, title=f"{TITLE} privacy policy")
