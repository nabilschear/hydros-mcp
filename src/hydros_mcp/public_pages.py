"""The privacy policy at /privacy, the security page (/security), the terms of
use (/terms), robots.txt, and words the app page (/) shares.

Google asks for a home page and a privacy policy before an OAuth sign-in app
can be published (Google Auth Platform > Branding: "Application home page" and
"Application privacy policy link"). They have to be on an authorized domain,
so the server serves them itself on its own Cloud Run address. The home page
is the app page (app_page.py) as a signed-out visitor sees it.

The privacy page is static: no sign-in, no cookies, nothing read from the request.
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
POLICY_UPDATED = "December 18, 2026"
SECURITY_UPDATED = "December 17, 2026"
TERMS_UPDATED = "December 17, 2026"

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
        "this site starts the count again. With it the server notes when it last warned "
        "you about that and when you last signed in to keep it."
    ) if days else ""
    idle_delete = (f"<li>A saved key that goes {days} days without use is deleted on its own.</li>"
                   if days else "")
    kind = "connector" if settings.write_tools else "read-only connector"
    auto = " and ".join(settings.auto_approve_domains)
    auto_note = (
        f" If Google confirms your address is at {auto}, there is no wait: your address goes "
        "onto the list when you sign in, with a note that it was approved automatically."
    ) if auto else ""
    auto_mail = (
        " If you were approved automatically, they get one saying so, with your address."
    ) if auto else ""
    return (
        f"<p class=note>Last updated {POLICY_UPDATED}.</p>"
        f"<p>This policy covers this Hydros MCP server, the {kind} between a HYDROS "
        "reef controller and your AI assistant at this address. It's run by an individual for "
        "their own tank and a few people they invite (the &ldquo;operator&rdquo; below), not by "
        "CoralVue, Google or the maker of any assistant.</p>"
        "<div class=summary><b>In short</b><ul>"
        "<li>It keeps your email address and your device key, encrypted.</li>"
        "<li>Your tank's readings pass through to your assistant and aren't saved.</li>"
        "<li>Nothing is sold, shared or used for ads.</li>"
        "<li>You can delete your key, or leave, any time on the <a href='/'>app page</a>.</li>"
        "</ul></div>"

        "<h2>What the server keeps</h2><ul>"
        "<li><b>Your email address.</b> Google sign-in asks only for your email address "
        "(the <code>openid</code> and <code>email</code> scopes), which is checked against the "
        "list of accounts the operator allowed. That list of addresses is stored encrypted.</li>"
        "<li><b>Your request for access</b>, if you make one on the <a href='/'>app page</a>: your email address as Google gave it, the note you typed (if any) and the "
        "time, stored encrypted and shown only to the operator. Approving it moves your "
        "address onto the list and deletes the note. A request nobody answers is deleted after "
        "30 days. If it is turned down, your address is kept for 90 days, without the note, "
        "so the page can refuse a repeat; the operator can delete it sooner."
        f"{auto_note}</li>"
        "<li><b>Sign-in records for your assistant.</b> When you add the connector, your "
        "assistant registers with the server (its name and the address your sign-in returns "
        "to) and gets tokens to call it; the tokens Google issues for your sign-in "
        "are kept with them. All of this is stored encrypted and expires on its own.</li>"
        "<li><b>Your HYDROS device key</b>, if you save one on this site, with your "
        "controller's name, the date you saved it and, once you have asked for a change, "
        "whether HYDROS showed the key to be read only or able to make changes. "
        "It's stored encrypted, filed under a "
        "keyed hash of your email rather than the address, and never shown back to anyone."
        f"{idle_note}</li>"
        "<li><b>When you last used the connector</b>, filed under the same hash, so the operator "
        "can see who is active. With it, a short fingerprint of each device key you used and "
        "the quarter it was used in, because CoralVue bills the operator by the number of keys "
        "used in a quarter. A fingerprint can't be turned back into a key.</li>"
        "<li><b>Your time zone's name</b> (like America/Chicago), as your browser gives it when "
        "you're signed in on this site, filed with the same record, so an email to you gives "
        "dates in your own time.</li>"
        "<li><b>A short-lived HYDROS session</b> for your controller, stored encrypted until "
        "it expires, so the server doesn't have to open a new one on every question.</li>"
        "<li><b>Cookies</b>, only to keep you signed in on this site (up to 30 days, so the "
        "page shows where you are when you come back, and the admin page uses the same one; "
        "signing out removes it), and to finish a sign-in (up to 10 "
        "minutes; when you ask for access this one also holds your note while you sign in; the "
        "note is not sent to Google). The sign-in cookie holds your email address and is signed "
        "so it can't be changed. Once you're signed in, one more cookie holds your time zone's "
        "name (up to 30 days; signing out removes it too). No analytics, advertising or tracking cookies.</li>"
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
        "email with the address you asked with (never your note)."
        f"{auto_mail} Google carries the mail, and "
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
        "<li>Delete your saved device key yourself on the <a href='/'>app page</a>.</li>"
        f"{idle_delete}"
        "<li>A request for access that is still waiting, or was turned down: ask the operator "
        "to delete it, or wait for it to be deleted as described above.</li>"
        "<li>Leave the server yourself with <b>Leave this server</b> on the app page, or ask the "
        "operator to remove your account. Either deletes your allow-list entry, your "
        "saved device key and your last-used record, with your time zone's name, at once, "
        "and the server stops accepting "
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


def security_body(settings: Settings) -> str:
    """How the server keeps keys and data safe: only what the code and its setup do.

    Keep it in step with the code, as with the privacy policy."""
    source, _ = _source_links(settings)
    days = settings.key_idle_days
    if settings.write_tools:
        changes = (
            "<li><b>You choose read or write.</b> You pick it in the HYDROS app when you make the "
            "key. With a <b>Read only</b> key, HYDROS itself refuses any change.</li>"
            "<li><b>Changes only when you ask.</b> With a write key, your assistant can change "
            "an output or the mode only when you ask it to, never schedules or settings. Each "
            "change is checked against your controller's own list first, sent once, and written "
            f"to the server's log. One person can send at most {settings.write_limit_per_minute} "
            f"a minute and {settings.write_limit_per_hour} an hour (clearing an override is "
            "never limited).</li>"
        )
    else:
        changes = ("<li><b>Read only.</b> This server never changes anything on your "
                   "controller.</li>")
    idle = (f"<li><b>Unused keys switch off.</b> A saved key that goes {days} days without use "
            "is deleted.</li>" if days else "")
    return (
        f"<p class=note>Last updated {SECURITY_UPDATED}.</p>"
        "<p>How this server keeps your HYDROS controller and your details safe, in short.</p>"

        "<h2>Who can get in</h2><ul>"
        "<li><b>Google sign-in.</b> You sign in with Google, which shares only your email "
        "address. The server never sees your Google password.</li>"
        "<li><b>Invite only.</b> Only accounts the owner lets in can save a key or use the "
        "connector.</li>"
        "<li><b>Your assistant asks first.</b> When you add the connector, you sign in with "
        "Google and approve it on a page that names your assistant. The server sends the sign-in "
        "only back to assistants on a fixed list.</li>"
        "</ul>"

        "<h2>Your device key</h2><ul>"
        "<li><b>Locked away.</b> It's checked with one read, then stored encrypted. It's never "
        "shown back to anyone, the owner included, and never written to the logs.</li>"
        "<li><b>Only your tank.</b> Your assistant uses only the key you saved, so it can reach "
        "only your own controller.</li>"
        "<li><b>Only to CoralVue.</b> The key is sent only to CoralVue's official HYDROS API, "
        "over HTTPS.</li>"
        f"{changes}{idle}"
        "</ul>"

        "<h2>Your data</h2><ul>"
        "<li><b>Readings aren't saved.</b> They pass through to your assistant and are held "
        "in memory for a few minutes at most, to save repeat calls.</li>"
        "<li><b>Encrypted storage.</b> What the server does keep (who's allowed in, saved keys, "
        "sign-in records) is encrypted with a key only the server holds.</li>"
        "<li><b>Quiet logs.</b> The logs hold no email addresses, keys, readings or sensor "
        "names.</li>"
        "<li><b>No tracking.</b> No ads, analytics or tracking cookies. The only script on "
        "these pages is the site's own few lines for the Copy buttons and for showing times "
        "in your own time zone.</li>"
        "</ul>"

        "<h2>You stay in control</h2><ul>"
        "<li>Delete your saved key, or leave the server, any time on the <a href='/'>app page</a>.</li>"
        "<li>Revoke the key in the HYDROS app to cut it off.</li>"
        "<li>Remove the connector in your assistant, and this app's access in your Google "
        "Account.</li>"
        "</ul>"

        "<p>More on what's kept and for how long is in the <a href='/privacy'>privacy policy</a>. "
        f"The full source code is <a href='{source}'>public</a>, so you can check all of this "
        "against what the server actually does.</p>"
    )


def terms_body(settings: Settings) -> str:
    """Short terms of use, in plain words."""
    source, _ = _source_links(settings)
    mail = contact_link(settings)
    if settings.write_tools:
        changes = (
            "<li><b>Your tank, your call.</b> With a write-access key, your assistant can change "
            "outputs and the mode when you ask it to. HYDROS applies those changes without the "
            "controller's usual safety checks. Check what your assistant is about to do, and "
            "you're responsible for what you ask it to change.</li>"
        )
    else:
        changes = ("<li><b>Your tank, your call.</b> Answers come from an AI assistant and can be "
                   "wrong. Check anything important on the controller itself.</li>")
    return (
        f"<p class=note>Last updated {TERMS_UPDATED}.</p>"
        "<p>By using this server you agree to these few terms.</p><ul>"
        "<li><b>Free, as is.</b> This is a free hobby server, offered with no warranty. It may "
        "be slow, down, or wrong at times.</li>"
        f"{changes}"
        "<li><b>Not CoralVue.</b> It's an independent project, not made or supported by "
        "CoralVue. For problems with your controller, contact CoralVue.</li>"
        "<li><b>Access can end.</b> The person who runs this server can remove anyone's access, "
        "or shut it down, at any time. You can leave any time on the <a href='/'>app page</a>.</li>"
        "<li><b>Use it fairly.</b> Use only your own controller and your own device key, and "
        "don't try to get around the server's limits or reach anyone else's data.</li>"
        "<li><b>Your details.</b> What's kept and why is in the "
        "<a href='/privacy'>privacy policy</a>.</li>"
        "</ul>"
        + (f"<p>Questions: email {mail}.</p>" if mail else "")
        + f"<p class=note>The <a href='{source}'>source code</a> is open, under the MIT license.</p>"
    )


ROBOTS = "User-agent: *\nAllow: /$\nAllow: /privacy\nAllow: /security\nAllow: /terms\nDisallow: /\n"


def add_public_routes(mcp, settings: Settings) -> None:
    privacy = privacy_body(settings)
    security = security_body(settings)
    terms = terms_body(settings)

    @mcp.custom_route("/terms", methods=["GET"])
    async def terms_page(_: Request) -> Response:
        return render(terms, title=f"{TITLE} terms of use")

    @mcp.custom_route("/robots.txt", methods=["GET"])
    async def robots(_: Request) -> Response:
        return Response(ROBOTS, media_type="text/plain",
                        headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"})

    @mcp.custom_route("/security", methods=["GET"])
    async def security_page(_: Request) -> Response:
        return render(security, title=f"{TITLE} security")

    @mcp.custom_route("/privacy", methods=["GET"])
    async def privacy_page(_: Request) -> Response:
        return render(privacy, title=f"{TITLE} privacy policy")
