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
SECURITY_UPDATED = "December 18, 2026"
TERMS_UPDATED = "December 18, 2026"

# The one note at the foot of every page: unofficial, and whose names these are.
NOTICE = (
    "<b>Unofficial.</b> Hydros MCP is an independent open source project, not affiliated with or "
    "endorsed by CoralVue. HYDROS is a trademark of CoralVue. The AI assistants named here belong to "
    "their makers."
)

# Who wrote the project. A copy someone else runs is still his code, so this is
# said on every server; who runs a server comes from OPERATOR_NAME.
AUTHOR = "Nabil Schear"

_NAME = re.compile(r"[^\W\d_][\w .,'-]*")


def operator_name(settings: Settings) -> str:
    """OPERATOR_NAME, escaped, when it is one short plain name; else ""."""
    name = " ".join((settings.operator_name or "").split())
    if not name or len(name) > 60 or not _NAME.fullmatch(name):
        return ""
    return html.escape(name, quote=True)


def about(settings: Settings) -> str:
    """One or two sentences: what the project is, who made it, who runs this server."""
    name = operator_name(settings)
    what = "Hydros MCP is a free, open source project for the HYDROS community, made"
    rest = "(the &ldquo;operator&rdquo; below), not by CoralVue, Google or the maker of any AI assistant."
    if name == AUTHOR:
        return f"{what} and run by {AUTHOR}, an individual {rest}"
    who = f"{name}, an individual" if name else "an individual"
    return f"{what} by {AUTHOR}. This server is run by {who} {rest}"


# The AI assistants named on the public pages: the ones the setup guide has steps for.
ASSISTANTS = "Claude, ChatGPT, Gemini and others"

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


def contact_address(settings: Settings) -> str:
    """CONTACT_EMAIL when it is one plain address, else ""."""
    address = (settings.contact_email or "").strip()
    return address if len(address) <= 254 and _ADDRESS.fullmatch(address) else ""


def page_footer(settings: Settings) -> str:
    """Every page's foot: one row of links, then the unofficial note. No copyright line."""
    source, _ = _source_links(settings)
    on_github = source.startswith("https://github.com/")
    links = [f"<a href='{source}'>{'Source on GitHub' if on_github else 'Source code'}</a>"]
    if on_github:
        links.append(f"<a href='{source}/blob/HEAD/LICENSE'>MIT License</a>")
    links += ["<a href='/security'>Security</a>", "<a href='/privacy'>Privacy</a>", "<a href='/terms'>Terms</a>"]
    address = contact_address(settings)
    if address:
        links.append(f"<a href='mailto:{address}'>Contact</a>")
    return f"<footer class=foot><nav aria-label=Footer>{''.join(links)}</nav><p class=note>{NOTICE}</p></footer>"


def _row(what: str, why: str, how_long: str) -> str:
    return (f"<tr><td data-label=What>{what}</td><td data-label=Why>{why}</td>"
            f"<td data-label='How long'>{how_long}</td></tr>")


