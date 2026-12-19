"""The app page at /: one page that takes a person from asking to using it.

Everything a person does happens here, as a step-by-step wizard:

1. Ask: sign in with Google (request_page.py files a request when the
   address isn't on the list yet).
2. Approval: waiting, or turned down.
3. Device key: pictures of the HYDROS app, then the box to save the key.
4. Connect: the connector address and where each AI assistant keeps it.
5. Done: a first question and things to ask.

The sign-in is remembered for SESSION_COOKIE's 30 days (`SignIn.remember`),
so a person who comes back lands on their own step. The cookie only says who
Google verified; the allow-list, the saved key and admin rights are read
afresh on every request. Admins also see an Admin tab (admin_page.py).

Signed out, the page is the server's public home page (Google's Branding page
needs one): what it is, the sign-in button, and links to the privacy policy
and the source.

/setup, /request and /guide are kept as addresses (old links, emails, the
error message a tool gives) and lead here. Saving, deleting and signing out
post to /setup/key, /setup/key/delete and /setup/logout.

The page never shows a saved key back, never logs one, and only accepts a key
after one read-only call to HYDROS succeeds with it. It never changes anything
on a controller, whatever access the key has. What it says comes from fixed
words and codes, never from text in the address.
"""

from __future__ import annotations

import html
import logging
from typing import Any
from urllib.parse import urlencode

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from .access import MAX_KEYS_PER_PERSON, AccessList, AccessRequests, key_print
from .guide_page import (NO_KEY_YET, READ_ONLY_KEY, THINGS_TO_TRY, TRY_SKETCH, addresses, changes_section,
                         SLUGS, connect_picker, key_screens)
from .hydros import HydrosError
from .mailer import Mailer
from .public_pages import ASSISTANTS, TITLE, _source_links, contact_link, page_footer
from .request_page import (CLOSED, DECLINED, ON_THE_LIST, OUTCOMES, OUTCOMES_WITH_MAIL, REQUEST_PATH,
                           WAITING)
from .setup_page import (_HEADERS, COPY_SCRIPT, COPY_SCRIPT_PATH, GOOGLE_SIGN_IN, OLD_SESSION_COOKIE, SCRIPT_TAG,
                         SignIn, browser_zone, google_button, local_time, read_form, render, small_number, tabs)
from .tenants import Tenants, check_device_key_format, known_access
from .write_guard import WriteLimiter, wait_words

log = logging.getLogger(__name__)

SIGN_IN_BUTTON = GOOGLE_SIGN_IN
ASK_BUTTON = "Ask for access"
SAVE_BUTTON = "Save key"
DELETE_BUTTON = "Delete my key"
DELETE_ASK = ("Delete your device key? Your AI assistant stops reaching your tank until you save "
              "a key again. Revoke it in the HYDROS app too if you no longer need it.")
SAVED_NOTE = "Saved! Your AI assistant can read your controller now."
KEY_REFUSED = "HYDROS didn't accept that key with this server's provider."
SESSION_EXPIRED = "Your session expired."
NOT_ON_LIST = "This Google account isn't on the list yet."
NO_KEY_SAVED = "No device key saved yet."

# The signed-out home page's opening lines.
HEADLINE = "Manage your reef tank with AI"
OFFICIAL_API = "It reaches your tank only through CoralVue's own API."
READY = "Ready to get started?"
# The "you're in" email's page (/welcome): one Google button, then their own step.
WELCOME_PATH = "/welcome"
WELCOME_HEADING = "You're approved"
WELCOME_LINE = "Welcome to Hydros MCP. Sign in to make your device key and connect your AI assistant."
WELCOME_READY = "Let's get started"
# A solid arrow: between the How it works steps and before the sign-in button.
ARROW = (
    "<svg class=arr width=30 height=30 viewBox='0 0 24 24' aria-hidden=true focusable=false>"
    "<path d='M3 9.5h9.5V5l8.5 7-8.5 7v-4.5H3z'/></svg>"
)

