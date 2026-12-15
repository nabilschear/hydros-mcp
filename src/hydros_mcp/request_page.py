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

The page sends no mail. A new request writes one log line, `access_request`,
with how many are waiting and nothing about who asked; an alert on that line
(docs/sharing.md) is how the owner hears of it.

The setup guide quotes this page's button and messages (`ASK_BUTTON`,
`OUTCOMES`), so they are constants here.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import urlparse

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from . import logs
from .access import MAX_NOTE, AccessList, AccessRequests, clean_note
from .config import Settings
from .setup_page import _HEADERS, SignIn, origin_ok, read_form, render

log = logging.getLogger(__name__)

REQUEST_PATH = "/request"
REQUEST_TITLE = "Hydros MCP access request"
ASK_BUTTON = "Sign in with Google to ask"
NOTE_LABEL = "A note for the person who runs this server (optional)"

# What the page says after sign-in, by the code in its address: (class, words).
SENT = "Your request is in."
WAITING = "Your request is still waiting for an answer."
ON_THE_LIST = "This Google account is on the list."
DECLINED = "A request from this Google account was turned down."
CLOSED = "This server isn't taking requests right now."
OUTCOMES: dict[str, tuple[str, str]] = {
    "sent": ("ok", f"<b>{SENT}</b> The person who runs this server sees it and decides. This page "
                   "sends no email, so come back and press the same button, with the same Google "
                   "account, to see where it stands."),
    "waiting": ("ok", f"<b>{WAITING}</b> You asked earlier with this Google account, and nothing "
                      "more is needed from you. Come back and press the same button to check again."),
    "in": ("ok", f"<b>{ON_THE_LIST}</b> You can set up now: the <a href='/guide'>setup guide</a> "
                 "takes you from making a device key to asking Claude about your tank."),
    "declined": ("err", f"<b>{DECLINED}</b> This page can't take another one from it. If you think "
                        "that was a mistake, ask the person who runs this server."),
    "closed": ("err", f"<b>{CLOSED}</b> Nothing was sent. If someone invited you, ask them to add "
                      "your Google address themselves."),
    "full": ("err", "<b>Too many requests are waiting for an answer</b>, so this one wasn't taken. "
                    "Try again in a few days."),
    "busy": ("err", "<b>Several requests came in just now</b>, so this one wasn't taken. Try again "
                    "in an hour."),
    "failed": ("err", "<b>Google sign-in didn't complete</b>, or Google hasn't verified that "
                      "address. Nothing was sent. You can try again below."),
}

# The most room the note may take in the sign-in cookie that carries it to Google and back.
_NOTE_COOKIE_ROOM = 1200


def _fits(note: str) -> str:
    """The note, shortened if its escaped form would crowd the sign-in cookie."""
    while note and len(json.dumps(note)) > _NOTE_COOKIE_ROOM:
        note = note[:-10]
    return note


def request_body(outcome: str = "") -> str:
    kind, words = OUTCOMES.get(outcome, ("", ""))
    top = f"<p class={kind}>{words}</p>" if words else ""
    return (
        top +
        "<p>This server is run by an individual reef keeper for their own tank and a few other "
        "people. Only Google accounts on its list can use it. If you have a CoralVue HYDROS "
        "controller and would like to use it with Claude, you can ask to be added here.</p>"
        f"<form method=post action='{REQUEST_PATH}/login'>"
        f"<label for=n>{NOTE_LABEL}</label><br>"
        f"<input id=n type=text name=note autocomplete=off maxlength={MAX_NOTE} "
        "placeholder='Who you are, or how you heard about this'>"
        f"<button type=submit>{ASK_BUTTON}</button></form>"
        "<p class=note>Pressing the button signs you in with Google, which tells this server "
        "your email address and nothing else, and sends that address and your note to the person "
        "who runs the server as a request. Use the Google account you will later use with "
        "Claude. Until the request is approved, nothing else here lets you in.</p>"
        "<p class=note>Already asked? Press the same button with the same Google account to see "
        "where your request stands. It never sends a second one.</p>"
        "<p class=note>A request that isn't answered is deleted after 30 days. The "
        "<a href='/privacy'>privacy policy</a> says what is kept. The "
        "<a href='/guide'>setup guide</a> shows what comes next.</p>"
    )


def add_request_routes(mcp, settings: Settings, access: AccessList, requests: AccessRequests,
                       signin: SignIn) -> None:
    origin = "{0.scheme}://{0.netloc}".format(urlparse(settings.site))

    def show(outcome: str) -> RedirectResponse:
        return RedirectResponse(f"{REQUEST_PATH}?r={outcome}", status_code=303, headers=_HEADERS)

    @mcp.custom_route(REQUEST_PATH, methods=["GET"])
    async def request_home(request: Request) -> Response:
        return render(request_body(request.query_params.get("r", "")), title=REQUEST_TITLE)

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
            logs.event(log, logging.INFO, "access_request", waiting=len(await requests.pending()))
        return show(outcome)

    signin.after["request"] = after_sign_in
