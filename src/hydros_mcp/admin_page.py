"""The /admin page: manage who may use the server, and the provider key.

Only admins can open it (ADMIN_EMAILS, default: the owner, which is the first
address in ALLOWED_EMAILS). Admins come only from environment variables, so
nothing done on this page can make someone else an admin.

What it can do:
* add and remove Google accounts on the allow-list (takes effect at once);
* approve or turn down the requests made on the request page (/request), stop
  and start taking them, and forget an address that was turned down;
* see, for each person, whether a device key is saved and when that key was
  last used, and how many keys were used this quarter (what CoralVue bills by);
* delete a person's saved device key, or remove them together with their key;
* when mail is set up (mailer.py), Approve and Decline each send the person
  one short email, and the page says whether it went;
* replace the HYDROS provider key. The new key is checked with one read-only
  call first, then stored encrypted in Firestore and used instead of the one in
  Secret Manager, until it's taken off again.

It signs in through the setup page's Google sign-in (/setup/callback), so it
needs no extra redirect URI. Its session cookie is separate, scoped to /admin
and lasts an hour. It never shows any key back, and never logs keys or emails.
"""

from __future__ import annotations

import hmac
import html
import logging
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from .access import (
    FREE_KEYS_PER_QUARTER,
    MAX_PENDING,
    AccessList,
    AccessRequests,
    check_provider_key_format,
    quarter_before,
    quarter_of,
    quarter_start,
)
from .hydros import HydrosError
from .mailer import Mailer
from .setup_page import _HEADERS, ADMIN_COOKIE, admin_signer, origin_ok, read_form, render
from .tenants import Tenants, known_access

log = logging.getLogger(__name__)

TITLE = "HYDROS connector admin"


def _when(ts: int | None, tz: str) -> str:
    if not ts:
        return "never"
    try:
        zone = ZoneInfo(tz)
    except Exception:  # noqa: BLE001 - bad DISPLAY_TZ shouldn't break the page
        zone = timezone.utc
    return datetime.fromtimestamp(int(ts), zone).strftime("%b %-d, %Y %-I:%M %p")


