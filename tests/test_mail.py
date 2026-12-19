"""Emails to people who ask for access: off by default, and sent only to verified addresses."""

from __future__ import annotations

import asyncio
import html
import logging
import re
import smtplib
from html.parser import HTMLParser

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from hydros_mcp import mailer as mailer_mod
from hydros_mcp import request_page
from hydros_mcp.config import Settings
from hydros_mcp.mailer import Mailer
from hydros_mcp.server import create_server

from test_multiuser import BASE, OWNER, STRANGER, csrf_of, net, settings
from test_requests import admin_page, ask, google_says  # noqa: F401 - the fixture is used by name
from test_server import reset_fake

SENDER = "hydros-test-sender@example.com"
PASSWORD = "abcd efgh ijkl mnop"  # shown by Google in groups of four
CONTACT = "support-group@example.com"


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


@pytest.fixture
def outbox(monkeypatch):
    """Catch what would go to Gmail instead of sending it."""
    sent: list = []
    monkeypatch.setattr(Mailer, "_send_now", lambda self, msg: sent.append(msg))
    return sent


def mail_settings(**over) -> Settings:
    values = dict(mail_from=SENDER, mail_app_password=PASSWORD, contact_email=CONTACT)
    values.update(over)
    return settings(**values)


def build(**over):
    mcp = create_server(mail_settings(**over), transport=httpx.MockTransport(net))
    return mcp, mcp.http_app(path="/mcp", stateless_http=True)


def text_of(msg) -> str:
    """The plain-text part, whether the mail has an HTML part or not."""
    return msg.get_body(("plain",)).get_content()


def bodies(sent) -> list[str]:
    return [text_of(m) for m in sent]


# ------------------------------------------------------------ off unless set up

