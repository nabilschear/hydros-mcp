"""Automatic approval: a Google-verified address at a domain in AUTO_APPROVE_DOMAINS is let in at once."""

from __future__ import annotations

import logging

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from hydros_mcp import mailer as mailer_mod
from hydros_mcp.access import auto_domain
from hydros_mcp.admin_page import AUTO_PILL
from hydros_mcp.config import DEFAULT_AUTO_APPROVE_DOMAINS, Settings, split_domains
from hydros_mcp.mailer import Mailer
from hydros_mcp.server import create_server

from test_mail import CONTACT, PASSWORD, SENDER, bodies
from test_multiuser import BASE, FRIEND, OWNER, STRANGER, csrf_of, net, settings, sign_in
from test_requests import admin_page, allowed, ask, google_says, waiting_part  # noqa: F401 - fixture by name
from test_server import FRIEND_DEVICE, reset_fake

MAKER = "maker.example"          # the domain the owner named
STAFF = f"pat@{MAKER}"
STAFF_2 = f"sam@{MAKER}"
PILL = f"<span class=pill>{AUTO_PILL}</span>"   # the mark beside a name on the Admin tab

# Addresses that must never pass for coralvue.com, each a way a stranger might try.
LOOK_ALIKES = [
    "pat@coralvue.com.evil.example",     # the name goes on
    "pat@notcoralvue.com",               # only ends the same
    "pat@evil-coralvue.com",
    "pat@sub.coralvue.com",              # a subdomain is another domain
    "pat@mail.coralvue.com",
    "pat@coralvue.co",                   # only starts the same
    "pat@coralvue.com.",                 # a trailing dot
    "pat@coralvue.comm",
    "pat@coralvue.org",
    "pat@coral-vue.com",
    "pat@c0ralvue.com",
    "pat@cor\u0430lvue.com",             # a Cyrillic letter that looks like "a"
    "pat@coralvue\u3002com",             # a full stop from another script
    "pat@coralvue.com@evil.example",     # two @
    "pat@evil.example@coralvue.com",
    "coralvue.com@evil.example",         # the name before the @
    "pat+coralvue.com@evil.example",
    "pat@evil.example?coralvue.com",
    "pat@evil.example#@coralvue.com",
    "pat@evil.example/coralvue.com",
    "pat@evil.example (coralvue.com)",
    "pat@coralvue.com\n@evil.example",
    "pat@coralvue.com\x00.evil.example",
    "\"pat@coralvue.com\"@evil.example",
    "pat@[coralvue.com]",
    "@coralvue.com",
    "coralvue.com",
    "pat@",
    "",
]


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


@pytest.fixture
def outbox(monkeypatch):
    sent: list = []
    monkeypatch.setattr(Mailer, "_send_now", lambda self, msg: sent.append(msg))
    return sent


def build(**over):
    values = dict(auto_approve_domains=[MAKER])
    values.update(over)
    mcp = create_server(settings(**values), transport=httpx.MockTransport(net))
    return mcp, mcp.http_app(path="/mcp", stateless_http=True)


def with_mail(**over):
    return build(mail_from=SENDER, mail_app_password=PASSWORD, contact_email=CONTACT, **over)


def people_part(page: str) -> str:
    return page.split("<h2>People</h2>")[1].split("<h2>HYDROS provider key</h2>")[0]


# ------------------------------------------------------------ which addresses match

@pytest.mark.parametrize("email", ["pat@coralvue.com", "Pat.Reef@CoralVue.COM", "  pat@coralvue.com  ",
                                   "p@CORALVUE.COM", "pat+tank@coralvue.com"])
def test_an_address_at_the_domain_matches_whatever_its_capitals(email):
    assert auto_domain(email, ["coralvue.com"]) == "coralvue.com"
    assert auto_domain(email, ["CoralVue.com"]) == "coralvue.com"


@pytest.mark.parametrize("email", LOOK_ALIKES)
def test_look_alikes_never_match(email):
    assert auto_domain(email, ["coralvue.com"]) is None


def test_nothing_matches_an_empty_list_or_odd_input():
    for domains in ([], None, set()):
        assert auto_domain("pat@coralvue.com", domains) is None
    for odd in (None, 7, b"pat@coralvue.com", ["pat@coralvue.com"]):
        assert auto_domain(odd, ["coralvue.com"]) is None
    # Each domain stands for itself only.
    assert auto_domain("pat@b.example", ["a.example", "b.example"]) == "b.example"
    assert auto_domain("pat@c.example", ["a.example", "b.example"]) is None