def privacy_body(settings: Settings) -> str:
    source, contact = _source_links(settings)
    mail = contact_link(settings)
    if settings.write_tools:
        does_title = "What the server reads and changes"
        changes = (
            "</p><p><b>Changes.</b> With a device key you created as <b>Read only</b>, the server "
            "can't change anything on your controller; HYDROS itself refuses. If you saved a key "
            f"with write access, then when you ask your AI assistant to, the server can {_CAN_CHANGE} on "
            "your controller, through the same API. So that a change can be traced "
            "afterwards, each one is written to the server's log: the time, a keyed hash "
            "standing in for your account, the output's ID on your controller (not its name), "
            "the value, command or mode, and whether the controller confirmed it. The server "
            "limits how many changes one person can send in a minute "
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
    idle_row = f" A key that goes {days} days without use is deleted." if days else ""
    idle_kept = (" With the key, the server notes when it last warned you that it was going unused "
                 "and when you last signed in to keep it.") if days else ""
    idle_delete = (f"<li>A saved key that goes {days} days without use is deleted on its own.</li>"
                   if days else "")
    idle_mail = (", a few days before an unused key is switched off, and when it is"
                 if days else "")
    auto = " and ".join(settings.auto_approve_domains)
    auto_note = (
        " For now there is no wait: anyone Google confirms is let in as soon as they sign in, "
        "and the list notes that it was automatic."
    ) if not settings.approvals else (
        f" If Google confirms your address is at {auto}, there is no wait: you are let in as "
        "soon as you sign in, and the list notes that it was automatic."
    ) if auto else ""
    auto_mail = (
        " If you were approved automatically, they get one saying so, with your address."
    ) if auto or not settings.approvals else ""
    rows = "".join([
        _row("<b>Your email address</b>",
             "To check you're on the list of people let in. Google sign-in shares nothing else "
             "(the <code>openid</code> and <code>email</code> scopes).",
             "Until you leave or the operator removes you."),
        _row("<b>Your request for access</b>: your email address and the time",
             "The first time you sign in on the <a href='/'>app page</a>, that asks the operator "
             "to let you in.",
             "Until it's answered. With no answer it's deleted after 30 days. If it's turned "
             "down, your address is kept for 90 days so the page can refuse a repeat."
             f"{auto_note}"),
        _row("<b>Your HYDROS device key</b>, with your controller's name, the date you saved it "
             "and, once you've asked for a change, whether the key can make changes",
             "To read your tank when you ask.",
             f"Until you delete it or leave.{idle_row}"),
        _row("<b>When you last used the connector</b>, a short fingerprint of each key you used, "
             "and your time zone's name (like America/Chicago)",
             "So the operator can see who's active, count keys the way CoralVue bills for them, "
             "and email you dates in your own time.",
             "Until you leave. A fingerprint stays for its quarter and the next, with nothing "
             "that says it was yours."),
        _row("<b>Sign-in records for your AI assistant</b>: its name, the address your sign-in "
             "returns to, and sign-in tokens (Google's included)",
             "So your AI assistant stays connected.",
             "The tokens expire on their own, the longest after a year. The AI assistant's name "
             "and return address stay."),
        _row("<b>A HYDROS session</b> for your controller",
             "So the server doesn't open a new one for every question.",
             "Until it expires, a few hours."),
        _row("<b>Cookies</b>: one holds your email address, signed so it can't be changed; "
             "one holds your time zone's name",
             "To keep you signed in on this site and show times in your zone. No analytics, "
             "advertising or tracking cookies.",
             "Up to 30 days. Signing out removes them. One more lasts up to 10 minutes, to "
             "finish a sign-in."),
    ])
    return (
        f"<p class=note>Last updated {POLICY_UPDATED}.</p>"
        f"<p>{about(settings)}</p>"
        "<div class=summary><b>TL;DR</b><ul>"
        "<li><b>Kept:</b> your email address and your HYDROS device key, both encrypted.</li>"
        "<li><b>Never kept:</b> your tank's readings. They pass through to your AI assistant and "
        "aren't saved.</li>"
        "<li><b>Never sold,</b> shared or used for ads.</li>"
        "<li><b>Yours to delete:</b> delete your key, or leave, any time on the "
        "<a href='/'>app page</a>.</li>"
        "</ul></div>"

        "<h2>What's kept, why, and for how long</h2>"
        f"<table class=rows><tr><th>What</th><th>Why</th><th>How long</th></tr>{rows}</table>"
        "<p>Everything in this list except the cookies is stored in Google Cloud (Firestore), "
        "encrypted with a secret only this server holds. Your device key is filed under a keyed "
        "hash of your email address rather than the address, and is never shown back to anyone."
        f"{idle_kept} A fingerprint can't be turned back into a key.</p>"

        f"<h2>{does_title}</h2>"
        "<p>When you ask your AI assistant something that needs your tank's data, the server reads it from "
        "CoralVue's official HYDROS API with your device key: live readings, output "
        "levels, logged history, the event log and the list of what can be controlled. It "
        "passes the answer to your AI assistant and doesn't save it. To avoid repeat calls it holds a "
        "little in memory, never on disk: the latest state for up to 30 seconds, the lists of "
        "what's logged and what can be controlled for up to 5 minutes, and the names of what "
        f"you recently asked about until the server restarts.{changes}</p>"

        "<h2>Who else sees it</h2><ul>"
        "<li><b>Google</b> handles sign-in and hosts the server and its storage.</li>"
        "<li><b>CoralVue</b> receives your device key and the server's provider key with each "
        f"{sent}, as its API requires.</li>"
        "<li><b>Email.</b> If the operator has turned on email, the server writes to the address "
        "you signed in with, through a Gmail account the operator runs. At most: when your "
        f"request comes in and when it's approved or turned down{idle_mail}. When your request comes in, the operator and any "
        "admins also get an email with the address you asked with."
        f"{auto_mail} Google carries the mail, and "
        "a copy stays in that account's sent mail, which the operator can read.</li>"
        "<li><b>The company behind your AI assistant</b> (Anthropic for Claude, OpenAI for "
        "ChatGPT, Google for Gemini, and so on) receives the answers the server gives your AI "
        "assistant in your conversations, under the terms of your own account with it. The "
        "server answers only the AI assistant you connected and signed in from.</li>"
        "</ul>"
        "<p>Nothing is sold, used for advertising, or shared with anyone else.</p>"
        "<p>The operator holds the server's secret, so in principle could decrypt the keys it "
        f"stores. {limit}</p>"

        "<details><summary>What the logs hold</summary>"
        "<p>Google Cloud keeps the server's logs, for 30 days unless the operator changes that. "
        "Google Cloud's own request log records each request's time, page and IP address. The "
        "server adds which tool ran, how long it took and whether it failed, events like "
        "&ldquo;a user saved a device key&rdquo; or &ldquo;a request for access came in&rdquo;, "
        "and whether an email to you went. The server's own lines leave out email addresses, "
        "keys, readings and sensor names; an unexpected error also logs where in the code it "
        f"failed.{logged_changes}</p></details>"

        "<h2>Deleting your data</h2><ul>"
        "<li>Delete your saved device key yourself on the <a href='/'>app page</a>.</li>"
        f"{idle_delete}"
        "<li>A request for access that is still waiting, or was turned down: ask the operator "
        "to delete it, or wait for it to be deleted as described above.</li>"
        "<li>Leave the server yourself with <b>Leave this server</b> on the app page, or ask the "
        "operator to remove your account. Either deletes your allow-list entry, your "
        "saved device key and your last-used record, with your time zone's name, at once, "
        "and the server stops accepting "
        "your sign-in within a minute. Your AI assistant's sign-in tokens stop working then and "
        "expire as described above.</li>"
        "<li>To cut off access completely, also revoke the device key in the HYDROS app, remove "
        "the connector in your AI assistant, and remove this app's access in your Google Account's "
        "security settings.</li>"
        "</ul>"

        "<h2>Contact</h2>"
        + (f"<p>Questions about this policy, or to ask the operator for something above: email "
           f"{mail}. You can also open an issue on the project's "
           f"<a href='{contact}'>GitHub page</a>. Issues are public, so don't put keys or "
           "personal details in one.</p>" if mail else
           f"<p>Questions about this policy: open an issue on the project's "
           f"<a href='{contact}'>GitHub page</a>. Issues are public, so don't put keys or personal "
           "details in one.</p>") +
        f"<p class=note>The server's full source code is <a href='{source}'>public</a>, so you "
        "can check everything above against what it actually does.</p>"
    )


# The security page's picture: page markup, not an image, so it follows light
# and dark and reads on a phone. Every label is something the code does.
_LOCK = ("<svg viewBox='0 0 24 24' width='12' height='12' fill='none' stroke='currentColor' "
         "stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
         "<rect x='4' y='10' width='16' height='11' rx='2'/><path d='M8 10V7a4 4 0 0 1 8 0v3'/></svg>")
_BOTH_WAYS = ("<svg viewBox='0 0 24 32' width='18' height='24' fill='none' stroke='currentColor' "
              "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
              "<path d='M8 28V5M4 9l4-4 4 4M16 4v23M12 23l4 4 4-4'/></svg>")
_HTTPS = f"<span class='pill good'>{_LOCK} HTTPS</span>"


def security_picture() -> str:
    def hop(label: str) -> str:
        return f"<div class=hop>{_BOTH_WAYS}<span>{label}</span></div>"

    return (
        "<figure class=flow aria-label='How a question about your tank travels, and what is "
        "encrypted where'>"
        "<div class=box><b>You</b><span>ask about your tank in plain words</span></div>"
        + hop("your chat, under your AI assistant's own terms") +
        f"<div class=box><b>Your AI assistant</b><span>{ASSISTANTS}</span></div>"
        + hop(f"{_HTTPS} only after you sign in with Google") +
        "<div class='box us'><b>Hydros MCP</b><span>this server</span><ul>"
        f"<li><span class='pill good'>{_LOCK} Kept, encrypted</span> your email address and your "
        "device key</li>"
        "<li><span class=pill>Not kept</span> your tank's readings</li>"
        "</ul></div>"
        + hop(f"{_HTTPS} your device key goes out, your readings come back") +
        "<div class=box><b>CoralVue's HYDROS API</b><span>CoralVue's own service, which talks "
        "to your controller</span></div>"
        "</figure>"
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
            "<li><b>Changes only when you ask.</b> With a write key, your AI assistant can change "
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
        f"<p>{about(settings)}</p>"
        "<div class=summary><b>TL;DR</b><ul>"
        "<li><b>Kept, encrypted:</b> your email address and your HYDROS device key.</li>"
        "<li><b>Never kept:</b> your tank's readings. The server never sees your Google "
        "password.</li>"
        "<li><b>Only your tank:</b> your AI assistant can reach only your own controller.</li>"
        "<li><b>Yours to delete:</b> delete your key, or leave, any time on the "
        "<a href='/'>app page</a>.</li>"
        "</ul></div>"

        "<h2>The big picture</h2>"
        + security_picture() +

        "<details><summary>Details</summary>"
        "<h3>Who can get in</h3><ul>"
        "<li><b>Google sign-in.</b> You sign in with Google, which shares only your email "
        "address. The server never sees your Google password.</li>"
        "<li><b>Approved accounts only.</b> Only accounts on the operator's list can save a key "
        "or use the connector.</li>"
        "<li><b>Your AI assistant asks first.</b> When you add the connector, you sign in with "
        "Google and approve it on a page that names your AI assistant. The server sends the sign-in "
        "only back to AI assistants on a fixed list, or to a tool on your own computer.</li>"
        "</ul>"

        "<h3>Your device key</h3><ul>"
        "<li><b>Locked away.</b> It's checked with one read, then stored encrypted. It's never "
        "shown back to anyone, the operator included, and the server never writes it to its "
        "logs.</li>"
        "<li><b>Only your tank.</b> Your AI assistant uses only the key you saved, so it can reach "
        "only your own controller.</li>"
        "<li><b>Only to CoralVue.</b> The key is sent only to CoralVue's official HYDROS API, "
        "over HTTPS.</li>"
        f"{changes}{idle}"
        "</ul>"

        "<h3>What's encrypted, and how</h3><ul>"
        "<li><b>On the way.</b> Your AI assistant reaches this server over HTTPS, and this server "
        "reaches CoralVue over HTTPS.</li>"
        "<li><b>In storage.</b> The server encrypts what it keeps (who's allowed in, saved keys, "
        "sign-in records) before storing it, with AES and a signature that shows tampering. "
        "The encryption keys come from one secret that only the server holds, and device keys "
        "get a key of their own.</li>"
        "<li><b>Who could read it.</b> Whoever runs the server holds that secret, so in "
        "principle could decrypt what's stored. A <b>Read only</b> device key limits what "
        "anyone could do with it.</li>"
        "<li><b>Readings aren't saved.</b> They pass through to your AI assistant. A little is held "
        "in memory, never in storage, to save repeat calls; the privacy policy says what.</li>"
        "</ul>"

        "<h3>Logs and tracking</h3><ul>"
        "<li><b>Quiet logs.</b> The server's own log lines leave out email addresses, keys, "
        "readings and sensor names.</li>"
        "<li><b>No tracking.</b> No ads, analytics or tracking cookies. The only script on "
        "these pages is the site's own few lines for the Copy buttons and for showing times "
        "in your own time zone.</li>"
        "</ul>"
        "</details>"

        "<h2>You stay in control</h2><ul>"
        "<li>Delete your saved key, or leave the server, any time on the <a href='/'>app page</a>.</li>"
        "<li>Revoke the key in the HYDROS app to cut it off.</li>"
        "<li>Remove the connector in your AI assistant, and this app's access in your Google "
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
            "<li><b>Your tank, your call.</b> With a write-access key, your AI assistant can change "
            "outputs and the mode when you ask it to. HYDROS applies those changes without the "
            "controller's usual safety checks. Check what your AI assistant is about to do, and "
            "you're responsible for what you ask it to change.</li>"
        )
    else:
        changes = ("<li><b>Your tank, your call.</b> Answers come from an AI assistant and can be "
                   "wrong. Check anything important on the controller itself.</li>")
    return (
        f"<p class=note>Last updated {TERMS_UPDATED}.</p>"
        "<p>By using this server you agree to these few terms.</p><ul>"
        "<li><b>Free, as is.</b> This is a free, open source community project, offered with no "
        "warranty. It may be slow, down, or wrong at times.</li>"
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
    foot = page_footer(settings)
    privacy = privacy_body(settings) + foot
    security = security_body(settings) + foot
    terms = terms_body(settings) + foot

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