# The wizard's steps: (id, label, icon).
STEPS = (
    ("ask", "Ask", "ask"),
    ("approve", "Approval", "wait"),
    ("key", "Device key", "key"),
    ("connect", "Connect", "plug"),
    ("try", "Done", "spark"),
)
_LABEL = {sid: label for sid, label, _ in STEPS}

# Simple line icons drawn in the page itself (24x24, stroke only).
_ICONS = {
    "ask": "<circle cx='9' cy='8' r='4'/><path d='M2 21c0-4 3-6 7-6s7 2 7 6M19 7v6M16 10h6'/>",
    "wait": "<path d='M6 3h12M6 21h12M7 3c0 5 10 6 10 9s-10 4-10 9M17 3c0 5-10 6-10 9s10 4 10 9'/>",
    "key": "<circle cx='7.5' cy='12' r='4.5'/><path d='M12 12h10M18 12v4M21 12v3'/>",
    "plug": "<path d='M9 2v5M15 2v5M5 7h14v4a7 7 0 0 1-14 0zM12 18v4'/>",
    "spark": "<path d='M12 2v5M12 17v5M2 12h5M17 12h5M5 5l3 3M16 16l3 3M5 19l3-3M16 8l3-3'/>",
    "check": "<path d='M5 12.5l4.5 4.5L19 7'/>",
    "x": "<path d='M6 6l12 12M18 6L6 18'/>",
    "chat": "<path d='M4 5h16v11H10l-5 4v-4H4z'/><path d='M8 9h8M8 12h5'/>",
    "eye": "<path d='M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z'/><circle cx='12' cy='12' r='3'/>",
    "shield": "<path d='M12 2l8 3v6c0 5.5-3.5 9-8 11-4.5-2-8-5.5-8-11V5z'/><path d='M8.5 12l2.5 2.5 4.5-5'/>",
    "wave": "<path d='M2 9c3 0 3-2 5-2s2 2 5 2 3-2 5-2 3 2 5 2M2 15c3 0 3-2 5-2s2 2 5 2 3-2 5-2 3 2 5 2'/>",
    "arrow": "<path d='M4 12h16M14 6l6 6-6 6'/>",
    "code": "<path d='M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14'/>",
    "badge": "<circle cx='12' cy='12' r='9'/><path d='M8 12.5l3 3 5-6'/>",
    "lock": "<rect x='4' y='10' width='16' height='11' rx='2'/><path d='M8 10V7a4 4 0 0 1 8 0v3M12 14v3'/>",
}


def icon(name: str, size: int = 24, cls: str = "ic") -> str:
    return (f"<svg class='{cls}' viewBox='0 0 24 24' width={size} height={size} aria-hidden=true fill=none "
            f"stroke=currentColor stroke-width=1.8 stroke-linecap=round stroke-linejoin=round>"
            f"{_ICONS[name]}</svg>")


def stepper(current: str, done: set[str], open_steps: set[str]) -> str:
    """The row of steps at the top: done ones ticked, the current one lit."""
    items = []
    order = [sid for sid, _, _ in STEPS]
    # Every step before the one shown counts as done, whichever step was picked.
    done = done | set(order[:order.index(current)])
    for n, (sid, label, _) in enumerate(STEPS, 1):
        state = "now" if sid == current else "done" if sid in done else ""
        dot = icon("check", 16) if sid in done and sid != current else str(n)
        inner = f"<span class=dot>{dot}</span><span class=lbl>{label}</span>"
        if sid in open_steps and sid != current:
            inner = f"<a href='/?step={sid}'>{inner}</a>"
        aria = " aria-current=step" if sid == current else ""
        items.append(f"<li class='{state}'{aria}>{inner}</li>")
    return f"<ol class=stepper>{''.join(items)}</ol>"


# The Copy buttons: hidden until the pages' one small script (/copy.js, in setup_page.py)
# shows them, so without it the text is still there to select. Only for addresses and
# example questions, never a key or a secret.


