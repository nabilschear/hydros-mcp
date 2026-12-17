"""The /admin page: manage who may use the server, and the provider key.

Only admins can open it (ADMIN_EMAILS, default: the owner, which is the first
address in ALLOWED_EMAILS). Admins come only from environment variables, so
nothing done on this page can make someone else an admin.

What it can do:
* add and remove Google accounts on the allow-list (takes effect at once);
* approve or turn down the requests made from the app page (/), stop
  and start taking them, and forget an address that was turned down;
* see, for each person, whether a device key is saved and when that key was
  last used, and how many keys were used this quarter (what CoralVue bills by);
* delete a person's saved device key, or remove them together with their key;
* when mail is set up (mailer.py), Approve and Decline each send the person
  one short email, and the page says whether it went;
* replace the HYDROS provider key. The new key is checked with one read-only
  call first, then stored encrypted in Firestore and used instead of the one in
  Secret Manager, until it's taken off again.

It signs in through the app page's Google sign-in (/setup/callback), so it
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
from .idle_keys import day_text
from .mailer import Mailer
from .setup_page import (_HEADERS, ADMIN_COOKIE, OLD_SESSION_COOKIE, SESSION_COOKIE, admin_signer, origin_ok,
                         read_form, render, tabs)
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


def _ago(ts: int | float, now: float | None = None) -> str:
    """How long ago, in plain words: "just now", "5 min ago", "3 hours ago", "2 days ago"."""
    seconds = max(0, int((time.time() if now is None else now) - ts))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 2 * 86400:
        hours = seconds // 3600
        return f"{hours} hour{'' if hours == 1 else 's'} ago"
    return f"{seconds // 86400} days ago"


def add_admin_routes(mcp, tenants: Tenants, access: AccessList, requests: AccessRequests,
                     mailer: Mailer | None = None) -> None:
    settings = tenants.settings
    base_url = (settings.base_url or "").rstrip("/")
    origin = "{0.scheme}://{0.netloc}".format(urlparse(base_url))
    sessions = admin_signer(settings.server_secret or "")
    tz = settings.display_tz
    project = f"?project={settings.gcp_project}" if settings.gcp_project else ""

    def page(body: str, status: int = 200) -> Response:
        return render(body, status, TITLE, wide=True)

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

    def button(action: str, csrf: str, label: str, look: str = "", **fields: str) -> str:
        """A one-button form. `look` is a style only: "", "plain" or "danger", plus "small"."""
        hidden = "".join(f"<input type=hidden name={k} value='{html.escape(v, quote=True)}'>"
                         for k, v in fields.items())
        cls = f" class='{look}'" if look else ""
        return (f"<form class=inline method=post action='{action}'>"
                f"<input type=hidden name=csrf value='{csrf}'>{hidden}"
                f"<button type=submit{cls}>{html.escape(label)}</button></form>")

    def cell(label: str, content: str) -> str:
        # The label shows above each value when the table folds into cards on a phone.
        return f"<td data-label='{label}'>{content}</td>"

    def log_id(email: str) -> str:
        return html.escape(tenants.keys.log_id(email)) if tenants.keys else ""

    def key_status(saved: dict[str, Any] | None) -> str:
        if saved and saved.get("deviceKey"):
            name = html.escape(str(saved.get("deviceName") or "a controller"))
            # Which kind of key it is, once HYDROS has shown it (see DeviceKeyStore.note_access).
            kind = {"write": " <span class='pill good'>can make changes</span>",
                    "read": " <span class=pill>read only</span>"}.get(known_access(saved), "")
            return (f"Saved for {name}{kind}<br>"
                    f"<span class=note>{_when(saved.get('savedAt'), tz)}</span>")
        return "<span class='pill bad'>None yet</span>"

    messages = {
        "added": "<p class=ok>Added. They can sign in now.</p>",
        "removed": "<p class=ok>Removed, with their saved device key.</p>",
        "keydeleted": "<p class=ok>Their saved device key is deleted.</p>",
        "provider": "<p class=ok>New provider key saved. Tools use it from now on.</p>",
        "providerreset": "<p class=ok>Back to the provider key in Secret Manager.</p>",
        "approved": "<p class=ok>Approved. They can set up now; the app shows them the next step "
                    "when they come back.</p>",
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
        "nodevice": "Save your own device key on the Setup tab first, so the new provider key can be "
                    "checked against your controller.",
        "refused": "HYDROS didn't accept that provider key with your device key. A device key only works "
                   "with the provider it was made for, so you may need a new device key for this provider.",
        "unreachable": "Couldn't check the key with HYDROS just now. Try again in a minute.",
        "norequest": "That request isn't waiting any more.",
        "nokeyroom": "Every device key this server may hold is in use, so a new person couldn't save "
                     "one. Delete a key or remove someone first, then approve.",
        "listfull": "The list is full, so nobody can be added.",
    }

    async def switch_off_cell(email: str, saved: dict[str, Any] | None) -> str:
        """The date a person's key switches off for going unused, with when they were
        warned and last kept it on; or when it was switched off."""
        idle = tenants.idle
        if not (saved and saved.get("deviceKey")):
            gone = await tenants.usage.switched_off_at(email)
            return f"<span class=note>Switched off {day_text(gone, tz)}</span>" if gone else ""
        found = await idle.status(email, saved)
        if not found:
            return ""
        lines = [f"<span title='{html.escape(_when(found['off_at'], tz))}'>{day_text(found['off_at'], tz)}</span>"]
        if found.get("warned_at"):
            lines.append(f"<span class=note>Warned {day_text(found['warned_at'], tz)}</span>")
        if found.get("kept_at"):
            lines.append(f"<span class=note>Kept on {day_text(found['kept_at'], tz)}</span>")
        return "<br>".join(lines)

    @mcp.custom_route("/admin", methods=["GET"])
    async def admin_home(request: Request) -> Response:
        admin = current_admin(request)
        if admin is None:
            return page(tabs("admin") + "<section class=card><p>Admin needs a fresh Google sign-in "
                        "every hour.</p><p><a class=btn href='/admin/login'>Sign in with Google</a></p>"
                        "</section>")
        csrf = csrf_of(admin)
        me = str(admin["email"])
        msg = request.query_params.get("msg", "")
        err = request.query_params.get("err", "")
        parts = [
            tabs("admin"),
            f"<div class=bar><p class=note>Signed in as <b>{html.escape(me)}</b></p>"
            + button("/admin/logout", csrf, "Sign out", "plain small") + "</div>",
            messages.get(msg, ""),
            mail_results.get(request.query_params.get("mail", ""), ""),
        ]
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
                f"<tr>{cell('Google account', f'<b>{html.escape(who)}</b>')}{cell('Note', note)}"
                f"{cell('Asked', _when(req.get('at'), tz))}<td><div class=actions>"
                + button("/admin/requests/approve", csrf, "Approve", "small", email=who)
                + button("/admin/requests/decline", csrf, "Decline", "danger small", email=who)
                + "</div></td></tr>"
            )
        section = ["<section class=card><h2>Access requests</h2>"]
        if asked:
            section.append(
                f"<p>{len(asked)} waiting. Google checked each address; the note is what they typed.</p>"
                "<div class=rows><table><tr><th>Google account</th><th>Note</th><th>Asked</th><th></th></tr>"
                + "".join(asked) + "</table></div>"
            )
            if limit and keys_saved >= limit:
                section.append(f"<p class=err>All {limit} device keys are in use, so approving waits "
                               "until one is deleted.</p>")
        else:
            section.append("<p class=note>No requests are waiting.</p>")
        if taking:
            section.append(
                "<div class=bar><p class=note>The <a href='/request'>request page</a> is open.</p>"
                + button("/admin/requests/open", csrf, "Stop taking requests", "plain small", open="no")
                + "</div>")
        else:
            section.append(
                "<div class=bar><p class=err>The <a href='/request'>request page</a> is not taking requests.</p>"
                + button("/admin/requests/open", csrf, "Take requests again", "small", open="yes")
                + "</div>")
        if turned_down:
            section.append(
                "<h3>Turned down</h3><div class=rows><table>"
                + "".join(
                    f"<tr>{cell('Google account', html.escape(str(r.get('email', ''))))}"
                    f"{cell('Turned down', _when(r.get('at'), tz))}<td><div class=actions>"
                    f"{button('/admin/requests/forget', csrf, 'Forget', 'plain small', email=str(r.get('email', '')))}"
                    "</div></td></tr>" for r in turned_down)
                + "</table></div><p class=note>Forget lets the account ask again.</p>"
            )
        section.append(
            "<details><summary>How requests work</summary><p class=note>Approve adds the account "
            "to People at once. Decline keeps the address for 90 days so it can't ask again. "
            f"At most {MAX_PENDING} requests wait at a time, and one that isn't answered is deleted "
            "after 30 days. To let someone in directly, add them under People.</p></details></section>"
        )
        parts.append("".join(section))

        # People
        idle = tenants.idle if tenants.idle is not None and tenants.idle.on else None
        if idle is not None:
            # Checks everyone's key for going unused, at most every few hours.
            await idle.sweep()
        people = [(email, await tenants.keys.get(email) if tenants.keys else None)
                  for email in await access.everyone()]
        rows = []
        for email, saved in people:
            is_admin = access.is_admin(email)
            has_key = bool(saved and saved.get("deviceKey"))
            used = await tenants.usage.key_last_used(email, saved)
            actions = []
            if has_key:
                actions.append(button("/admin/users/key/delete", csrf, "Delete key", "plain small", email=email))
            if not is_admin:
                actions.append(button("/admin/users/remove", csrf, "Remove", "danger small", email=email))
            last = ((f"<span title='{html.escape(_when(used, tz))}'>{_ago(used)}</span>") if used
                    else "<span class=note>Not yet</span>") if has_key else ""
            off = await switch_off_cell(email, saved) if idle is not None else ""
            rows.append(
                f"<tr>{cell('Google account', f'<b>{html.escape(email)}</b>' + (' <span class=pill>admin</span>' if is_admin else ''))}"
                f"{cell('Device key', key_status(saved))}"
                f"{cell('Key last used', last)}"
                + (cell('Switches off', off) if idle is not None else "") +
                f"{cell('Log ID', f'<code>{log_id(email)}</code>')}"
                f"<td><div class=actions>{''.join(actions)}</div></td></tr>"
            )
        full = bool(limit and keys_saved >= limit)
        saved_stat = (
            f"<div class='stat{' bad' if full else ''}'>Device keys saved"
            f"<b>{keys_saved}{f' of {limit}' if limit else ''}</b>"
            + ("<span class=note>Nobody new can save a key until one is deleted.</span>" if full else "")
            + "</div>"
        )
        # What CoralVue bills by: the keys that made a request this quarter.
        quarter = quarter_of(time.time())
        used_now = await tenants.usage.keys_used(people, quarter)
        used_before = await tenants.usage.keys_used(people, quarter_before(quarter))
        first = quarter_start(quarter)
        since = f"{first:%b} {first.day}"
        over = used_now > FREE_KEYS_PER_QUARTER
        used_note = (f"That is over CoralVue's {FREE_KEYS_PER_QUARTER} free keys for a quarter."
                     if over else f"CoralVue: up to {FREE_KEYS_PER_QUARTER} are free.")
        if used_before:
            used_note += f" Last quarter: {used_before}."
        used_stat = (
            f"<div class='stat{' bad' if over else ''}'>Keys used since {since}"
            f"<b>{used_now} {'key' if used_now == 1 else 'keys'}</b>"
            f"<span class=note>{used_note}</span></div>"
        )
        parts.append(
            f"<section class=card><h2>People</h2><div class=stats>{saved_stat}{used_stat}</div>"
            "<div class=rows><table><tr><th>Google account</th><th>Device key</th><th>Key last used</th>"
            + ("<th>Switches off</th>" if idle is not None else "") +
            "<th>Log ID</th><th></th></tr>"
            + "".join(rows) + "</table></div>"
            "<form class=add method=post action='/admin/users/add'>"
            f"<input type=hidden name=csrf value='{csrf}'>"
            "<input type=email name=email autocomplete=off required maxlength=254 "
            "aria-label='Add a Google account' placeholder='Add a Google account'>"
            "<button type=submit>Add</button></form>"
            "<details><summary>About this list</summary>"
            "<p class=note>CoralVue counts the keys that make a request in a quarter, and up to "
            f"{FREE_KEYS_PER_QUARTER} are free. A key that was replaced, deleted or removed still "
            "counts for that quarter.</p>"
            + (f"<p class=note>A saved key that goes {idle.days} days without use is switched off. "
               "Using it, or coming back to the app page, starts the count again. With email on, "
               "the person gets a warning a few days before; <i>Switches off</i> shows that date, "
               "when they were warned and when they last kept it on.</p>" if idle is not None else "") +
            "<p class=note>Removing someone stops their tool calls at once and deletes their saved key. "
            "Ask them to revoke the key in the HYDROS app too. Admins are set in ADMIN_EMAILS on the "
            "Cloud Run service.</p>"
            "<p class=note>The log ID is how a person shows up in the record of changes sent to a "
            "controller (log lines named <code>write</code>), so their address is never logged.</p>"
            "<p class=note>If your Google sign-in app is still in <i>Testing</i>, Google also needs each "
            "new person on its test user list: "
            f"<a href='https://console.cloud.google.com/auth/audience{html.escape(project)}' "
            "target=_blank rel=noopener>Google Auth Platform, Audience</a>. Publishing the app once "
            "(same page, <i>Publish app</i>) ends that step.</p></details></section>"
        )

        # Provider key
        _, source, saved_at = await tenants.provider.current()
        where = {
            "page": f"Replaced on this page, {_when(saved_at, tz)}",
            "secret": "From Secret Manager",
            "none": "<span class=err>Not set</span>",
        }[source]
        parts.append(
            f"<section class=card><h2>HYDROS provider key</h2><p>{where}. It's never shown here.</p>"
            + (button("/admin/provider/clear", csrf, "Go back to the Secret Manager key", "plain small")
               if source == "page" else "")
            + "<details><summary>Replace the provider key</summary>"
            "<form method=post action='/admin/provider'>"
            f"<input type=hidden name=csrf value='{csrf}'>"
            "<label for=p>New provider key</label><br>"
            "<input id=p type=password name=provider_key autocomplete=off required maxlength=512>"
            "<p class=note>It's checked with one read of your own controller first, then stored "
            "encrypted. Device keys only work with the provider they were made for, so people "
            "will need new device keys too.</p>"
            "<button type=submit>Save provider key</button></form></details></section>"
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
            # One sign-in opens both tabs, so signing out of one signs out of both.
            resp.delete_cookie(ADMIN_COOKIE, path="/admin")
            resp.delete_cookie(SESSION_COOKIE, path="/")
            resp.delete_cookie(OLD_SESSION_COOKIE, path="/setup")
        return resp
