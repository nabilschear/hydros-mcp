"""Asking for access: the sign-in behind the app page's button.

The app page (app_page.py, at /) has one button for everyone who isn't signed
in, with an optional short note. Pressing it posts here (/request/login),
which signs the person in with Google (the shared sign-in, through
/setup/callback, so no extra redirect URI). When Google has verified the
address:

- it is remembered (`SignIn.remember`), so the app page knows them next time;
- if it is on the list, that's all;
- if it is at a domain the owner named in AUTO_APPROVE_DOMAINS (whole and
  exact, `auto_domain`), it goes on the list at once (`let_in`): the person
  gets the "you're in" email and each admin one saying who was let in;
- if not, a request is filed for that address with `AccessRequests`, and an
  admin approves or turns it down on the admin page. Nothing else here lets
  anyone in.

What keeps it safe to leave open:

- A request is only ever filed from the sign-in callback, for an address Google
  has just verified, so nobody can ask in another person's name.
- The only thing a requester types is an optional short note. It is cleaned
  to one line of plain characters, stored encrypted with the request, shown
  only on the admin page (escaped), and never logged.
- The limits in `AccessRequests`: one waiting request per address, a cap on
  how many wait at once and on how many new ones arrive in an hour, and no
  asking again after being turned down.
- What the app page says about an outcome comes from a fixed code in the
  address (`OUTCOMES`), never from text in the request, so a crafted link
  can't put words on it.

A new request writes one log line, `access_request`, with how many are
waiting and nothing about who asked; an alert on that line (docs/sharing.md)
can tell the owner. When mail is set up (mailer.py), each admin gets an email
naming the verified address (never the note), the person who asked gets a
short "we got your request" email at the address Google verified, and the
app page's words say an email will come; otherwise they say to check back.

/request itself is kept as an address (old links, emails): it leads to the
app page.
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
from .access import AccessList, AccessRequests, auto_domain, clean_note
from .config import Settings
from .mailer import Mailer
from .setup_page import _HEADERS, SignIn, origin_ok, read_form, render
from .tenants import Tenants

log = logging.getLogger(__name__)

REQUEST_PATH = "/request"
NOTE_LABEL = "Note for the owner (optional)"

# What the app page says after a sign-in, by the code in its address: (class, words).
SENT = "Request sent!"
WAITING = "Waiting for approval"
ON_THE_LIST = "You're in!"
DECLINED = "This request was turned down."
CLOSED = "Requests are closed right now."
OUTCOMES: dict[str, tuple[str, str]] = {
    "sent": ("ok", f"<b>{SENT}</b> You'll stay signed in here, so just come back to check."),
    "closed": ("err", f"<b>{CLOSED}</b> Nothing was sent."),
    "full": ("err", "<b>Too many requests are waiting</b>, so yours wasn't taken. Try again in "
                    "a few days."),
    "busy": ("err", "<b>A lot of requests just came in</b>, so yours wasn't taken. Try again in "
                    "an hour."),
    "failed": ("err", "<b>Google sign-in didn't finish.</b> Nothing was sent. You can try again."),
}

# The same, for a server that sends email (MAIL_FROM set): only "sent" differs.
OUTCOMES_WITH_MAIL: dict[str, tuple[str, str]] = {
    **OUTCOMES,
    "sent": ("ok", f"<b>{SENT}</b> You'll get an email when it's been looked at."),
}

# The most room the note may take in the sign-in cookie that carries it to Google and back.
_NOTE_COOKIE_ROOM = 1200


def _fits(note: str) -> str:
    """The note, shortened if its escaped form would crowd the sign-in cookie."""
    while note and len(json.dumps(note)) > _NOTE_COOKIE_ROOM:
        note = note[:-10]
    return note


def add_request_routes(mcp, settings: Settings, access: AccessList, requests: AccessRequests,
                       signin: SignIn, mailer: Mailer | None = None,
                       tenants: Tenants | None = None) -> None:
    origin = "{0.scheme}://{0.netloc}".format(urlparse(settings.site))

    async def let_in(email: str) -> bool:
        """Approve a Google-verified address automatically, if the owner's
        AUTO_APPROVE_DOMAINS names its domain. True when it is now on the list.

        It holds to what an admin's Approve holds to, and to what the admin has
        said: nobody new while requests are off, nobody an admin turned down or
        removed, and nobody while every device key is in use. Then the person
        asks like anyone else."""
        domain = auto_domain(email, settings.auto_approve_domains)
        if domain is None:
            return False
        if await requests.status(email) == "declined" or not await requests.is_open():
            return False
        limit = settings.max_device_keys
        if limit and tenants is not None and await tenants.saved_key_count(access) >= limit:
            return False
        added, problem = await access.add(email, automatic=True)
        if problem or added is None:
            return False
        # If they were already waiting, that request is answered now.
        await requests.resolve(email)
        # Only that it happened: no address, no domain.
        logs.event(log, logging.INFO, "access_auto_approved")
        if mailer:
            await asyncio.gather(mailer.approved(email), mailer.admin_auto_notice(email, domain))
        return True

    def home(outcome: str = "") -> RedirectResponse:
        return RedirectResponse(f"/?r={outcome}" if outcome else "/", status_code=303, headers=_HEADERS)

    @mcp.custom_route(REQUEST_PATH, methods=["GET"])
    async def request_home(request: Request) -> Response:
        # Old links: everything happens on the app page now.
        outcome = request.query_params.get("r", "")
        return home(outcome if outcome in OUTCOMES else "")

    @mcp.custom_route(f"{REQUEST_PATH}/login", methods=["POST"])
    async def request_login(request: Request) -> Response:
        form = await read_form(request)
        if form is None or not origin_ok(request, origin):
            return render("<p class=err>Something went wrong with that sign-in. "
                          "<a href='/'>Try again</a>.</p>", 400)
        return signin.start("request", {"m": _fits(clean_note(form.get("note")))}, 303)

    async def after_sign_in(verified: bool, email: str, state: dict[str, Any]) -> Response:
        if not verified or not email:
            return home("failed")
        if access.is_admin(email):
            # Admins open on the Admin tab.
            return signin.remember(RedirectResponse("/admin", status_code=303, headers=_HEADERS), email)
        if await access.is_allowed(email) or await let_in(email):
            return signin.remember(home(), email)
        outcome = await requests.ask(email, str(state.get("m") or ""))
        if outcome == "invalid":
            return home("failed")
        if outcome == "sent":
            # No address and no note: only that one came in, and how many wait now.
            waiting = len(await requests.pending())
            logs.event(log, logging.INFO, "access_request", waiting=waiting)
            if mailer:
                # Only to the address Google just verified, and only for a new request;
                # the admins hear of it at the same time (the note stays on /admin).
                await asyncio.gather(mailer.request_received(email),
                                     mailer.admin_notice(email, waiting))
        # Waiting and turned down show from the request itself on the app page.
        return signin.remember(home(outcome if outcome in OUTCOMES else ""), email)

    signin.after["request"] = after_sign_in