def copy_button(escaped: str) -> str:
    """A Copy button for text already escaped for HTML."""
    return f"<button type=button class='copy small plain' data-copy='{escaped}' hidden>Copy</button>"


def panel(name: str, title: str, body: str, tone: str = "") -> str:
    """One step's card: a big icon, a short title, then the step itself."""
    return (f"<section class='card step {tone}'><div class=hero>{icon(name, 40, 'big')}"
            f"<h2>{title}</h2></div>{body}</section>")


# What a saved key was seen to allow (DeviceKeyStore.note_access), as a short badge.
_ACCESS_PILL = {
    "write": "<span class='pill good'>can make changes</span>",
    "read": "<span class=pill>read only</span>",
    None: "<span class=pill>access set by the key</span>",
}

# Messages after a redirect, by code.
_NOTES = {
    "saved": ("ok", SAVED_NOTE),
    "deleted": ("ok", "Your device key is deleted from this server."),
}
LEAVE_BUTTON = "Leave this server"
LEAVE_ASK = ("Leave this server? This deletes your device key and your account here, and signs "
             "you out. To come back you'd ask for access again.")
LEFT_NOTE = "You've left. Your device key and your account on this server are deleted."


def _banner(kind: str, words: str) -> str:
    return f"<p class={kind}>{words}</p>"


