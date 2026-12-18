"""Emails about requests for access: to the person who asked (request received,
approved, declined) and to each admin (a new request is waiting, or someone at
an AUTO_APPROVE_DOMAINS domain was approved automatically). Also two to
a person whose saved device key goes unused: a warning before it is switched
off, and a note when it is (idle_keys.py).

Every mail is HTML in one shared layout (`compose`): the logo, a heading, a
line or two and at most one button to the server's own page, with a
plain-text part carrying the same words. None of them carries setup steps;
the app page walks people through those.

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
  Approve or Decline, an automatic approval, a key nearing its unused date, a
  key switched off).
  Asking again sends nothing.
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
from dataclasses import dataclass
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
ADMIN_AUTO = "admin_auto_approved"
ADMIN_AUTO_SUBJECT = "Someone was approved automatically on Hydros MCP"
KEY_WARNING = "key_warning"
KEY_OFF = "key_off"


def plain_address(value: str | None) -> str:
    """The address if it is one plain address, else "" (so it can't carry a second header)."""
    address = (value or "").strip()
    return address if len(address) <= 254 and _ADDRESS.fullmatch(address) else ""


@dataclass(frozen=True)
class Mail:
    subject: str
    text: str
    html: str


# Every mail shares one layout: the logo, a heading, a line or two, at most one
# button, small print, then a footer saying why it came. Mail clients ignore
# most style sheets, so the styles are inline and the button is a table cell;
# the small <style> block only adds dark colours where the app supports them
# (Apple Mail; Gmail's apps darken the mail themselves) and narrower margins on
# a phone. Each mail also has a plain-text part with the same words and the
# button's address written out.
#
# The logo goes inside the mail (LOGO_CID), so it shows without loading
# anything from the server and without the "show images" step some apps ask
# for. Links go only to the server's own pages.
LOGO_CID = "hydros-mcp-logo@mail"
LOGO_FILE = "logo-mail.png"  # 112 px square: the site logo, small, shown at 56

_ACCENT = "#0a6c88"
_TEXT = "#1c2733"
_MUTED = "#5d6b78"
_LINE = "#dfe5ea"
_PAGE = "#f3f6f8"
_FONT = "-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Helvetica,Arial,sans-serif"  # no quotes: it goes inside style='...'
_STYLE = (
    ":root{color-scheme:light dark;supported-color-schemes:light dark}"
    "@media (prefers-color-scheme:dark){"
    ".hm-page{background:#0e151c!important}"
    ".hm-card{background:#17212b!important;border-color:#2a3744!important}"
    ".hm-text{color:#e6edf3!important}"
    ".hm-muted,.hm-muted a{color:#9aa8b5!important}"
    ".hm-btn{background:#1688ab!important}}"
    "@media (max-width:520px){.hm-pad{padding-left:22px!important;padding-right:22px!important}}"
)


def _logo() -> bytes:
    from importlib.resources import files
    return files("hydros_mcp").joinpath("static", LOGO_FILE).read_bytes()


def compose(site: str, subject: str, heading: str, lines: list[str],
            button: tuple[str, str] | None = None, notes: list[str] = (),
            reason: str = "") -> Mail:
    """One mail in the shared layout. Every string is plain text and escaped here."""
    esc = html.escape
    host = site.split("://", 1)[-1].rstrip("/")

    text = "\n\n".join(
        [heading, *lines]
        + ([f"{button[0]}: {button[1]}"] if button else [])
        + list(notes)
        + [f"--\nHydros MCP\n{site}\n{reason}".rstrip()]) + "\n"

    def para(words: str, size: int, cls: str, colour: str, top: int) -> str:
        return (f"<tr><td class='hm-pad {cls}' align=center style='padding:{top}px 40px 0;"
                f"font-family:{_FONT};font-size:{size}px;line-height:1.5;color:{colour};"
                f"text-align:center'>{esc(words)}</td></tr>")

    rows = [
        f"<tr><td class=hm-pad align=center style='padding:36px 40px 0'>"
        f"<img src='cid:{LOGO_CID}' width=56 height=56 alt='Hydros MCP' "
        f"style='display:block;width:56px;height:56px;border:0;outline:none;margin:0 auto'></td></tr>",
        f"<tr><td class='hm-pad hm-text' align=center style='padding:18px 40px 0;font-family:{_FONT};"
        f"font-size:24px;line-height:1.3;font-weight:700;color:{_TEXT};text-align:center'>"
        f"{esc(heading)}</td></tr>",
    ]
    rows += [para(line, 16, "hm-text", _TEXT, 14) for line in lines]
    if button:
        label, url = button
        href = esc(url, quote=True)
        rows.append(
            f"<tr><td align=center style='padding:28px 40px 0'>"
            f"<table role=presentation cellpadding=0 cellspacing=0 border=0 style='margin:0 auto'><tr>"
            f"<td class=hm-btn align=center bgcolor='{_ACCENT}' style='background:{_ACCENT};border-radius:10px'>"
            f"<a href='{href}' target=_blank style='display:inline-block;padding:14px 30px;"
            f"font-family:{_FONT};font-size:17px;font-weight:700;line-height:1.2;color:#ffffff;"
            f"text-decoration:none;border-radius:10px'>{esc(label)}</a>"
            f"</td></tr></table></td></tr>")
    rows += [para(note, 14, "hm-muted", _MUTED, 18 if i == 0 else 6) for i, note in enumerate(notes)]
    rows.append("<tr><td style='padding:36px 0 0;font-size:0;line-height:0'>&nbsp;</td></tr>")

    s = esc(site, quote=True)
    page = "".join([
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<meta name=color-scheme content='light dark'>"
        "<meta name=supported-color-schemes content='light dark'>"
        f"<title>{esc(subject)}</title><style>{_STYLE}</style></head>"
        f"<body class=hm-page style='margin:0;padding:0;background:{_PAGE}'>"
        # The preview line some inboxes show under the subject.
        f"<div style='display:none;max-height:0;overflow:hidden;opacity:0'>{esc(lines[0] if lines else heading)}</div>"
        f"<table role=presentation class=hm-page width='100%' cellpadding=0 cellspacing=0 border=0 "
        f"bgcolor='{_PAGE}' style='background:{_PAGE}'><tr><td align=center style='padding:28px 12px'>"
        f"<table role=presentation class=hm-card width='100%' cellpadding=0 cellspacing=0 border=0 "
        f"bgcolor='#ffffff' style='max-width:520px;background:#ffffff;border:1px solid {_LINE};"
        f"border-radius:16px'>",
        *rows,
        "</table>"
        f"<table role=presentation width='100%' cellpadding=0 cellspacing=0 border=0 style='max-width:520px'>"
        f"<tr><td class='hm-pad hm-muted' align=center style='padding:18px 40px 0;font-family:{_FONT};"
        f"font-size:13px;line-height:1.5;color:{_MUTED};text-align:center'>"
        f"<a href='{s}/' target=_blank style='color:{_MUTED};font-weight:600;text-decoration:none'>Hydros MCP</a>"
        f" &middot; <a href='{s}/' target=_blank style='color:{_MUTED}'>{esc(host)}</a>"
        + (f"<br>{esc(reason)}" if reason else "")
        + "</td></tr></table></td></tr></table></body></html>",
    ])
    return Mail(subject, text, page)


def _asked(site: str) -> str:
    return "You're getting this because you asked for access to Hydros MCP."


def _saved(site: str) -> str:
    return "You're getting this because you saved a HYDROS device key on Hydros MCP."


def received_mail(site: str) -> Mail:
    return compose(
        site, "We got your Hydros MCP request", "We got your request",
        ["Thanks for asking to use Hydros MCP. We'll email you again once it's been looked at."],
        ("See where it stands", f"{site}/"),
        reason=_asked(site))


APPROVED_SUBJECT = "You're in: Hydros MCP"


def approved_mail(site: str, email: str) -> Mail:
    """The "you're in" mail: one button to the app page, which walks them through setup."""
    return compose(
        site, APPROVED_SUBJECT, "You're in",
        ["Your request to use Hydros MCP was approved. The app takes you through the rest: "
         "make a device key, save it, and connect your assistant."],
        ("Get started", f"{site}/"),
        [f"Sign in with the Google account you asked with: {email}"],
        reason=_asked(site))


def declined_mail(site: str) -> Mail:
    return compose(
        site, "Your Hydros MCP request wasn't approved", "About your request",
        ["Thanks for asking about Hydros MCP. Sorry, your request wasn't approved."],
        notes=["Questions? Just reply to this email."],
        reason=_asked(site))


def admin_mail(site: str, who: str, waiting: int) -> Mail:
    """The mail to each admin about a new request: the verified address, never the note."""
    others = waiting - 1
    more = (f" {others} other request{'s' if others != 1 else ''} also wait{'s' if others == 1 else ''}."
            if others > 0 else "")
    return compose(
        site, ADMIN_SUBJECT, "New request for access",
        [f"{who} asked to use Hydros MCP.{more}"],
        ("Approve or decline", f"{site}/admin"),
        ["Their note, if they left one, is on the admin page."],
        reason="You're getting this because you're an admin of this server.")


def admin_auto_mail(site: str, who: str, domain: str) -> Mail:
    """The mail to each admin when someone was approved automatically: the verified
    address and the domain (from AUTO_APPROVE_DOMAINS) that let them in."""
    return compose(
        site, ADMIN_AUTO_SUBJECT, "Approved automatically",
        [f"{who} asked to use Hydros MCP and was let in right away, because the address is at {domain}."],
        ("See who's in", f"{site}/admin"),
        ["Nothing for you to do. You can remove them on the admin page."],
        reason="You're getting this because you're an admin of this server.")


def key_warning_mail(site: str, email: str, off_day: str, days: int) -> Mail:
    return compose(
        site, f"Your Hydros MCP key switches off on {off_day}", f"Your key switches off on {off_day}",
        [f"Your HYDROS device key on Hydros MCP hasn't been used in a while. Keys that go {days} days "
         "without use are switched off."],
        ("Keep my key on", f"{site}/"),
        [f"Sign in as {email} to keep it. Using Hydros from your assistant keeps it on too.",
         "If it does switch off, you can save a key again any time."],
        reason=_saved(site))


def key_off_mail(site: str, email: str, days: int) -> Mail:
    return compose(
        site, "Your Hydros MCP key was switched off", "Your key was switched off",
        [f"Your HYDROS device key wasn't used for {days} days, so Hydros MCP deleted it. "
         "You still have access."],
        ("Add a key again", f"{site}/"),
        [f"Sign in as {email}."],
        reason=_saved(site))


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
            # The logo travels inside the mail, next to the HTML that shows it.
            msg.get_payload()[1].add_related(_logo(), maintype="image", subtype="png",
                                             cid=f"<{LOGO_CID}>", disposition="inline")
        return msg

    def _send_now(self, msg: EmailMessage) -> None:
        context = ssl.create_default_context()
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=TIMEOUT) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(self.sender, self._password)
            smtp.send_message(msg)

    async def send(self, kind: str, to: str, mail: Mail) -> str:
        """Send one mail. Returns "sent", "failed" or "off"; never raises."""
        to = plain_address(to)
        if not self.on or not to:
            return "off"
        try:
            await asyncio.wait_for(asyncio.to_thread(self._send_now,
                                                     self.build(to, mail.subject, mail.text, mail.html)),
                                   TIMEOUT + 5)
        except Exception as exc:  # noqa: BLE001 - a mail must never break the page
            # The class name only: the server's reply text can echo the address.
            logs.event(log, logging.WARNING, "mail", kind=kind, result="failed",
                       reason=type(exc).__name__)
            return "failed"
        logs.event(log, logging.INFO, "mail", kind=kind, result="sent")
        return "sent"

    async def request_received(self, to: str) -> str:
        return await self.send(RECEIVED, to, received_mail(self.site))

    async def approved(self, to: str) -> str:
        return await self.send(APPROVED, to, approved_mail(self.site, plain_address(to)))

    async def admin_notice(self, who: str, waiting: int) -> list[str]:
        """Tell each admin, in a mail of their own, that `who` (a verified address) asked."""
        who = plain_address(who)
        if not who:
            return []
        mail = admin_mail(self.site, who, waiting)
        return [await self.send(ADMIN_NOTICE, admin, mail) for admin in sorted(self.admins)]

    async def admin_auto_notice(self, who: str, domain: str) -> list[str]:
        """Tell each admin, in a mail of their own, that `who` (a verified address)
        was approved automatically for being at `domain` (one the owner set)."""
        who = plain_address(who)
        if not who:
            return []
        mail = admin_auto_mail(self.site, who, domain)
        return [await self.send(ADMIN_AUTO, admin, mail) for admin in sorted(self.admins)]

    async def declined(self, to: str) -> str:
        return await self.send(DECLINED, to, declined_mail(self.site))

    async def key_warning(self, to: str, off_day: str, days: int) -> str:
        return await self.send(KEY_WARNING, to, key_warning_mail(self.site, plain_address(to), off_day, days))

    async def key_off(self, to: str, days: int) -> str:
        return await self.send(KEY_OFF, to, key_off_mail(self.site, plain_address(to), days))
