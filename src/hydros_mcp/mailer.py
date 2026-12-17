"""Emails about requests for access: to the person who asked (request received,
approved, declined) and to each admin (a new request is waiting). Also two to
a person whose saved device key goes unused: a warning before it is switched
off, and a note when it is (idle_keys.py).

Off unless the owner sets both MAIL_FROM (the sending Gmail address) and
MAIL_APP_PASSWORD (a Google app password for that account, kept in Secret
Manager). With either missing, nothing is sent and every page works as before.

How a mail goes out: one connection to Gmail's own mail server
(smtp.gmail.com, port 587), upgraded to TLS with the certificate checked
before the password is sent, then one message. The host is fixed, so the
password can only ever go to Google.

What keeps it safe and quiet:

- Mail only ever goes to an address Google has verified for that person
  (the one that signed in on the request page, or, for the key mails, the one
  that signed in to save the key) or to the admins in ADMIN_EMAILS, one mail
  each. Nothing a visitor types is used as an address, a subject or a header,
  and the note is never echoed. An admin's mail names the verified address
  and how many others wait, nothing more.
- Each mail is sent once, when something happens (a new request, the owner's
  Approve or Decline, a key nearing its unused date, a key switched off). A
  repeat visit to the request page sends nothing.
- A failed send never stops the request or the approval; it is logged and the
  page carries on.
- The log line names the kind of mail and whether it went, never the address,
  the password or the mail server's own words (only the kind of failure).
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from . import logs
from .config import Settings

log = logging.getLogger(__name__)

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
# Seconds for the connection and each step of the conversation with Gmail, and
# for the whole send. A page waits at most this long before carrying on.
TIMEOUT = 10

_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")

# The kinds of mail, as the log line names them.
RECEIVED = "request_received"
APPROVED = "request_approved"
DECLINED = "request_declined"
ADMIN_NOTICE = "admin_new_request"
ADMIN_SUBJECT = "Someone asked for access to Hydros MCP"
KEY_WARNING = "key_warning"
KEY_OFF = "key_off"


def plain_address(value: str | None) -> str:
    """The address if it is one plain address, else "" (so it can't carry a second header)."""
    address = (value or "").strip()
    return address if len(address) <= 254 and _ADDRESS.fullmatch(address) else ""


def _footer(site: str) -> str:
    return f"\n\nHydros MCP\n{site}\nYou're getting this because you asked for access at {site}/request.\n"


def received_text(site: str) -> tuple[str, str]:
    return (
        "We got your Hydros MCP request",
        "Hi,\n\n"
        "Thanks for asking to use Hydros MCP. Your request is in, and you'll get another "
        "email when it's been looked at.\n\n"
        f"To check on it before then, open {site}/request and press the button again."
        + _footer(site),
    )


APPROVED_SUBJECT = "You're in: Hydros MCP"


def approved_mail(settings: Settings, email: str) -> tuple[str, str, str]:
    """The "you're in" mail with the setup steps: (subject, plain text, HTML).

    Pictures first, few words, one column that fits a phone. The words on
    buttons and the HYDROS app pictures come from the guide (the quoted
    constants and `SHOTS`), so `QUOTED` in the guide keeps the mail right too.
    Only the server's own addresses and the address Google verified go in;
    nothing a visitor typed.
    """
    from . import guide_page as g  # the guide imports the pages; keep this module light

    site = settings.site
    name = " ".join((settings.provider_name or "").split())[:60]
    ours = name == g.DEFAULT_PROVIDER_NAME
    path = ("Menu", "Device Properties", "Manage Device Keys", "+")
    pick = f"Pick {name}" if name else "Pick this server's provider"
    if settings.write_tools:
        access = ("Read only to just ask questions, or Read & write to let your assistant act "
                  "when you ask. You can't change this later.")
    else:
        access = "Read only. It's all this server uses."
    shots = ["menu", "manage", "add"] + (["form"] if ours else [])
    connector = f"{site}{g.MCP_PATH}"

    text = "\n".join([
        "Hi,",
        "",
        "You're in. Four steps and your assistant can read your tank.",
        f"Use the Google account you asked with ({email}) each time.",
        "",
        "1. Make a key in the HYDROS app",
        "   " + " > ".join(path),
        f"   {pick}, any name. Permissions: {access}",
        "   Press Issue Key and copy the key.",
        "",
        f"2. Save it at {site}/setup",
        f"   {g.SIGN_IN_BUTTON} as {email}, paste the key, press {g.SAVE_BUTTON}.",
        f"   You'll see: {g.SAVED_NOTE}",
        "",
        "3. Add the connector in your assistant",
        f"   Name: Hydros   Address: {connector}",
        "   Sign in with the same Google account and allow it.",
        f"   Where each assistant keeps this: {site}{g.GUIDE_PATH}#connect",
        "",
        "4. Ask it something",
        "   \"What is my tank's temperature right now, in Fahrenheit?\"",
        "",
        f"The full guide: {site}{g.GUIDE_PATH}",
    ]) + _footer(site)

    return APPROVED_SUBJECT, text, _approved_html(
        site, email, path, pick, access, [g.SHOTS[k] for k in shots], connector, g)


# Colours from the pages' light theme; mail clients ignore style sheets, so
# every style is inline. One column, fluid to the screen, 560 wide at most.
_ACCENT = "#0a6c88"
_TEXT = "#1c2733"
_MUTED = "#5d6b78"
_LINE = "#dfe5ea"
_SOFT = "#e4f2f6"
_OK = "#1d7a46"
_OK_SOFT = "#e3f4ea"
_FONT = "-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif"


def _approved_html(site, email, path, pick, access, shots, connector, g) -> str:
    esc = html.escape
    s = esc(site, quote=True)

    def chip(words: str, bg: str = _SOFT, fg: str = _ACCENT) -> str:
        return (f"<span style='display:inline-block;background:{bg};color:{fg};font-weight:600;"
                f"font-size:14px;padding:5px 10px;border-radius:14px;margin:3px 2px'>{esc(words)}</span>")

    arrow = f"<span style='color:{_MUTED};font-size:14px'>&rarr;</span>"

    def picture(shot) -> str:
        height = round(shot.height * 496 / shot.width)
        return (f"<img src='{s}{esc(shot.path, quote=True)}' "
                f"width=496 height={height} alt='{esc(shot.alt, quote=True)}' "
                f"style='display:block;width:100%;max-width:496px;height:auto;border:1px solid {_LINE};"
                f"border-radius:10px;margin:10px 0 0'>")

    def step(n: int, title: str, body: str) -> str:
        return (
            f"<tr><td style='padding:22px 20px 4px'>"
            f"<table role=presentation cellpadding=0 cellspacing=0><tr>"
            f"<td valign=middle style='width:40px'><div style='width:34px;height:34px;"
            f"border-radius:17px;background:{_ACCENT};color:#fff;font-weight:700;font-size:17px;"
            f"line-height:34px;text-align:center'>{n}</div></td>"
            f"<td valign=middle style='font-size:19px;font-weight:700;padding-left:8px'>{esc(title)}</td>"
            f"</tr></table>{body}</td></tr>")

    def line(words: str, muted: bool = False) -> str:
        colour = _MUTED if muted else _TEXT
        return f"<p style='margin:10px 0 0;color:{colour}'>{words}</p>"

    # A strip of the four steps under the heading: what's ahead at a glance.
    strip = "".join(
        f"<td align=center width='25%' style='padding:0 2px'>"
        f"<div style='width:30px;height:30px;border-radius:15px;background:{_ACCENT};color:#fff;"
        f"font-weight:700;line-height:30px;text-align:center;margin:0 auto'>{n}</div>"
        f"<div style='font-size:13px;color:{_MUTED};margin-top:4px'>{word}</div></td>"
        for n, word in enumerate(("Key", "Save", "Connect", "Ask"), 1))

    key = (line(arrow.join(chip(p) for p in path))
           + line(f"{esc(pick)}, any name, then <b>Permissions</b>: {esc(access)}")
           + line(f"Press {chip('Issue Key')} and copy the key.")
           + "".join(picture(shot) for shot in shots))

    button = (f"<a href='{s}/setup' style='display:block;background:{_ACCENT};color:#fff;"
              f"text-decoration:none;font-weight:700;font-size:17px;text-align:center;"
              f"padding:14px 18px;border-radius:10px;margin:14px 0 0'>Open the setup page</a>")
    save = (button
            + line(chip(g.SIGN_IN_BUTTON) + arrow + chip("paste key") + arrow + chip(g.SAVE_BUTTON))
            + line(f"Sign in as <b>{esc(email)}</b>.", muted=True)
            + f"<div style='background:{_OK_SOFT};color:{_OK};border-radius:10px;padding:10px 14px;"
              f"margin:12px 0 0;font-size:15px'>&#10003; {esc(g.SAVED_NOTE)}</div>")

    connect = (
        line(f"Add a custom connector named {chip('Hydros')}")
        + f"<div style='background:{_SOFT};border-radius:10px;padding:12px 14px;margin:10px 0 0;"
          f"font-family:Menlo,Consolas,monospace;font-size:15px;color:{_TEXT};word-break:break-all'>"
          f"{esc(connector)}</div>"
        + line("Sign in with the same Google account and allow it.", muted=True)
        + line(f"<a href='{s}{g.GUIDE_PATH}#connect' style='color:{_ACCENT};font-weight:600'>"
               "Where is that in my assistant?</a>"))

    bubble = ("display:inline-block;max-width:85%;padding:10px 14px;border-radius:16px;"
              "font-size:15px;margin:10px 0 0")
    ask = (f"<div style='text-align:right'><span style='{bubble};background:{_ACCENT};color:#fff;"
           f"text-align:left'>What is my tank's temperature right now, in Fahrenheit?</span></div>"
           f"<div><span style='{bubble};background:#eef1f4;color:{_TEXT}'>"
           f"Your tank is at 77.9 &deg;F right now.</span></div>")

    return "".join([
        f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"</head><body style='margin:0;padding:0;background:#f6f8fa'>"
        f"<table role=presentation width='100%' cellpadding=0 cellspacing=0 style='background:#f6f8fa'>"
        f"<tr><td align=center style='padding:16px 8px'>"
        f"<table role=presentation width='100%' cellpadding=0 cellspacing=0 "
        f"style='max-width:560px;table-layout:fixed;text-align:left;background:#fff;border:1px solid {_LINE};border-radius:14px;"
        f"font-family:{_FONT};color:{_TEXT};font-size:16px;line-height:1.45'>"
        f"<tr><td align=center style='padding:26px 20px 6px;text-align:center'>"
        f"<img src='{s}/logo.png' width=56 height=56 alt='' style='display:block;width:56px;height:56px;border:0;margin:0 auto'>"
        f"<h1 style='font-size:26px;margin:12px 0 4px'>You're in</h1>"
        f"<p style='margin:0;color:{_MUTED}'>Four steps and your assistant can read your tank.</p>"
        f"</td></tr>"
        f"<tr><td style='padding:14px 12px 6px'><table role=presentation width='100%' "
        f"cellpadding=0 cellspacing=0><tr>{strip}</tr></table></td></tr>",
        step(1, "Make a key in the HYDROS app", key),
        step(2, "Save it", save),
        step(3, "Connect your assistant", connect),
        step(4, "Ask it something", ask),
        f"<tr><td style='padding:26px 20px 8px;text-align:center' align=center>"
        f"<a href='{s}{g.GUIDE_PATH}' style='color:{_ACCENT};font-weight:600'>The full guide</a>"
        f"</td></tr>"
        f"<tr><td align=center style='padding:6px 20px 24px;text-align:center;color:{_MUTED};font-size:13px'>"
        f"You're getting this because you asked for access at "
        f"<a href='{s}{g.REQUEST_PATH}' style='color:{_MUTED}'>{esc(site)}{g.REQUEST_PATH}</a>.</td></tr>"
        f"</table></td></tr></table></body></html>",
    ])


def declined_text(site: str) -> tuple[str, str]:
    return (
        "Your Hydros MCP request",
        "Hi,\n\n"
        "Thanks for asking about Hydros MCP. Sorry, your request wasn't approved.\n\n"
        "If you have a question, just reply to this email."
        + _footer(site),
    )


def admin_text(site: str, who: str, waiting: int) -> tuple[str, str]:
    """The mail to each admin about a new request: the verified address, never the note."""
    others = waiting - 1
    more = (f" {others} other request{'s' if others != 1 else ''} also wait{'s' if others == 1 else ''}."
            if others > 0 else "")
    return (
        ADMIN_SUBJECT,
        f"{who} asked for access to Hydros MCP.{more}\n\n"
        f"Approve or decline on the admin page: {site}/admin\n\n"
        "Their note, if they left one, is on the admin page too."
        + f"\n\nHydros MCP\n{site}\nYou're getting this because you're an admin of this server.\n",
    )


def _key_footer(site: str) -> str:
    return f"\n\nHydros MCP\n{site}\nYou're getting this because you saved a HYDROS device key at {site}/setup.\n"


def key_warning_text(site: str, email: str, off_day: str, days: int) -> tuple[str, str]:
    return (
        f"Your Hydros MCP key switches off on {off_day}",
        "Hi,\n\n"
        f"Your HYDROS device key on Hydros MCP hasn't been used for a while. Keys that go {days} days "
        f"without use are switched off, and yours will be on {off_day}.\n\n"
        f"To keep it on, open {site}/setup and sign in with this Google account ({email}). "
        "Using the connector from your assistant keeps it on too.\n\n"
        "If it does switch off, you can save a key again on the same page any time."
        + _key_footer(site),
    )


def key_off_text(site: str, email: str, days: int) -> tuple[str, str]:
    return (
        "Your Hydros MCP key was switched off",
        "Hi,\n\n"
        f"Your HYDROS device key wasn't used for {days} days, so Hydros MCP deleted it. "
        "You still have access.\n\n"
        f"To use it again, open {site}/setup, sign in with this Google account ({email}) "
        "and save a device key."
        + _key_footer(site),
    )


class Mailer:
    """Sends the access emails through Gmail, or does nothing when mail is off."""

    def __init__(self, settings: Settings):
        self.sender = plain_address(settings.mail_from)
        # Google shows an app password in groups of four; the spaces aren't part of it.
        self._password = "".join((settings.mail_app_password or "").split())
        self.name = (settings.mail_from_name or "").replace("\r", " ").replace("\n", " ").strip()
        self.reply_to = plain_address(settings.contact_email)
        self.site = settings.site
        self.settings = settings
        self.admins = {a for a in map(plain_address, settings.admins) if a}
        if bool(settings.mail_from) != bool(self._password) or (settings.mail_from and not self.sender):
            # Half set up: say so once at start, without either value.
            logs.event(log, logging.WARNING, "mail_off", reason="needs MAIL_FROM and MAIL_APP_PASSWORD")

    @property
    def on(self) -> bool:
        return bool(self.sender and self._password and self.site)

    def build(self, to: str, subject: str, body: str, html_body: str = "") -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = formataddr((self.name, self.sender)) if self.name else self.sender
        msg["To"] = to
        if self.reply_to and self.reply_to.lower() != self.sender.lower():
            msg["Reply-To"] = self.reply_to
        msg["Subject"] = subject
        msg["Date"] = formatdate(localtime=False)
        msg["Message-ID"] = make_msgid(domain=self.sender.rpartition("@")[2])
        # Tells out-of-office replies and the like not to answer it.
        msg["Auto-Submitted"] = "auto-generated"
        msg.set_content(body)
        if html_body:
            msg.add_alternative(html_body, subtype="html")
        return msg

    def _send_now(self, msg: EmailMessage) -> None:
        context = ssl.create_default_context()
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=TIMEOUT) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(self.sender, self._password)
            smtp.send_message(msg)

    async def send(self, kind: str, to: str, subject: str, body: str, html_body: str = "") -> str:
        """Send one mail. Returns "sent", "failed" or "off"; never raises."""
        to = plain_address(to)
        if not self.on or not to:
            return "off"
        try:
            await asyncio.wait_for(asyncio.to_thread(self._send_now, self.build(to, subject, body, html_body)),
                                   TIMEOUT + 5)
        except Exception as exc:  # noqa: BLE001 - a mail must never break the page
            # The class name only: the server's reply text can echo the address.
            logs.event(log, logging.WARNING, "mail", kind=kind, result="failed",
                       reason=type(exc).__name__)
            return "failed"
        logs.event(log, logging.INFO, "mail", kind=kind, result="sent")
        return "sent"

    async def request_received(self, to: str) -> str:
        return await self.send(RECEIVED, to, *received_text(self.site))

    async def approved(self, to: str) -> str:
        return await self.send(APPROVED, to, *approved_mail(self.settings, plain_address(to)))

    async def admin_notice(self, who: str, waiting: int) -> list[str]:
        """Tell each admin, in a mail of their own, that `who` (a verified address) asked."""
        who = plain_address(who)
        if not who:
            return []
        subject, body = admin_text(self.site, who, waiting)
        return [await self.send(ADMIN_NOTICE, admin, subject, body)
                for admin in sorted(self.admins)]

    async def declined(self, to: str) -> str:
        return await self.send(DECLINED, to, *declined_text(self.site))

    async def key_warning(self, to: str, off_day: str, days: int) -> str:
        return await self.send(KEY_WARNING, to, *key_warning_text(self.site, plain_address(to), off_day, days))

    async def key_off(self, to: str, days: int) -> str:
        return await self.send(KEY_OFF, to, *key_off_text(self.site, plain_address(to), days))