@pytest.mark.parametrize("over", [
    dict(mail_from="", mail_app_password=None),
    dict(mail_from=SENDER, mail_app_password=None),
    dict(mail_from="", mail_app_password=PASSWORD),
    dict(mail_from="not an address", mail_app_password=PASSWORD),
    dict(mail_from=f"{SENDER}\nBcc: x@example.com", mail_app_password=PASSWORD),
])
def test_mail_is_off_unless_both_settings_are_good(over, outbox, google_says):
    assert not Mailer(settings(**over)).on
    _, app = build(**over)
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, "from the reef club") == "sent"
        assert "get an email" not in tc.get("/request?r=sent").text
        page = admin_page(tc)
        r = tc.post("/admin/requests/approve", data={"csrf": csrf_of(page), "email": STRANGER},
                    follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=approved"
    assert outbox == []


def test_settings_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("MAIL_FROM", SENDER)
    monkeypatch.setenv("MAIL_APP_PASSWORD", PASSWORD)
    monkeypatch.delenv("MAIL_FROM_NAME", raising=False)
    s = Settings.from_env()
    assert s.mail_from == SENDER and s.mail_app_password == PASSWORD and s.mail_from_name == "Hydros MCP"


def test_half_set_up_logs_a_warning_without_either_value(caplog):
    with caplog.at_level(logging.WARNING):
        Mailer(settings(mail_from=SENDER))
    assert "mail_off" in caplog.text and SENDER not in caplog.text


# ------------------------------------------------------------ the three emails

def test_asking_sends_one_received_email_to_the_verified_address(outbox, google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, "Dana <b>from</b> the club\nBcc: evil@example.com") == "sent"
        # Asking again sends nothing more.
        assert ask(tc, STRANGER, "again") == "waiting"
        assert "You'll get an email" in tc.get("/request?r=sent").text
        assert "You'll get an email" in tc.get("/").text  # the waiting step, on a later visit
    assert sorted(m["To"] for m in outbox) == [OWNER, STRANGER]
    msg = next(m for m in outbox if m["To"] == STRANGER)
    assert msg["To"] == STRANGER
    assert msg["From"] == f"Hydros MCP <{SENDER}>"
    assert msg["Reply-To"] == CONTACT
    assert msg["Subject"] == "We got your Hydros MCP request"
    assert msg["Auto-Submitted"] == "auto-generated"
    assert msg["Bcc"] is None and msg["Cc"] is None
    body = text_of(msg)
    assert f"See where it stands: {BASE}/" in body and f"{BASE}/request" not in body
    # Text a stranger posts with the form never goes into a mail.
    assert "Dana" not in body and "evil" not in body


def test_someone_already_on_the_list_gets_no_mail(outbox, google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, OWNER) == "in"
    assert outbox == []


def test_approve_sends_one_button_to_get_started(outbox, google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        ask(tc, STRANGER)
        outbox.clear()
        page = admin_page(tc)
        r = tc.post("/admin/requests/approve", data={"csrf": csrf_of(page), "email": STRANGER},
                    follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=approved&mail=sent"
        assert "We emailed them." in tc.get(r.headers["location"]).text
    assert len(outbox) == 1 and outbox[0]["To"] == STRANGER
    assert outbox[0]["Subject"] == "You're in: Hydros MCP"
    body = text_of(outbox[0])
    # To the welcome page with its one Google button, then their own step.
    assert f"Get started: {BASE}/welcome\n" in body and STRANGER in body
    # No setup steps in the mail: the app page walks them through it.
    assert "Issue Key" not in body and f"{BASE}/mcp" not in body
    for old in ("/setup", "/guide", "/request"):
        assert f"{BASE}{old}" not in body
    page = outbox[0].get_body(("html",)).get_content()
    assert f"href='{BASE}/welcome'" in page and ">Get started</a>" in page
    assert "Issue Key" not in page and "/guide" not in page


def test_decline_sends_a_short_note(outbox, google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        ask(tc, STRANGER, "please")
        outbox.clear()
        page = admin_page(tc)
        token = csrf_of(page)
        r = tc.post("/admin/requests/decline", data={"csrf": token, "email": STRANGER},
                    follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=declined&mail=sent"
        # A request that isn't waiting any more sends nothing.
        for path in ("/admin/requests/decline", "/admin/requests/approve"):
            tc.post(path, data={"csrf": token, "email": STRANGER}, follow_redirects=False)
    assert len(outbox) == 1 and outbox[0]["To"] == STRANGER
    assert outbox[0]["Subject"] == "Your Hydros MCP request wasn't approved"
    assert "wasn't approved" in text_of(outbox[0])


def test_approving_an_address_nobody_asked_with_sends_nothing(outbox, google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        r = tc.post("/admin/requests/approve", data={"csrf": csrf_of(page), "email": "other@example.com"},
                    follow_redirects=False)
        assert r.headers["location"] == "/admin?err=norequest"
    assert outbox == []


def test_reply_to_is_left_off_without_a_contact(outbox):
    m = Mailer(mail_settings(contact_email=""))
    asyncio.run(m.request_received(STRANGER))
    assert outbox[0]["Reply-To"] is None


def test_mail_result_on_the_admin_page_comes_only_from_fixed_codes(google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        plain = admin_page(tc)
        crafted = tc.get("/admin", params={"mail": "<script>x</script>"}).text
    assert "<script>x</script>" not in crafted and crafted.count("<p") == plain.count("<p")


# ------------------------------------------------------------ failures

@pytest.mark.parametrize("error", [
    smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted " + SENDER.encode()),
    OSError("network is unreachable"),
    TimeoutError(),
])
def test_a_failed_send_never_breaks_the_page_and_logs_no_details(monkeypatch, caplog, google_says, error):
    def boom(self, msg):
        raise error
    monkeypatch.setattr(Mailer, "_send_now", boom)
    mcp, app = build()
    with caplog.at_level(logging.INFO):
        with TestClient(app, base_url=BASE) as tc:
            assert ask(tc, STRANGER) == "sent"
            page = admin_page(tc)
            r = tc.post("/admin/requests/approve", data={"csrf": csrf_of(page), "email": STRANGER},
                        follow_redirects=False)
            assert r.headers["location"] == "/admin?msg=approved&mail=failed"
            assert "didn't go" in tc.get(r.headers["location"]).text
    lines = [r for r in caplog.records if r.getMessage() == "mail"]
    # received, the admin's notice, approved
    assert len(lines) == 3 and all(r.fields["result"] == "failed" for r in lines)
    assert {r.fields["reason"] for r in lines} == {type(error).__name__}
    # The server's own lines (the test client logs the fake sign-in's addresses).
    ours = "\n".join(f"{r.getMessage()} {getattr(r, 'fields', '')} {r.exc_text or ''}" for r in caplog.records
                      if r.name.startswith("hydros_mcp"))
    for secret in (SENDER, STRANGER, OWNER, PASSWORD, "abcdefghijklmnop", "not accepted"):
        assert secret not in ours


def test_a_sent_mail_logs_its_kind_and_nothing_else(outbox, caplog):
    with caplog.at_level(logging.INFO):
        asyncio.run(Mailer(mail_settings()).approved(STRANGER))
    line = [r for r in caplog.records if r.getMessage() == "mail"][0]
    assert line.fields == {"kind": "request_approved", "result": "sent"}
    assert STRANGER not in caplog.text and SENDER not in caplog.text


# ------------------------------------------------------------ how it talks to Gmail

class FakeSMTP:
    instances: list = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.steps: list = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.steps.append("quit")

    def ehlo(self):
        self.steps.append("ehlo")

    def starttls(self, context=None):
        self.steps.append(("starttls", context))

    def login(self, user, password):
        self.steps.append(("login", user, password))

    def send_message(self, msg):
        self.steps.append(("send", msg["To"]))


def test_sends_to_gmail_over_checked_tls_before_the_password(monkeypatch):
    FakeSMTP.instances = []
    monkeypatch.setattr(mailer_mod.smtplib, "SMTP", FakeSMTP)
    assert asyncio.run(Mailer(mail_settings()).declined(STRANGER)) == "sent"
    smtp = FakeSMTP.instances[0]
    assert (smtp.host, smtp.port) == ("smtp.gmail.com", 587) and smtp.timeout
    names = [s if isinstance(s, str) else s[0] for s in smtp.steps]
    assert names == ["ehlo", "starttls", "ehlo", "login", "send", "quit"]
    context = smtp.steps[1][1]
    assert context.check_hostname and context.verify_mode.name == "CERT_REQUIRED"
    # The spaces Google shows in an app password are dropped.
    assert smtp.steps[3] == ("login", SENDER, "abcdefghijklmnop")


def test_the_host_cant_be_changed_by_a_setting():
    # There is no setting for it: the password only ever goes to Google.
    assert not any("smtp" in f for f in Settings.__dataclass_fields__)


# ------------------------------------------------------------ the guide

def test_the_app_page_says_email_comes_only_when_mail_is_on(google_says):
    for over, mail in (({}, True), ({"mail_from": "", "mail_app_password": None}, False)):
        _, app = build(**over)
        with TestClient(app, base_url=BASE) as tc:
            assert ask(tc, STRANGER) == "sent"
            sent, later = tc.get("/?r=sent").text, tc.get("/").text
        assert request_page.SENT in sent and request_page.WAITING in later
        assert ("You'll get an email" in sent) == mail and ("You'll get an email" in later) == mail
        assert ("Come back any time" in later) == (not mail)


def test_approved_mail_escapes_what_it_shows():
    from hydros_mcp.mailer import approved_mail

    mail = approved_mail(BASE, "dana+<b>@example.com")
    assert mail.subject == "You're in: Hydros MCP"
    assert "dana+<b>@example.com" in mail.text
    assert "<b>@example.com" not in mail.html and "dana+&lt;b&gt;@example.com" in mail.html


ALL_MAILS = {
    "received": lambda m: m.received_mail(BASE),
    "approved": lambda m: m.approved_mail(BASE, STRANGER),
    "declined": lambda m: m.declined_mail(BASE),
    "admin": lambda m: m.admin_mail(BASE, STRANGER, 2),
    "admin_auto": lambda m: m.admin_auto_mail(BASE, STRANGER, "maker.example"),
    "key_warning": lambda m: m.key_warning_mail(BASE, STRANGER, "Jan 31", 30),
    "key_off": lambda m: m.key_off_mail(BASE, STRANGER, 30),
}


@pytest.mark.parametrize("kind", sorted(ALL_MAILS))
def test_every_mail_shares_the_layout_with_the_logo_inside(kind):
    mail = ALL_MAILS[kind](mailer_mod)
    page = mail.html
    # The logo is part of the mail, never fetched from somewhere.
    assert f"src='cid:{mailer_mod.LOGO_CID}'" in page
    # No script, form or tracking: links to this server only, pictures only from inside the mail.
    assert "<script" not in page and "<form" not in page
    for src in re.findall(r"src='([^']+)'", page):
        assert src.startswith("cid:")
    for href in re.findall(r"href='([^']+)'", page):
        assert href.startswith(f"{BASE}/")
    # Light and dark, and every button's address is in the plain text too.
    assert "prefers-color-scheme:dark" in page and "name=color-scheme" in page
    buttons = re.findall(r"style='display:inline-block[^']*'>([^<]+)</a>", page)
    assert len(buttons) <= 1
    for label in buttons:
        assert f"{html.unescape(label)}: {BASE}/" in mail.text
    assert html.escape(mail.subject) in page and mail.text.strip()
    # Well formed: a stray quote inside a style would end the attribute early
    # and leave the rest of the styles as junk attribute names.
    names: set = set()

    class Attrs(HTMLParser):
        def handle_starttag(self, tag, attrs):
            names.update(name for name, _ in attrs)

    Attrs().feed(page)
    assert names <= {"lang", "charset", "name", "content", "class", "style", "role", "width", "height",
                     "cellpadding", "cellspacing", "border", "bgcolor", "align", "src", "alt", "href",
                     "target"}


def test_a_sent_mail_has_text_html_and_the_logo(outbox):
    asyncio.run(Mailer(mail_settings()).approved(STRANGER))
    msg = outbox[0]
    assert msg.get_content_type() == "multipart/alternative"
    assert msg.get_body(("plain",)) is not None and msg.get_body(("html",)) is not None
    logo = next(p for p in msg.walk() if p.get_content_type() == "image/png")
    assert logo["Content-ID"] == f"<{mailer_mod.LOGO_CID}>"
    assert logo.get_content_disposition() == "inline" and logo.get_filename() is None
    assert logo.get_content()[:8] == b"\x89PNG\r\n\x1a\n"


def test_each_admin_hears_of_a_new_request(outbox, google_says):
    second = "second-admin@example.com"
    _, app = build(admin_emails=[OWNER, second])
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, "Dana from the reef club") == "sent"
        assert ask(tc, STRANGER, "again") == "waiting"
    notices = [m for m in outbox if m["Subject"] == "Someone asked for access to Hydros MCP"]
    # One mail each, so admins don't see each other's addresses; none for a repeat visit.
    assert sorted(m["To"] for m in notices) == [OWNER, second]
    for m in notices:
        assert m["Cc"] is None and m["Bcc"] is None
        body = text_of(m)
        assert STRANGER in body and f"{BASE}/admin" in body
        assert "Dana" not in body and "reef club" not in body and "note" not in body


def test_admin_notice_counts_the_others_waiting():
    from hydros_mcp.mailer import admin_mail

    assert "other" not in admin_mail(BASE, STRANGER, 1).text
    assert "1 other request also waits." in admin_mail(BASE, STRANGER, 2).text
    assert "3 other requests also wait." in admin_mail(BASE, STRANGER, 4).text


def test_no_admin_notice_when_mail_is_off(outbox, google_says):
    _, app = build(mail_from="", mail_app_password=None)
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "sent"
    assert outbox == []