def add_admin_routes(mcp, tenants: Tenants, access: AccessList, requests: AccessRequests,
                     mailer: Mailer | None = None) -> None:
    settings = tenants.settings
    base_url = (settings.base_url or "").rstrip("/")
    origin = "{0.scheme}://{0.netloc}".format(urlparse(base_url))
    sessions = admin_signer(settings.server_secret or "")
    tz = settings.display_tz
    project = f"?project={settings.gcp_project}" if settings.gcp_project else ""

    def page(body: str, status: int = 200) -> Response:
        return render(body, status, TITLE)

    def current_admin(request: Request) -> dict[str, Any] | None:
        session = sessions.loads(request.cookies.get(ADMIN_COOKIE))
        if not session or not access.is_admin(str(session.get("email", ""))):
            return None
        return session

    def csrf_of(session: dict[str, Any]) -> str:
        return sessions.token("csrf", session["sid"])

    def csrf_ok(request: Request, session: dict[str, Any], form: dict[str, str]) -> bool:
        if not origin_ok(request, origin):
            return False
        return hmac.compare_digest(form.get("csrf", ""), csrf_of(session))

    async def checked(request: Request) -> tuple[dict[str, Any], dict[str, str]] | Response:
        admin = current_admin(request)
        form = await read_form(request)
        if admin is None or form is None or not csrf_ok(request, admin, form):
            return page("<p class=err>Your admin session expired. <a href='/admin'>Start again</a>.</p>", 403)
        return admin, form

    def back(**query: str) -> RedirectResponse:
        target = "/admin" + (f"?{urlencode(query)}" if query else "")
        return RedirectResponse(target, status_code=303, headers=_HEADERS)

    def button(action: str, csrf: str, label: str, **fields: str) -> str:
        hidden = "".join(f"<input type=hidden name={k} value='{html.escape(v, quote=True)}'>"
                         for k, v in fields.items())
        return (f"<form class=inline method=post action='{action}'>"
                f"<input type=hidden name=csrf value='{csrf}'>{hidden}"
                f"<button type=submit>{html.escape(label)}</button></form>")

    def log_id(email: str) -> str:
        return html.escape(tenants.keys.log_id(email)) if tenants.keys else ""

    def key_status(saved: dict[str, Any] | None) -> str:
        if saved and saved.get("deviceKey"):
            name = html.escape(str(saved.get("deviceName") or "a controller"))
            # Which kind of key it is, once HYDROS has shown it (see DeviceKeyStore.note_access).
            kind = {"write": ", can make changes", "read": ", read only"}.get(known_access(saved), "")
            return f"Saved for {name}, {_when(saved.get('savedAt'), tz)}{kind}"
        return "<span class=err>None yet</span>"

    messages = {
        "added": "<p class=ok>Added. They can sign in now.</p>",
        "removed": "<p class=ok>Removed, with their saved device key.</p>",
        "keydeleted": "<p class=ok>Their saved device key is deleted.</p>",
        "provider": "<p class=ok>New provider key saved. Tools use it from now on.</p>",
        "providerreset": "<p class=ok>Back to the provider key in Secret Manager.</p>",
        "approved": "<p class=ok>Approved. They can set up now; the request page tells them so "
                    "the next time they check.</p>",
        "declined": "<p class=ok>Turned down. That account can't ask again unless you forget it below.</p>",
        "forgotten": "<p class=ok>Forgotten. That account can ask again.</p>",
        "requestsoff": "<p class=ok>The request page has stopped taking requests.</p>",
        "requestson": "<p class=ok>The request page is taking requests again.</p>",
    }
    # Whether the email to the person went, after Approve or Decline (mail on only).
    mail_results = {
        "sent": "<p class=ok>We emailed them.</p>",
        "failed": "<p class=err>The email to them didn't go. The log line \"mail\" says what kind "
                  "of failure it was.</p>",
    }
    # Errors travel as codes, so a crafted link can't put words on this page.
    errors = {
        "notlisted": "That account isn't on the list.",
        "admin": "Admins are set in ADMIN_EMAILS on the Cloud Run service and can't be removed here.",
        "nodevice": "Save your own device key on the setup page first, so the new provider key can be "
                    "checked against your controller.",
        "refused": "HYDROS didn't accept that provider key with your device key. A device key only works "
                   "with the provider it was made for, so you may need a new device key for this provider.",
        "unreachable": "Couldn't check the key with HYDROS just now. Try again in a minute.",
        "norequest": "That request isn't waiting any more.",
        "nokeyroom": "Every device key this server may hold is in use, so a new person couldn't save "
                     "one. Delete a key or remove someone first, then approve.",
        "listfull": "The list is full, so nobody can be added.",
    }

    @mcp.custom_route("/admin", methods=["GET"])
    async def admin_home(request: Request) -> Response:
        admin = current_admin(request)
        if admin is None:
            return page("<p>Sign in with an admin Google account.</p>"
                        "<p><a class=btn href='/admin/login'>Sign in with Google</a></p>")
        csrf = csrf_of(admin)
        me = str(admin["email"])
        msg = request.query_params.get("msg", "")
        err = request.query_params.get("err", "")
        parts = [f"<p>Signed in as <b>{html.escape(me)}</b>.</p>", messages.get(msg, ""),
                 mail_results.get(request.query_params.get("mail", ""), "")]
        if err in errors:
            parts.append(f"<p class=err>{html.escape(errors[err])}</p>")

        limit = settings.max_device_keys
        keys_saved = await tenants.saved_key_count(access)

        # Requests from the request page
        waiting = await requests.pending()
        turned_down = await requests.declined()
        taking = await requests.is_open()
        asked = []
        for req in waiting:
            who = str(req.get("email", ""))
            # The note is a stranger's text: shown as plain escaped words, never as a link.
            note = html.escape(str(req.get("note") or "")) or "<span class=note>none</span>"
            asked.append(
                f"<tr><td>{html.escape(who)}</td><td>{note}</td><td>{_when(req.get('at'), tz)}</td><td>"
                + button("/admin/requests/approve", csrf, "Approve", email=who) + " "
                + button("/admin/requests/decline", csrf, "Decline", email=who) + "</td></tr>"
            )
        if asked:
            parts.append(
                f"<h2>Access requests</h2><p>{len(asked)} waiting. Each address was verified by "
                "Google when the person signed in to ask; the note is whatever they typed.</p>"
                "<table><tr><th>Google account</th><th>Note</th><th>Asked</th><th></th></tr>"
                + "".join(asked) + "</table>"
            )
            if limit and keys_saved >= limit:
                parts.append(f"<p class=err>All {limit} device keys are in use, so approving waits "
                             "until one is deleted.</p>")
        else:
            parts.append("<h2>Access requests</h2><p>No requests are waiting.</p>")
        if taking:
            parts.append(
                "<p class=note>People ask on the <a href='/request'>request page</a>. Approve adds "
                "the account to the list below at once. Decline keeps the address for 90 days so "
                f"it can't ask again. At most {MAX_PENDING} requests wait at a time, and one that "
                "isn't answered is deleted after 30 days.</p>"
                + button("/admin/requests/open", csrf, "Stop taking requests", open="no"))
        else:
            parts.append(
                "<p class=err>The <a href='/request'>request page</a> is not taking requests.</p>"
                + button("/admin/requests/open", csrf, "Take requests again", open="yes"))
        if turned_down:
            parts.append(
                "<h3>Turned down</h3><table>"
                + "".join(
                    f"<tr><td>{html.escape(str(r.get('email', '')))}</td><td>{_when(r.get('at'), tz)}</td>"
                    f"<td>{button('/admin/requests/forget', csrf, 'Forget', email=str(r.get('email', '')))}"
                    "</td></tr>" for r in turned_down)
                + "</table><p class=note>Forget lets the account ask again. To let someone in "
                "directly, add their account below.</p>"
            )

        # People
        people = [(email, await tenants.keys.get(email) if tenants.keys else None)
                  for email in await access.everyone()]
        rows = []
        for email, saved in people:
            is_admin = access.is_admin(email)
            has_key = bool(saved and saved.get("deviceKey"))
            used = await tenants.usage.key_last_used(email, saved)
            actions = []
            if has_key:
                actions.append(button("/admin/users/key/delete", csrf, "Delete key", email=email))
            if not is_admin:
                actions.append(button("/admin/users/remove", csrf, "Remove", email=email))
            rows.append(
                f"<tr><td>{html.escape(email)}{' <b>(admin)</b>' if is_admin else ''}</td>"
                f"<td>{key_status(saved)}</td>"
                f"<td>{(_when(used, tz) if used else 'Not yet') if has_key else ''}</td>"
                f"<td><code>{log_id(email)}</code></td>"
                f"<td>{' '.join(actions)}</td></tr>"
            )
        room = f"{keys_saved} of {limit} device keys saved." if limit else f"{keys_saved} device keys saved."
        if limit and keys_saved >= limit:
            room = f"<span class=err>{room} Nobody new can save a key until one is deleted.</span>"
        # What CoralVue bills by: the keys that made a request this quarter.
        quarter = quarter_of(time.time())
        used_now = await tenants.usage.keys_used(people, quarter)
        used_before = await tenants.usage.keys_used(people, quarter_before(quarter))
        first = quarter_start(quarter)
        since = f"{first:%b} {first.day}"
        used_line = f"{used_now} {'key' if used_now == 1 else 'keys'} used since {since}."
        if used_now > FREE_KEYS_PER_QUARTER:
            used_line = (f"<span class=err>{used_line} That is over CoralVue's "
                         f"{FREE_KEYS_PER_QUARTER} free keys for a quarter.</span>")
        if used_before:
            used_line += f" Last quarter: {used_before}."
        parts.append(
            f"<h2>People</h2><p>{room}</p><p>{used_line}</p>"
            "<table><tr><th>Google account</th><th>Device key</th><th>Key last used</th>"
            "<th>Log ID</th><th></th></tr>"
            + "".join(rows) + "</table>"
            "<p class=note>CoralVue counts the keys that make a request in a quarter, and up to "
            f"{FREE_KEYS_PER_QUARTER} are free. A key that was replaced, deleted or removed still "
            "counts for that quarter.</p>"
            "<form method=post action='/admin/users/add'>"
            f"<input type=hidden name=csrf value='{csrf}'>"
            "<label for=e>Add a Google account</label><br>"
            "<input id=e type=email name=email autocomplete=off required maxlength=254>"
            "<button type=submit>Add</button></form>"
            "<p class=note>The log ID is how a person appears in the record of changes sent to a "
            "controller (log lines named <code>write</code>), so their address never has to be logged.</p>"
            "<p class=note>Removing someone stops their tool calls at once and deletes their saved key. "
            "Ask them to revoke the key in the HYDROS app too. Admins are set in ADMIN_EMAILS on the "
            "Cloud Run service.</p>"
            "<p class=note>If your Google sign-in app is still in <i>Testing</i>, Google also needs each "
            "new person on its test user list: "
            f"<a href='https://console.cloud.google.com/auth/audience{html.escape(project)}' "
            "target=_blank rel=noopener>Google Auth Platform, Audience</a>. Publishing the app once "
            "(same page, <i>Publish app</i>) ends that step; this list then decides who gets in.</p>"
        )

        # Provider key
        _, source, saved_at = await tenants.provider.current()
        where = {
            "page": f"Replaced on this page, {_when(saved_at, tz)}",
            "secret": "From Secret Manager",
            "none": "<span class=err>Not set</span>",
        }[source]
        parts.append(
            f"<h2>HYDROS provider key</h2><p>{where}. It isn't shown here, by design.</p>"
            "<form method=post action='/admin/provider'>"
            f"<input type=hidden name=csrf value='{csrf}'>"
            "<label for=p>Replace with a new provider key</label><br>"
            "<input id=p type=password name=provider_key autocomplete=off required maxlength=512>"
            "<p class=note>It's checked with one read of your own controller first, then stored "
            "encrypted. Friends' device keys only work with the provider they picked in the HYDROS app, "
            "so a new provider key means they need new device keys too.</p>"
            "<button type=submit>Save provider key</button></form>"
        )
        if source == "page":
            parts.append(button("/admin/provider/clear", csrf, "Go back to the Secret Manager key"))

        parts.append(
            "<h2>Your own device key</h2><p>Save or replace it on the "
            "<a href='/setup'>setup page</a>.</p>"
            + button("/admin/logout", csrf, "Sign out")
        )
        return page("".join(parts))

    @mcp.custom_route("/admin/users/add", methods=["POST"])
    async def admin_add(request: Request) -> Response:
        got = await checked(request)
        if isinstance(got, Response):
            return got
        _, form = got
        added, problem = await access.add(form.get("email", ""))
        if problem or added is None:
            return page(f"<p class=err>{html.escape(problem or '')}</p><p><a href='/admin'>Back</a></p>", 400)
        # If they had asked on the request page, that request is answered now.
        await requests.resolve(added)
        log.info("An admin added an account to the allow-list")
        return back(msg="added")

    @mcp.custom_route("/admin/requests/approve", methods=["POST"])
    async def admin_approve(request: Request) -> Response:
        got = await checked(request)
        if isinstance(got, Response):
            return got
        _, form = got
        email = form.get("email", "").strip().lower()
        # Only an address that is waiting can be approved here, so this button can
        # never add anyone who didn't sign in with Google to ask.
        if email not in [str(r.get("email")) for r in await requests.pending()]:
            return back(err="norequest")
        limit = settings.max_device_keys
        if limit and await tenants.saved_key_count(access) >= limit:
            return back(err="nokeyroom")
        added, problem = await access.add(email)
        if problem or added is None:
            return back(err="listfull")
        await requests.resolve(email)
        log.info("An admin approved an access request")
        mailed = await mailer.approved(email) if mailer else "off"
        return back(msg="approved", **({"mail": mailed} if mailed != "off" else {}))

    @mcp.custom_route("/admin/requests/decline", methods=["POST"])
    async def admin_decline(request: Request) -> Response:
        got = await checked(request)
        if isinstance(got, Response):
            return got
        _, form = got
        email = form.get("email", "").strip().lower()
        if not await requests.decline(email):
            return back(err="norequest")
        log.info("An admin turned down an access request")
        mailed = await mailer.declined(email) if mailer else "off"
        return back(msg="declined", **({"mail": mailed} if mailed != "off" else {}))

    @mcp.custom_route("/admin/requests/forget", methods=["POST"])
    async def admin_forget(request: Request) -> Response:
        got = await checked(request)
        if isinstance(got, Response):
            return got
        _, form = got
        if not await requests.forget(form.get("email", "")):
            return back(err="norequest")
        log.info("An admin forgot a turned-down access request")
        return back(msg="forgotten")

    @mcp.custom_route("/admin/requests/open", methods=["POST"])
    async def admin_requests_open(request: Request) -> Response:
        got = await checked(request)
        if isinstance(got, Response):
            return got
        _, form = got
        taking = form.get("open") == "yes"
        await requests.set_open(taking)
        log.info("An admin %s access requests", "reopened" if taking else "stopped")
        return back(msg="requestson" if taking else "requestsoff")

    @mcp.custom_route("/admin/users/remove", methods=["POST"])
    async def admin_remove(request: Request) -> Response:
        got = await checked(request)
        if isinstance(got, Response):
            return got
        _, form = got
        email = form.get("email", "").strip().lower()
        if access.is_admin(email):
            return back(err="admin")
        if email not in await access.emails():
            return back(err="notlisted")
        await access.remove(email)
        saved = await tenants.keys.get(email) if tenants.keys is not None else None
        if tenants.keys is not None:
            await tenants.keys.delete(email)
        await tenants.usage.forget(email, saved)
        log.info("An admin removed an account and its saved device key")
        return back(msg="removed")

    @mcp.custom_route("/admin/users/key/delete", methods=["POST"])
    async def admin_delete_key(request: Request) -> Response:
        got = await checked(request)
        if isinstance(got, Response):
            return got
        _, form = got
        email = form.get("email", "").strip().lower()
        if email not in await access.everyone():
            return back(err="notlisted")
        if tenants.keys is not None:
            await tenants.usage.keep(email, await tenants.keys.get(email))
            await tenants.keys.delete(email)
        log.info("An admin deleted a saved device key")
        return back(msg="keydeleted")

    @mcp.custom_route("/admin/provider", methods=["POST"])
    async def admin_provider(request: Request) -> Response:
        got = await checked(request)
        if isinstance(got, Response):
            return got
        admin, form = got
        new_key = form.get("provider_key", "").strip()
        problem = check_provider_key_format(new_key)
        if problem:
            return page(f"<p class=err>{html.escape(problem)}</p><p><a href='/admin'>Back</a></p>", 400)
        device_key, _ = await tenants.device_key_for(str(admin["email"]))
        if not device_key:
            return back(err="nodevice")
        try:
            await tenants.check_key(device_key, provider_key=new_key)
        except HydrosError as exc:
            return back(err="refused" if exc.status in (401, 403) else "unreachable")
        await tenants.provider.put(new_key)
        log.info("An admin replaced the provider key")
        return back(msg="provider")

    @mcp.custom_route("/admin/provider/clear", methods=["POST"])
    async def admin_provider_clear(request: Request) -> Response:
        got = await checked(request)
        if isinstance(got, Response):
            return got
        await tenants.provider.clear()
        log.info("An admin went back to the Secret Manager provider key")
        return back(msg="providerreset")

    @mcp.custom_route("/admin/logout", methods=["POST"])
    async def admin_logout(request: Request) -> Response:
        got = await checked(request)
        resp = back()
        if not isinstance(got, Response):
            resp.delete_cookie(ADMIN_COOKIE, path="/admin")
        return resp