# ------------------------------------------------------------ the setting

def test_the_default_is_coralvue_and_an_empty_setting_switches_it_off(monkeypatch):
    monkeypatch.delenv("AUTO_APPROVE_DOMAINS", raising=False)
    assert DEFAULT_AUTO_APPROVE_DOMAINS == "coralvue.com"
    assert Settings.from_env().auto_approve_domains == ["coralvue.com"]
    for off in ("", "  ", ","):
        monkeypatch.setenv("AUTO_APPROVE_DOMAINS", off)
        assert Settings.from_env().auto_approve_domains == []
    monkeypatch.setenv("AUTO_APPROVE_DOMAINS", " Maker.Example , other.example,maker.example ")
    assert Settings.from_env().auto_approve_domains == ["maker.example", "other.example"]
    # A server built without the setting (the tests' own) approves nobody automatically.
    assert settings().auto_approve_domains == []


@pytest.mark.parametrize("loose", [
    "*", "*.coralvue.com", ".coralvue.com", "@coralvue.com", "pat@coralvue.com", "coralvue",
    "com", "https://coralvue.com", "coralvue.com/", "coralvue.com:443", "coralvue..com",
    "-coralvue.com", "coralvue-.com", "coral vue.com", "coralvue.com;evil.example",
    "cor\u0430lvue.com", "coralvue.com,*", "x" * 250 + ".com",
])
def test_a_loose_entry_stops_the_server(loose):
    with pytest.raises(SystemExit):
        split_domains(loose)


@pytest.mark.parametrize("public", ["gmail.com", "GMail.com", "googlemail.com", "outlook.com", "hotmail.com",
                                    "yahoo.com", "icloud.com", "proton.me", "coralvue.com, gmail.com"])
def test_a_public_mail_domain_stops_the_server(public):
    with pytest.raises(SystemExit) as stop:
        split_domains(public)
    assert "public mail domain" in str(stop.value)


# ------------------------------------------------------------ signing in

