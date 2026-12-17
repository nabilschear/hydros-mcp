"""The request page at /request: ask to be let in, and see where a request stands.

Anyone can open it. Pressing its one button signs the person in with Google
(the setup page's sign-in, through /setup/callback, so no extra redirect URI)
and files a request for that address with `AccessRequests`. An admin then
approves or turns it down on the admin page; nothing on this page lets anyone
in.

What keeps it safe to leave open:

- A request is only ever filed for an address Google has just verified, so
  nobody can ask in another person's name or for an address that isn't theirs.
- The only thing a requester types is an optional short note. It is cleaned
  to one line of plain characters, stored encrypted with the request, shown
  only on the admin page (escaped), and never logged.
- The limits in `AccessRequests`: one waiting request per address, a cap on
  how many wait at once and on how many new ones arrive in an hour, and no
  asking again after being turned down.
- The page sets no session. What it shows after sign-in comes from a fixed
  code in the address (`OUTCOMES`), never from text in the request, so a
  crafted link can't put words on it. For the same reason it never shows the
  address that signed in.

A new request writes one log line, `access_request`, with how many are
waiting and nothing about who asked; an alert on that line (docs/sharing.md)
can tell the owner. When mail is set up (mailer.py), each admin gets an email
naming the verified address (never the note), the person who asked gets a
short "we got your request" email at the address Google verified, and the
page's words say an email will come; otherwise they say to check back here.

The setup guide quotes this page's button and messages (`ASK_BUTTON`,
`OUTCOMES`), so they are constants here.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from urllib.parse import urlparse

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from . import logs
from .access import MAX_NOTE, AccessList, AccessRequests, clean_note
from .config import Settings
from .mailer import Mailer
from .public_pages import contact_link
from .setup_page import _HEADERS, SignIn, origin_ok, read_form, render

log = logging.getLogger(__name__)

REQUEST_PATH = "/request"
REQUEST_TITLE = "Hydros MCP access request"
ASK_BUTTON = "Sign in with Google to ask"
NOTE_LABEL = "Add a note (optional)"

# What the page says after sign-in, by the code in its address: (class, words).
SENT = "Your request is in."
WAITING = "Your request is still waiting."
ON_THE_LIST = "You're in."
DECLINED = "This request was turned down."
CLOSED = "Requests are closed right now."
OUTCOMES: dict[str, tuple[str, str]] = {
    "sent": ("ok", f"<b>{SENT}</b> No email will come, so check back here: press the button "
                   "again to see if you're in."),
    "waiting": ("ok", f"<b>{WAITING}</b> There's nothing more to do. Check back later."),
    "in": ("ok", f"<b>{ON_THE_LIST}</b> The <a href='/guide'>setup guide</a> shows what to do next."),
    "declined": ("err", f"<b>{DECLINED}</b> If that seems wrong, talk to the person who runs "
                        "this server."),
    "closed": ("err", f"<b>{CLOSED}</b> Nothing was sent."),
    "full": ("err", "<b>Too many requests are waiting</b>, so yours wasn't taken. Try again in "
                    "a few days."),
    "busy": ("err", "<b>A lot of requests just came in</b>, so yours wasn't taken. Try again in "
                    "an hour."),
    "failed": ("err", "<b>Google sign-in didn't finish.</b> Nothing was sent. You can try again."),
}

# The same, for a server that sends email (MAIL_FROM set): only these two differ.
OUTCOMES_WITH_MAIL: dict[str, tuple[str, str]] = {
    **OUTCOMES,
    "sent": ("ok", f"<b>{SENT}</b> You'll get an email when it's been looked at. You can also "
                   "check back here: press the button again."),
    "waiting": ("ok", f"<b>{WAITING}</b> There's nothing more to do. You'll get an email when "
                      "it's been looked at."),
}

# The most room the note may take in the sign-in cookie that carries it to Google and back.
_NOTE_COOKIE_ROOM = 1200


def _fits(note: str) -> str:
    """The note, shortened if its escaped form would crowd the sign-in cookie."""
    while note and len(json.dumps(note)) > _NOTE_COOKIE_ROOM:
        note = note[:-10]
    return note


def request_body(outcome: str = "", contact: str = "", mail_on: bool = False) -> str:
    kind, words = (OUTCOMES_WITH_MAIL if mail_on else OUTCOMES).get(outcome, ("", ""))
    top = f"<p class={kind}>{words}</p>" if words else ""
    return (
        top +
        "<p>Want to use your HYDROS controller with an AI assistant? This is a small private server, "
        "so ask here to be added.</p>"
        f"<form method=post action='{REQUEST_PATH}/login'>"
        f"<label for=n>{NOTE_LABEL}</label><br>"
        f"<input id=n type=text name=note autocomplete=off maxlength={MAX_NOTE} "
        "placeholder='Who you are, or how you heard about this'>"
        f"<button type=submit>{ASK_BUTTON}</button></form>"
        "<p class=note>Google shares only your email address with this server. Use the Google "
        "account you'll sign in with when you connect your assistant. Already asked? Press the button again to check.</p>"
        "<p class=note><a href='/privacy'>Privacy policy</a> &middot; "
        "<a href='/guide'>Setup guide</a>"
        + (f" &middot; Contact: {contact}" if contact else "") + "</p>"
    )


def add_request_routes(mcp, settings: Settings, access: AccessList, requests: AccessRequests,
                       signin: SignIn, mailer: Mailer | None = None) -> None:
    origin = "{0.scheme}://{0.netloc}".format(urlparse(settings.site))
    contact = contact_link(settings)

    def show(outcome: str) -> RedirectResponse:
        return RedirectResponse(f"{REQUEST_PATH}?r={outcome}", status_code=303, headers=_HEADERS)

    @mcp.custom_route(REQUEST_PATH, methods=["GET"])
    async def request_home(request: Request) -> Response:
        mail_on = bool(mailer and mailer.on)
        return render(request_body(request.query_params.get("r", ""), contact, mail_on), title=REQUEST_TITLE)

    @mcp.custom_route(f"{REQUEST_PATH}/login", methods=["POST"])
    async def request_login(request: Request) -> Response:
        form = await read_form(request)
        if form is None or not origin_ok(request, origin):
            return render(f"<p class=err>That didn't come from this page. "
                          f"<a href='{REQUEST_PATH}'>Start again</a>.</p>", 400, REQUEST_TITLE)
        return signin.start("request", {"m": _fits(clean_note(form.get("note")))}, 303)

    async def after_sign_in(verified: bool, email: str, state: dict[str, Any]) -> Response:
        if not verified or not email:
            return show("failed")
        if await access.is_allowed(email):
            return show("in")
        outcome = await requests.ask(email, str(state.get("m") or ""))
        if outcome == "invalid":
            return show("failed")
        if outcome == "sent":
            # No address and no note: only that one came in, and how many wait now.
            waiting = len(await requests.pending())
            logs.event(log, logging.INFO, "access_request", waiting=waiting)
            if mailer:
                # Only to the address Google just verified, and only for a new request;
                # the admins hear of it at the same time (the note stays on /admin).
                await asyncio.gather(mailer.request_received(email),
                                     mailer.admin_notice(email, waiting))
        return show(outcome)

    signin.after["request"] = after_sign_in
