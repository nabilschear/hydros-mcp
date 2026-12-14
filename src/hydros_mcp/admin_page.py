"""The /admin page: manage who may use the server, and the provider key.

Only admins can open it (ADMIN_EMAILS, default: the owner, which is the first
address in ALLOWED_EMAILS). Admins come only from environment variables, so
nothing done on this page can make someone else an admin.

What it can do:
* add and remove Google accounts on the allow-list (takes effect at once);
* see, for each person, whether a device key is saved and when they last used
  a tool;
* delete a person's saved device key, or remove them together with their key;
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
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from .access import AccessList, check_provider_key_format
from .hydros import HydrosError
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


def add_admin_routes(mcp, tenants: Tenants, access: AccessList) -> None:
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

    async def key_status(email: str) -> str:
        saved = await tenants.keys.get(email) if tenants.keys else None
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
        parts = [f"<p>Signed in as <b>{html.escape(me)}</b>.</p>", messages.get(msg, "")]
        if err in errors:
            parts.append(f"<p class=err>{html.escape(errors[err])}</p>")

        # People
        rows = []
        for email in await access.everyone():
            is_admin = access.is_admin(email)
            saved = await tenants.keys.get(email) if tenants.keys else None
            actions = []
            if saved and saved.get("deviceKey"):
                actions.append(button("/admin/users/key/delete", csrf, "Delete key", email=email))
            if not is_admin:
                actions.append(button("/admin/users/remove", csrf, "Remove", email=email))
            rows.append(
                f"<tr><td>{html.escape(email)}{' <b>(admin)</b>' if is_admin else ''}</td>"
                f"<td>{await key_status(email)}</td>"
                f"<td>{_when(await tenants.usage.last_used(email), tz)}</td>"
                f"<td><code>{log_id(email)}</code></td>"
                f"<td>{' '.join(actions)}</td></tr>"
            )
        limit = settings.max_device_keys
        keys_saved = await tenants.saved_key_count(access)
        room = f"{keys_saved} of {limit} device keys saved." if limit else f"{keys_saved} device keys saved."
        if limit and keys_saved >= limit:
            room = f"<span class=err>{room} Nobody new can save a key until one is deleted.</span>"
        parts.append(
            f"<h2>People</h2><p>{room}</p><table><tr><th>Google account</th><th>Device key</th><th>Last used</th>"
            "<th>Log ID</th><th></th></tr>"
            + "".join(rows) + "</table>"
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
        _, problem = await access.add(form.get("email", ""))
        if problem:
            return page(f"<p class=err>{html.escape(problem)}</p><p><a href='/admin'>Back</a></p>", 400)
        log.info("An admin added an account to the allow-list")
        return back(msg="added")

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
        if tenants.keys is not None:
            await tenants.keys.delete(email)
        await tenants.usage.forget(email)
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