def test_a_verified_address_at_the_domain_is_let_in_at_once(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        # The note isn't needed and isn't kept.
        assert ask(tc, STAFF, "a note nobody stores") == "in"
        # They can save a key like anyone on the list.
        page = tc.get("/?view=setup").text
        saved = tc.post("/setup/key", data={"csrf": csrf_of(page), "device_key": FRIEND_DEVICE},
                        follow_redirects=False)
        assert saved.status_code == 303
    assert allowed(mcp, STAFF)
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        assert "No requests are waiting." in waiting_part(page) and "a note nobody stores" not in page
        people = people_part(page)
        # On People like anyone approved, marked, with a Remove button.
        assert f"<b>{STAFF}</b> {PILL}" in people
        assert people.count(PILL) == 1
        assert f"name=email value='{STAFF}'" in people
        assert f"Accounts at {MAKER} skip the wait" in page
    # Asking again changes nothing.
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"


def test_capitals_in_the_address_dont_matter(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, "Pat@Maker.EXAMPLE") == "in"
    assert allowed(mcp, STAFF)


def test_an_address_google_didnt_verify_is_not_let_in(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        for claims in (dict(email_verified=False), dict(email_verified="false"), dict(email_verified=None),
                       dict(aud="someone-else"), dict(iss="https://accounts.example"), dict(exp=1)):
            assert ask(tc, STAFF, **claims) == "failed", claims
    assert not allowed(mcp, STAFF)
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        assert STAFF not in page and "No requests are waiting." in waiting_part(page)


@pytest.mark.parametrize("email", [f"pat@{MAKER}.evil.example", f"pat@not{MAKER}", f"pat@sub.{MAKER}",
                                   "pat@maker.exampl", f"{MAKER}@evil.example", STRANGER])
def test_everyone_else_still_waits_for_approve(email, google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, email) == "sent"
        assert ask(tc, email) == "waiting"
    assert not allowed(mcp, email)
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        assert "1 waiting" in waiting_part(page) and PILL not in page


def test_off_without_the_setting(google_says):
    mcp, app = build(auto_approve_domains=[])
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "sent"
        assert ask(tc, "pat@coralvue.com") == "sent"
    assert not allowed(mcp, STAFF) and not allowed(mcp, "pat@coralvue.com")
    with TestClient(app, base_url=BASE) as tc:
        assert "skip the wait" not in admin_page(tc)


def test_someone_added_by_hand_isnt_marked(google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        tc.post("/admin/users/add", data={"csrf": csrf_of(page), "email": STAFF_2})
        assert PILL not in people_part(tc.get("/admin").text)
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"
    with TestClient(app, base_url=BASE) as tc:
        people = people_part(admin_page(tc))
        assert people.count(PILL) == 1 and f"<b>{STAFF_2}</b> <span class=pill>" not in people


# ------------------------------------------------------------ what the owner said still holds

def test_removing_someone_keeps_them_out(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        r = tc.post("/admin/users/remove", data={"csrf": csrf_of(page), "email": STAFF}, follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=removedauto"
        page = tc.get("/admin?msg=removedauto").text
        assert "aren't let back in automatically" in page
        assert STAFF not in people_part(page) and PILL not in page
        assert STAFF in page.split("<h3>Turned down</h3>")[1].split("</table>")[0]
    assert not allowed(mcp, STAFF)
    # Signing in again doesn't undo the owner's Remove.
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "declined"
    assert not allowed(mcp, STAFF)
    # Forget lets them back in the same way; so would adding them by hand.
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        tc.post("/admin/requests/forget", data={"csrf": csrf_of(page), "email": STAFF})
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"
    assert allowed(mcp, STAFF)


def test_removing_anyone_else_works_as_before(google_says):
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        r = tc.post("/admin/users/remove", data={"csrf": csrf_of(page), "email": FRIEND}, follow_redirects=False)
        assert r.headers["location"] == "/admin?msg=removed"
        assert "<h3>Turned down</h3>" not in tc.get("/admin").text
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, FRIEND) == "sent"


def test_leaving_by_choice_doesnt_keep_them_out(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"
        page = tc.get("/?view=setup").text
        gone = tc.post("/setup/leave", data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert gone.status_code == 303
    assert not allowed(mcp, STAFF)
    with TestClient(app, base_url=BASE) as tc:
        assert PILL not in admin_page(tc)
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"
    assert allowed(mcp, STAFF)


def test_nobody_new_while_requests_are_off(google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        tc.post("/admin/requests/open", data={"csrf": csrf_of(page), "open": "no"})
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "closed"
    assert not allowed(mcp, STAFF)
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        tc.post("/admin/requests/open", data={"csrf": csrf_of(page), "open": "yes"})
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"


def test_they_wait_like_anyone_while_every_device_key_is_in_use(google_says):
    mcp, app = build(max_device_keys=1)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": FRIEND_DEVICE})
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF, "from the maker") == "sent"
    assert not allowed(mcp, STAFF)
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        assert "1 waiting" in waiting_part(page) and STAFF in waiting_part(page)
        # Once there is room, their next sign-in lets them in and answers the request.
        tc.post("/admin/users/key/delete", data={"csrf": csrf_of(page), "email": FRIEND})
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"
    assert allowed(mcp, STAFF)
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        assert "No requests are waiting." in waiting_part(page) and "from the maker" not in page
        assert PILL in people_part(page)


def test_a_declined_request_stays_declined(google_says):
    mcp, app = build(max_device_keys=1)
    with TestClient(app, base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/setup").text), "device_key": FRIEND_DEVICE})
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "sent"
        page = admin_page(tc)
        tc.post("/admin/requests/decline", data={"csrf": csrf_of(page), "email": STAFF})
        tc.post("/admin/users/key/delete", data={"csrf": csrf_of(page), "email": FRIEND})
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "declined"
    assert not allowed(mcp, STAFF)


# ------------------------------------------------------------ the emails and the log

def test_the_person_and_each_admin_get_one_email(outbox, google_says):
    second = "second-admin@example.com"
    _, app = with_mail(admin_emails=[OWNER, second])
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF, "a private note") == "in"
        assert ask(tc, STAFF) == "in"  # coming back sends nothing more
    assert sorted(m["To"] for m in outbox) == sorted([STAFF, OWNER, second])
    to_staff = next(m for m in outbox if m["To"] == STAFF)
    assert to_staff["Subject"] == mailer_mod.APPROVED_SUBJECT
    for admin in (OWNER, second):
        notice = next(m for m in outbox if m["To"] == admin)
        assert notice["Subject"] == mailer_mod.ADMIN_AUTO_SUBJECT != mailer_mod.ADMIN_SUBJECT
        text = notice.get_body(("plain",)).get_content()
        assert STAFF in text and "let in right away" in text and f"the address is at {MAKER}" in text
        assert f"See who's in: {BASE}/admin" in text and "You can remove them" in text
    for text in bodies(outbox):
        assert "a private note" not in text and "UTC" not in text


def test_no_email_for_someone_who_still_has_to_wait(outbox, google_says):
    _, app = with_mail()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "sent"
    subjects = sorted(m["Subject"] for m in outbox)
    assert mailer_mod.ADMIN_AUTO_SUBJECT not in subjects and mailer_mod.APPROVED_SUBJECT not in subjects
    assert mailer_mod.ADMIN_SUBJECT in subjects


def test_it_works_with_mail_off(outbox, google_says):
    mcp, app = build()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"
    assert allowed(mcp, STAFF) and outbox == []


def test_a_failed_email_doesnt_stop_the_approval(monkeypatch, google_says):
    def broken(self, msg):
        raise OSError("no route")
    monkeypatch.setattr(Mailer, "_send_now", broken)
    mcp, app = with_mail()
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STAFF) == "in"
    assert allowed(mcp, STAFF)


def test_the_log_says_only_that_it_happened(outbox, caplog, google_says):
    _, app = with_mail()
    with caplog.at_level(logging.INFO):
        with TestClient(app, base_url=BASE) as tc:
            assert ask(tc, STAFF, "a private note") == "in"
            assert ask(tc, STAFF) == "in"
    lines = [r for r in caplog.records if r.getMessage() == "access_auto_approved"]
    assert len(lines) == 1 and lines[0].fields == {}
    assert not [r for r in caplog.records if r.getMessage() == "access_request"]
    kinds = sorted(r.fields["kind"] for r in caplog.records if r.getMessage() == "mail")
    assert kinds == ["admin_auto_approved", "request_approved"]
    for record in caplog.records:
        text = record.getMessage() + repr(getattr(record, "fields", ""))
        assert STAFF not in text and "pat" not in text and MAKER not in text and "a private note" not in text


def test_the_privacy_page_says_so_only_when_it_is_on():
    _, app = build()
    with TestClient(app, base_url=BASE) as tc:
        page = tc.get("/privacy").text
        assert f"your address is at {MAKER}, there is no wait" in page
        assert "If you were approved automatically, they get one saying so" in page
    _, app = build(auto_approve_domains=[])
    with TestClient(app, base_url=BASE) as tc:
        assert "approved automatically" not in tc.get("/privacy").text


# ------------------------------------------------------------ APPROVALS=off

def test_approvals_are_on_unless_the_owner_turns_them_off(monkeypatch):
    monkeypatch.delenv("APPROVALS", raising=False)
    assert Settings.from_env().approvals is True and settings().approvals is True
    monkeypatch.setenv("APPROVALS", "off")
    assert Settings.from_env().approvals is False


def test_with_approvals_off_anyone_verified_gets_in_and_the_owner_hears(outbox, google_says):
    mcp, app = with_mail(approvals=False, auto_approve_domains=[])
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "in"
    assert allowed(mcp, STRANGER)
    assert sorted(m["To"] for m in outbox) == sorted([STRANGER, OWNER])
    assert next(m for m in outbox if m["To"] == OWNER)["Subject"] == mailer_mod.ADMIN_AUTO_SUBJECT
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        assert f"<b>{STRANGER}</b> {PILL}" in people_part(page)
        assert "Approvals are off" in page
    # The privacy page says there's no wait for now.
    with TestClient(app, base_url=BASE) as tc:
        assert "For now there is no wait" in tc.get("/privacy").text


def test_with_approvals_off_an_unverified_address_still_isnt_let_in(google_says):
    mcp, app = build(approvals=False, auto_approve_domains=[])
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER, email_verified=False) != "in"
    assert not allowed(mcp, STRANGER)


def test_with_approvals_off_remove_still_sticks(google_says):
    mcp, app = build(approvals=False, auto_approve_domains=[])
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "in"
    with TestClient(app, base_url=BASE) as tc:
        page = admin_page(tc)
        tc.post("/admin/users/remove", data={"csrf": csrf_of(page), "email": STRANGER})
    with TestClient(app, base_url=BASE) as tc:
        assert ask(tc, STRANGER) == "declined"
    assert not allowed(mcp, STRANGER)
