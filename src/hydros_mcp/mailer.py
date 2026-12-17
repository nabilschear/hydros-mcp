"""Short emails to people who ask for access: request received, approved, declined.

Off unless the owner sets both MAIL_FROM (the sending Gmail address) and
MAIL_APP_PASSWORD (a Google app password for that account, kept in Secret
Manager). With either missing, nothing is sent and every page works as before.

How a mail goes out: one connection to Gmail's own mail server
(smtp.gmail.com, port 587), upgraded to TLS with the certificate checked
before the password is sent, then one message. The host is fixed, so the
password can only ever go to Google.

What keeps it safe and quiet:

- Mail only ever goes to an address Google has just verified for that
  person: the one that signed in on the request page. Nothing a visitor types
  is used as an address, a subject or a header, and the note is never echoed.
- Each mail is sent once, when something happens (a new request, the owner's
  Approve or Decline). A repeat visit to the request page sends nothing.
- A failed send never stops the request or the approval; it is logged and the
  page carries on.
- The log line names the kind of mail and whether it went, never the address,
  the password or the mail server's own words (only the kind of failure).
"""

from __future__ import annotations

import asyncio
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


def approved_text(site: str, email: str) -> tuple[str, str]:
    return (
        "You're in: Hydros MCP",
        "Hi,\n\n"
        "You're approved for Hydros MCP. The setup guide walks you through the rest: make a "
        "device key in the HYDROS app, save it on the setup page, and add the connector to "
        "your assistant.\n\n"
        f"Setup guide: {site}/guide\n\n"
        f"Sign in with the same Google account you asked with ({email})."
        + _footer(site),
    )


def declined_text(site: str) -> tuple[str, str]:
    return (
        "Your Hydros MCP request",
        "Hi,\n\n"
        "Thanks for asking about Hydros MCP. Sorry, your request wasn't approved.\n\n"
        "If you have a question, just reply to this email."
        + _footer(site),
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
        if bool(settings.mail_from) != bool(self._password) or (settings.mail_from and not self.sender):
            # Half set up: say so once at start, without either value.
            logs.event(log, logging.WARNING, "mail_off", reason="needs MAIL_FROM and MAIL_APP_PASSWORD")

    @property
    def on(self) -> bool:
        return bool(self.sender and self._password and self.site)

    def build(self, to: str, subject: str, body: str) -> EmailMessage:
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
        return msg

    def _send_now(self, msg: EmailMessage) -> None:
        context = ssl.create_default_context()
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=TIMEOUT) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(self.sender, self._password)
            smtp.send_message(msg)

    async def send(self, kind: str, to: str, subject: str, body: str) -> str:
        """Send one mail. Returns "sent", "failed" or "off"; never raises."""
        to = plain_address(to)
        if not self.on or not to:
            return "off"
        try:
            await asyncio.wait_for(asyncio.to_thread(self._send_now, self.build(to, subject, body)),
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
        return await self.send(APPROVED, to, *approved_text(self.site, plain_address(to)))

    async def declined(self, to: str) -> str:
        return await self.send(DECLINED, to, *declined_text(self.site))