def add_app_routes(mcp, tenants: Tenants, access: AccessList, requests: AccessRequests,
                   signin: SignIn, mailer: Mailer | None = None) -> None:
    settings = tenants.settings
    a = addresses(settings)
    source, issues = _source_links(settings)
    mail_on = bool(mailer and mailer.on)
    outcomes = OUTCOMES_WITH_MAIL if mail_on else OUTCOMES

    def footer() -> str:
        return page_footer(settings)

    # ------------------------------------------------------------ signed out

    def security_card() -> str:
        points = [
            ("lock", "Your key stays locked", "Stored encrypted and never shown to anyone."),
            ("eye", "Only your own tank", "Each person's AI can reach only their own controller."),
            ("shield", "Nothing kept", "Readings pass through and aren't saved. No ads, no tracking."),
        ]
        return (
            "<section class=card><h2>Safe and private</h2><ul class=safe>"
            + "".join(f"<li>{icon(i, 22)}<span><b>{t}</b> {d}</span></li>" for i, t, d in points)
            + "</ul><p class=center><a href='/security'>Learn more on the security page</a></p></section>"
        )

    def signed_out(top: str = "") -> str:
        if settings.write_tools:
            safe = ("Optional control",
                    "With a write key, your AI can also turn outputs on or off and switch modes, "
                    "only when you ask.")
        else:
            safe = ("Read only", "It can't change outputs, modes or settings.")
        tiles = (
            ("chat", "Ask about your tank", f"{ASSISTANTS} can read your HYDROS controller."),
            ("wave", "Live and past data", "Readings, history, run times and the event log."),
            ("shield", safe[0], safe[1]),
        )
        about = (
            ("code", "Free and open source", f"MIT licensed, with the <a href='{source}'>code on GitHub</a>."),
            ("badge", "Official HYDROS API", OFFICIAL_API),
        )
        return (
            top +
            "<section class='card welcome'>"
            f"<p class=lead>{HEADLINE}</p>"
            "<ul class=tiles>"
            + "".join(f"<li>{icon(i, 28, 'big')}<b>{t}</b><span>{d}</span></li>" for i, t, d in tiles)
            + "</ul>"
            "<h2 class=lead>How it works</h2><ol class=mini>"
            + "".join(
                f"<li>{ARROW if n else ''}{icon(ic, 22)}<span>{label}</span></li>"
                for n, (_, label, ic) in enumerate(STEPS)
            )
            + "</ol><ul class=tiles>"
            + "".join(f"<li>{icon(i, 28, 'big')}<b>{t}</b><span>{d}</span></li>" for i, t, d in about)
            + "</ul>"
            f"<form method=post action='{REQUEST_PATH}/login' class=start>"
            f"<b>{READY}{ARROW}</b>{google_button()}"
            "</form>"
            "</section>"
            + security_card()
            + footer()
        )

    # ------------------------------------------------------------ the steps

    def ask_step(top: str) -> str:
        return top + panel("ask", "Ask to join", (
            f"<p class=center>{NOT_ON_LIST} The person who runs this server lets people in.</p>"
            f"<form method=post action='{REQUEST_PATH}/login' class=go>"
            f"<button type=submit class=wide>{ASK_BUTTON}</button>"
            "</form>"
            "<p class='note center'>Google will ask which account to use. Pick this one.</p>"
        ))

    def waiting_step(top: str) -> str:
        then = ("You'll get an email when it's looked at." if mail_on else
                "Come back any time. You'll stay signed in on this browser.")
        return top + panel("wait", WAITING, (
            f"<p class=center>{then}</p>"
            "<div class=next>" + icon("key", 22) +
            "<span>Next you'll make a device key in the HYDROS app. Nothing to do yet.</span></div>"
        ))

    def declined_step() -> str:
        contact = contact_link(settings)
        return panel("x", DECLINED, (
            "<p class=center>If that seems wrong, "
            + (f"email {contact}." if contact else "talk to the person who runs this server.")
            + "</p>"
        ), "bad")

    def key_form(csrf: str, saved: bool) -> str:
        return (
            "<form method=post action='/setup/key' class=keybox>"
            f"<input type=hidden name=csrf value='{csrf}'>"
            f"<label for=k>{'Paste a new key' if saved else 'Paste your key'}</label>"
            "<div class=add><input id=k type=password name=device_key autocomplete=off required "
            f"minlength=8 maxlength=512><button type=submit>{SAVE_BUTTON}</button></div>"
            "</form>"
        )

    def access_choice() -> str:
        if not settings.write_tools:
            return ("<p class=tip>" + icon("eye", 20) + "<span>Choose <b>Read only</b>. "
                    "That's all this server uses.</span></p>")
        return (
            "<div class=choice>"
            f"<div>{icon('eye', 28, 'big')}<b>Read only</b><span>Look, never change. "
            "The safe pick.</span></div>"
            f"<div>{icon('spark', 28, 'big')}<b>Read &amp; write</b><span>Also change outputs and "
            "modes, only when you ask.</span></div>"
            "</div>"
            "<details><summary>What can write access do?</summary>"
            + changes_section(settings) + "</details>"
        )

    screens = key_screens(settings)
    last = len(screens) + 1  # the screen with the box for the key

    def key_wizard(csrf: str, saved: bool, at: int) -> str:
        """Making a key in the HYDROS app, one screen at a time with Back and Next."""
        def go(n: int) -> str:
            return f"/?step=key&amp;k={n}#kw"
        if at < last:
            screen = screens[at - 1]
        else:
            screen = "<div class=slide><p>Paste the key you copied</p></div>" \
                + access_choice() + key_form(csrf, saved)
        dots = "".join(f"<span{' class=on' if n == at else ''}></span>" for n in range(1, last + 1))
        back = f"<a class='btn plain' href='{go(at - 1)}'>Back</a>" if at > 1 else "<span></span>"
        forward = (f"<a class=btn href='{go(at + 1)}'>Next</a>" if at < last else "<span></span>")
        skip = (f"<p class='note center'><a href='{go(last)}'>Already have a key? Paste it</a></p>"
                if at == 1 else "")
        return (
            f"<div class=kw id=kw><p class=kw-count>Step {at} of {last}</p>"
            f"<div class=dots aria-hidden=true>{dots}</div>{screen}"
            f"<div class=kw-nav>{back}{forward}</div>{skip}</div>"
        )

    def key_step(csrf: str, saved: dict[str, Any] | None, top: str, idle_note: str = "",
                 lead: str = NO_KEY_SAVED, at: int | None = None, confirm: bool = False) -> str:
        if saved:
            replace = (key_wizard(csrf, True, at) if at else
                       "<p class=center><a href='/?step=key&amp;k=1#kw'>Replace it</a></p>")
            return top + panel("key", "Your device key", saved_key(csrf, saved, confirm) + idle_note + replace + (
                f"<p class=center><a class=btn href='/?step=connect'>Next: connect {icon('plug', 18)}</a></p>"
            ))
        return top + panel("key", "Make a device key", (
            f"<p class=center>{ON_THE_LIST} {lead} Make one in the HYDROS app:</p>"
            + key_wizard(csrf, False, at or 1)
        ))

    def saved_key(csrf: str, saved: dict[str, Any], confirm: bool = False) -> str:
        when = local_time(saved.get("savedAt", 0), settings.display_tz, "dayyear")
        name = html.escape(str(saved.get("deviceName") or "your controller"))
        pill = _ACCESS_PILL[known_access(saved)] if settings.write_tools else ""
        row = (f"<div class=saved>{icon('check', 22)}<span><b>{name}</b> {pill}"
               f"<span class=note>Saved {when}</span></span>")
        if not confirm:
            # Deleting asks once more first, on the same page, with no script.
            return row + (f"<a class='btn danger small' href='/?step=key&amp;del=1#del'>{DELETE_BUTTON}</a>"
                          "</div>")
        return row + "</div>" + (
            f"<div class=confirm id=del><p>{DELETE_ASK}</p>"
            "<form method=post action='/setup/key/delete' class=inline>"
            f"<input type=hidden name=csrf value='{csrf}'>"
            f"<button type=submit class='danger small'>{DELETE_BUTTON}</button></form> "
            "<a class='btn plain small' href='/?step=key'>Keep it</a></div>"
        )

    def keyline(saved: dict[str, Any]) -> str:
        """One line that says which controller is saved, on the steps after the key."""
        name = html.escape(str(saved.get("deviceName") or "your controller"))
        pill = _ACCESS_PILL[known_access(saved)] if settings.write_tools else ""
        return (f"<p class=keyline>{icon('check', 18)}<span><b>{name}</b> saved {pill}</span>"
                "<a href='/?step=key'>Change</a></p>")

    def connect_step(chosen: str, at: int | None) -> str:
        return panel("plug", "Add Hydros to your AI assistant", (
            "<p class=center>Your connector address:</p>"
            f"<p class=address><code>{a['connector']}</code>{copy_button(a['connector'])}</p>"
            "<p class=center>Which AI assistant do you use?</p>"
            + connect_picker(chosen, a["connector"], at, copy_button(a["connector"])) +
            f"<p class=center><a class=btn href='/?step=try'>Done: try it {icon('spark', 18)}</a></p>"
        ))

    def try_step(used: bool) -> str:
        chips = "".join(f"<li><span>&ldquo;{html.escape(q)}&rdquo;</span>{copy_button(html.escape(q))}</li>"
                        for q in THINGS_TO_TRY)
        lead = ("You're all set." if used else
                "In a new chat, ask your AI assistant:")
        return panel("spark", "Done", (
            f"<p class=center>{lead}</p>" + TRY_SKETCH +
            f"<h3>More to try</h3><ul class=chips>{chips}</ul>"
        ), "good" if used else "")

    def help_box() -> str:
        rows = [
            (f"Your AI assistant says &ldquo;{NO_KEY_YET}&rdquo;",
             "You signed in to the connector with another Google account. Use this one."),
            ("Your AI assistant can't connect, or keeps asking you to sign in",
             "Check the address, then remove the connector and add it again."),
            ("Your AI assistant isn't in the list",
             "Pick <b>Other</b>. If it still won't connect, ask the person who runs this server."),
        ]
        if tenants.idle is not None and tenants.idle.on:
            rows.append(("Your key stopped working after a while",
                         f"Keys unused for {tenants.idle.days} days switch off. Save a key again to carry on."))
        if settings.write_tools:
            rows.insert(1, (f"Your AI assistant says &ldquo;{READ_ONLY_KEY}&rdquo;",
                            "Your key is Read only. Save a Read &amp; write key to allow changes."))
        body = "".join(f"<tr><th>{q}</th><td>{fix}</td></tr>" for q, fix in rows)
        return f"<details class=help><summary>Something not working?</summary><table class=where>{body}</table></details>"

    def leave_box(csrf: str, confirm: bool) -> str:
        """Leaving: deletes the person's key and their place on the list. Asks once more first."""
        if not confirm:
            return (f"<p class='note center'><a href='/?leave=1#leave'>{LEAVE_BUTTON}</a></p>")
        return (
            f"<div class=confirm id=leave><p>{LEAVE_ASK}</p>"
            "<form method=post action='/setup/leave' class=inline>"
            f"<input type=hidden name=csrf value='{csrf}'>"
            f"<button type=submit class='danger small'>{LEAVE_BUTTON}</button></form> "
            "<a class='btn plain small' href='/?view=setup'>Stay</a></div>"
        )

    # ------------------------------------------------------------ the page

    async def page_for(request: Request, session: dict[str, Any] | None, top: str = "",
                       status: int = 200, paste: bool = False) -> Response:
        if session is None:
            outcome = request.query_params.get("r", "")
            if outcome in outcomes and not top:
                top = _banner(*outcomes[outcome])
            if request.query_params.get("msg") == "left" and not top:
                top = _banner("ok", LEFT_NOTE)
            return render(signed_out(top), status, TITLE)
        email = str(session["email"])
        csrf = signin.csrf(session)
        is_admin = access.is_admin(email)
        bar = (
            "<div class=me><span>" + html.escape(email) + "</span>"
            "<form method=post action='/setup/logout' class=inline>"
            f"<input type=hidden name=csrf value='{csrf}'>"
            "<button type=submit class='plain small'>Sign out</button></form></div>"
        )
        msg = request.query_params.get("msg", "")
        if not top and msg in _NOTES:
            top = _banner(*_NOTES[msg])
        outcome = request.query_params.get("r", "")
        if not top and outcome in outcomes:
            top = _banner(*outcomes[outcome])

        if not await access.is_allowed(email):
            state = await requests.status(email)
            if state == "waiting":
                body = stepper("approve", {"ask"}, set()) + waiting_step(top)
            elif state == "declined":
                body = stepper("approve", {"ask"}, set()) + top + declined_step()
            else:
                if not top and not await requests.is_open():
                    top = _banner("err", f"<b>{CLOSED}</b>")
                body = stepper("ask", set(), set()) + ask_step(top)
            return render((tabs("setup") if is_admin else "") + bar + body + help_box() + footer() + SCRIPT_TAG, status, TITLE)

        # Their browser's time zone, so a mail to them can give dates in their own time.
        await tenants.usage.note_zone(email, browser_zone(request))
        idle = tenants.idle if tenants.idle is not None and tenants.idle.on else None
        if idle is not None:
            # Coming back here signed in keeps a saved key on for another stretch
            # (idle_keys.py); a key already past its date is switched off now.
            await idle.keep_on(email)
        saved = await tenants.keys.get(email) if tenants.keys else None
        idle_note, lead = "", NO_KEY_SAVED
        if idle is not None and saved:
            found = await idle.status(email, saved)
            if found:
                idle_note = (f"<p class=note>Stays on until {local_time(found['off_at'], settings.display_tz, 'day')}. "
                             f"Keys unused for {idle.days} days switch off; using it or coming back "
                             "here starts the count again.</p>")
        elif idle is not None:
            off = await tenants.usage.switched_off_at(email)
            if off:
                lead = (f"Your key was switched off on {local_time(off, settings.display_tz, 'day')} after "
                        f"{idle.days} days without use. Save one again to carry on.")
        used = bool(saved) and (await tenants.usage.last_used(email)) is not None
        if not saved:
            current, done, open_steps = "key", {"ask", "approve"}, {"key"}
        else:
            current = "try" if used else "connect"
            done = {"ask", "approve", "key"} | ({"connect", "try"} if used else set())
            open_steps = {"key", "connect", "try"}
        wanted = request.query_params.get("step", "")
        if wanted in open_steps:
            current = wanted
        if current == "key":
            k = request.query_params.get("k", "")
            at = last if paste else (min(small_number(k) or last, last) if small_number(k) else None)
            step = key_step(csrf, saved, top, idle_note, lead, at,
                            confirm=request.query_params.get("del") == "1")
        elif current == "connect":
            chosen = request.query_params.get("app", "")
            s = request.query_params.get("s", "")
            at = small_number(s)
            step = top + keyline(saved or {}) + idle_note + connect_step(chosen if chosen in SLUGS else "", at)
        else:
            step = top + try_step(used) + panel("key", "Your device key", saved_key(csrf, saved or {}) + idle_note + (
                "<p class=center><a href='/?step=key'>Replace it</a> &middot; "
                "<a href='/?step=connect'>Add to another AI assistant</a></p>"))
        body = stepper(current, done, open_steps) + step
        leave = "" if is_admin else leave_box(csrf, request.query_params.get("leave") == "1")
        return render((tabs("setup") if is_admin else "") + bar + body + help_box() + leave + footer() + SCRIPT_TAG,
                      status, TITLE)

    async def current_user(request: Request) -> dict[str, Any] | None:
        session = signin.session(request)
        if not session or not await access.is_allowed(str(session["email"])):
            return None
        return session

    def home(**query: str) -> RedirectResponse:
        target = "/" + (f"?{urlencode(query)}" if query else "")
        return RedirectResponse(target, status_code=303, headers=_HEADERS)

    def expired() -> Response:
        return render(f"<p class=err>{SESSION_EXPIRED} <a href='/'>Start again</a>.</p>", 403, TITLE)

    @mcp.custom_route("/", methods=["GET"])
    async def app_home(request: Request) -> Response:
        session = signin.session(request)
        if session and not request.query_params and access.is_admin(str(session["email"])):
            # Admins open on the Admin tab; the My setup tab links to /?view=setup.
            resp: Response = RedirectResponse("/admin", status_code=303, headers=_HEADERS)
        else:
            resp = await page_for(request, session)
        if request.cookies.get(OLD_SESSION_COOKIE):
            resp.delete_cookie(OLD_SESSION_COOKIE, path="/setup")
        return resp

    @mcp.custom_route(WELCOME_PATH, methods=["GET"])
    async def welcome(request: Request) -> Response:
        # The "you're in" email's button. Someone already signed in goes on to
        # their own step; anyone else gets one Google button (the app page's
        # own sign-in, so the list is checked as always).
        if signin.session(request):
            return RedirectResponse("/?view=setup", status_code=303, headers=_HEADERS)
        body = (
            "<section class='card welcome'>"
            f"<p class=lead>{WELCOME_HEADING}</p>"
            f"<p class=center>{WELCOME_LINE}</p>"
            f"<form method=post action='{REQUEST_PATH}/login' class=start>"
            f"<b>{WELCOME_READY}{ARROW}</b>{google_button()}"
            "</form>"
            "<p class='note center'>Google will ask which account to use. Pick the one you asked with.</p>"
            "</section>"
        )
        return render(body + footer(), 200, TITLE)

    @mcp.custom_route(COPY_SCRIPT_PATH, methods=["GET"])
    async def copy_script(_: Request) -> Response:
        return Response(COPY_SCRIPT, media_type="text/javascript",
                        headers={"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"})

    @mcp.custom_route("/setup", methods=["GET"])
    async def setup_home(request: Request) -> Response:
        # Old links and the tools' "save a key at /setup" message: it all happens on / now.
        # /setup means "my setup", so an admin sees it too rather than the Admin tab.
        msg = request.query_params.get("msg", "")
        return home(view="setup", msg=msg) if msg in _NOTES else home(view="setup")

    full = (f"This server has reached its limit of {settings.max_device_keys} saved device keys, "
            "so it can't take a new one. Ask the server's owner.")
    # How often one person may have a key checked with HYDROS: plenty for
    # someone fixing a typo, far too few to guess a key or run up requests.
    key_checks = WriteLimiter(per_minute=5, per_hour=15)

    @mcp.custom_route("/setup/key", methods=["POST"])
    async def setup_save_key(request: Request) -> Response:
        user = await current_user(request)
        form = await read_form(request)
        if user is None or form is None or not signin.csrf_ok(request, user, form):
            return expired()
        email = str(user["email"])
        device_key = form.get("device_key", "").strip()
        problem = check_device_key_format(device_key)
        # Three things are settled before HYDROS is asked about the key, because
        # each key HYDROS answers for counts toward what CoralVue bills: is there
        # room for one more, has this person put too many different keys to
        # HYDROS this quarter, and are they trying keys faster than a person would.
        if problem is None and not await tenants.room_for_new_key(email, access):
            problem = full
        if problem is None and not access.is_admin(email):
            tried = await tenants.usage.keys_this_quarter(email, await tenants.keys.get(email))
            if key_print(device_key) not in tried and len(tried) >= MAX_KEYS_PER_PERSON:
                problem = (f"You've already saved {len(tried)} different device keys this quarter, the most "
                           "one person can here. Keep the key you have, or ask the server's owner.")
        if problem is None:
            wait = key_checks.take(email)
            if wait is not None:
                problem = f"That's a lot of keys in a short time. Try again in {wait_words(wait)}."
        if problem is None:
            try:
                name = await tenants.check_key(device_key)
                # HYDROS answered for this key, so CoralVue counts it this quarter.
                await tenants.usage.checked(email, device_key)
            except HydrosError as exc:
                problem = (
                    f"{KEY_REFUSED} Check that you picked this server's provider when you made "
                    "the key, and that it wasn't revoked."
                    if exc.status in (401, 403) else
                    "Couldn't check the key with HYDROS just now. Try again in a minute."
                )
        if problem is None and not await tenants.room_for_new_key(email, access):
            problem = full  # someone else took the last place while HYDROS was answering
        if problem:
            return await page_for(request, user, _banner("err", html.escape(problem)), 400, paste=True)
        await tenants.usage.keep(email, await tenants.keys.get(email))
        await tenants.keys.put(email, device_key, name)
        log.info("A user saved a device key")
        return home(msg="saved", step="connect")

    @mcp.custom_route("/setup/key/delete", methods=["POST"])
    async def setup_delete_key(request: Request) -> Response:
        user = await current_user(request)
        form = await read_form(request)
        if user is None or form is None or not signin.csrf_ok(request, user, form):
            return expired()
        email = str(user["email"])
        await tenants.usage.keep(email, await tenants.keys.get(email))
        await tenants.keys.delete(email)
        log.info("A user deleted their device key")
        return home(msg="deleted")

    @mcp.custom_route("/setup/leave", methods=["POST"])
    async def setup_leave(request: Request) -> Response:
        user = await current_user(request)
        form = await read_form(request)
        if user is None or form is None or not signin.csrf_ok(request, user, form):
            return expired()
        email = str(user["email"])
        if access.is_admin(email):
            # Admins come from ADMIN_EMAILS and can't take themselves off.
            return home(view="setup")
        saved = await tenants.keys.get(email) if tenants.keys is not None else None
        await access.remove(email)
        if tenants.keys is not None:
            await tenants.keys.delete(email)
        # Keeps the fingerprints of keys used this quarter and the last, unnamed.
        await tenants.usage.forget(email, saved)
        log.info("A user left the server")
        return signin.forget(home(msg="left"))

    @mcp.custom_route("/setup/logout", methods=["POST"])
    async def setup_logout(request: Request) -> Response:
        session = signin.session(request)
        form = await read_form(request)
        if session is None or form is None or not signin.csrf_ok(request, session, form):
            return home()
        return signin.forget(home())

