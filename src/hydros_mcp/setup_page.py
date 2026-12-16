"""The /setup page, where each allowed person saves their own device key.

It's a separate, small Google sign-in (OAuth code flow with PKCE) for the
browser, using the same Google OAuth client as the connector. It needs one
more redirect URI on that client: {BASE_URL}/setup/callback. The admin page
(admin_page.py) and the request page (request_page.py) sign in through the
same callback, so they need no other URI.

The page never shows a saved key back, never logs one, and only accepts a key
after one read-only call to HYDROS succeeds with it. The page itself never
changes anything on a controller, whatever access the key has.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urlencode, urlparse

import httpx2 as httpx
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from .access import AccessList
from .brand import HEAD_LINKS, HEADER_IMG
from .hydros import HydrosError
from .tenants import Tenants, check_device_key_format, known_access

log = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}

SESSION_COOKIE = "hydros_setup"
STATE_COOKIE = "hydros_setup_state"
ADMIN_COOKIE = "hydros_admin"
SESSION_SECONDS = 8 * 3600
ADMIN_SECONDS = 3600
STATE_SECONDS = 600
MAX_BODY = 4096

_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; form-action 'self' "
                               "https://accounts.google.com; frame-ancestors 'none'; base-uri 'none'",
    "X-Frame-Options": "DENY",
    # Not "no-referrer": with that policy browsers send `Origin: null` with these
    # pages' own forms. "same-origin" still gives other sites no referrer at all.
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Signer:
    """Signed (not encrypted) cookie values that expire."""

    def __init__(self, secret: str, purpose: str) -> None:
        self._key = hashlib.sha256(f"hydros-mcp/{purpose}/v1\0{secret}".encode()).digest()

    def _mac(self, body: str) -> str:
        return _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())

    def dumps(self, payload: dict[str, Any], seconds: int) -> str:
        body = _b64(json.dumps({**payload, "exp": int(time.time()) + seconds}, separators=(",", ":")).encode())
        return f"{body}.{self._mac(body)}"

    def loads(self, value: str | None) -> dict[str, Any] | None:
        if not value or "." not in value:
            return None
        body, mac = value.rsplit(".", 1)
        if not hmac.compare_digest(mac, self._mac(body)):
            return None
        try:
            payload = json.loads(_unb64(body))
        except ValueError:
            return None
        if not isinstance(payload, dict) or int(payload.get("exp", 0)) < time.time():
            return None
        return payload

    def token(self, *parts: str) -> str:
        return self._mac("\0".join(parts))


def render(body: str, status: int = 200, title: str = "HYDROS connector") -> HTMLResponse:
    doc = (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title>{HEAD_LINKS}<style>"
        "body{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem}"
        "input[type=password],input[type=email],input[type=text]{width:100%;padding:.5rem;font:inherit;box-sizing:border-box}"
        "button,.btn{font:inherit;padding:.45rem 1rem;margin:.25rem 0;cursor:pointer}"
        ".note{color:#555;font-size:.9rem}.err{color:#a00}.ok{color:#060}"
        "form{margin:1rem 0}form.inline{display:inline;margin:0}"
        "table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.4rem .3rem;"
        "border-bottom:1px solid #ddd;vertical-align:top}h2{margin-top:2rem}"
        ".brand{display:flex;align-items:center;gap:.75rem}.brand img{flex:none}"
        ".brand h1{margin:.5rem 0}"
        ".steps>li{margin-bottom:1.75rem}.steps>li::marker{font-weight:700}"
        ".shot{margin:.5rem 0 1.25rem;max-width:22.5rem}"
        ".shot>img,.sketch{display:block;max-width:100%;border:1px solid #ccc;border-radius:.5rem;"
        "box-shadow:0 1px 5px rgba(0,0,0,.15)}.shot>img{height:auto}"
        ".sketch{box-sizing:border-box;padding:.75rem 1rem 1rem;background:#fff;font-size:.9rem}"
        ".sketch span{display:block}.sketch .line{margin:.5rem 0 .2rem}"
        ".sketch .head{display:flex;align-items:center;gap:.5rem;font-weight:700;font-size:1.05rem;"
        "margin-bottom:.6rem}.sketch .link{color:#00e;text-decoration:underline;width:fit-content;padding:.1rem .25rem}"
        ".sketch .box{border:1px solid #777;border-radius:.2rem;padding:.4rem .5rem;margin-bottom:.6rem}"
        ".sketch .mono{font-family:ui-monospace,monospace;font-size:.8rem;overflow-wrap:anywhere}"
        ".sketch .press{width:fit-content;border:1px solid #777;border-radius:.3rem;background:#efefef;"
        "padding:.35rem .9rem;margin-top:.7rem}"
        ".sketch .mark{outline:3px solid #e63c14;outline-offset:3px;border-radius:.3rem}"
        ".sketch .bubble{width:fit-content;max-width:85%;padding:.5rem .8rem;border-radius:1rem;"
        "background:#eef3f8;margin:.4rem 0}.sketch .bubble.me{background:#e9e9e9;margin-left:auto}"
        "</style></head><body>"
        f"<header class=brand>{HEADER_IMG}<h1>{html.escape(title)}</h1></header>{body}</body></html>"
    )
    return HTMLResponse(doc, status_code=status, headers=_HEADERS)


def origin_ok(request: Request, origin: str) -> bool:
    """False only when the browser names another site as the place a form came from.

    A missing Origin header, or `null` (what a browser sends when a referrer policy
    or a privacy setting hides it), says nothing either way, so it is not refused
    here. The form's token and the SameSite session cookie must still match.
    """
    sent = request.headers.get("origin")
    return not sent or sent == "null" or sent == origin


async def read_form(request: Request) -> dict[str, str] | None:
    """A small form's fields, or None when the post is bigger than any of these forms.

    The size is checked before and while reading, so an oversized post (these
    routes can be reached without signing in) is dropped after a few kilobytes
    instead of being held in memory whole."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY:
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return None
    parsed = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
    return {k: v[0] for k, v in parsed.items()}


def admin_signer(secret: str) -> Signer:
    return Signer(secret, "admin-session")


class SignIn:
    """The setup page's Google sign-in, for another page to use.

    `start(target, extra)` sends the browser to Google; when it comes back to
    /setup/callback, the handler filed under `after[target]` gets
    `(verified, email, state)`: whether Google vouched for the address (right
    issuer and audience, not expired, address verified), the address in lower
    case ("" when the sign-in didn't complete), and what `start` put in the
    state. The handler decides what the person may do; no session is set here."""

    def __init__(self, start: Callable[..., Response]) -> None:
        self.start = start
        self.after: dict[str, Callable[[bool, str, dict[str, Any]], Awaitable[Response]]] = {}


def _decode_id_token(id_token: str) -> dict[str, Any]:
    # The token comes straight from Google's token endpoint over TLS, so per
    # OpenID Connect Core 3.1.3.7 its claims can be read without checking the
    # signature. The issuer, audience and expiry are still checked.
    try:
        return json.loads(_unb64(id_token.split(".")[1]))
    except (IndexError, ValueError) as exc:
        raise ValueError("unreadable id_token") from exc


# What to tell people about a key's access, by whether this server offers write tools.
_ACCESS_NOTE = {
    False: "<b>Read only</b> is all this server uses: it can't change anything on a controller.",
    True: (
        "<b>Read only</b> is the safe choice: your assistant can then look but never change anything. "
        "Pick write access only if you want your assistant to be able to override outputs, send "
        "commands and switch modes on your controller when you ask; HYDROS applies an override "
        "without the controller's usual safety checks, and it stays until it's cleared. "
        "A key's access can't be changed later, only replaced by a new key. The access you pick "
        "for the key is the whole choice: this server has no second switch."
    ),
}

# What the page says about a saved key's access, by what HYDROS has shown so far.
_ACCESS_SEEN = {
    "write": (
        "<p><b>This key can make changes.</b> HYDROS accepted a change from it, so when you ask, "
        "your assistant can override outputs, send commands and switch modes on this controller. To go "
        "back to reading only, replace it with a Read only key and revoke this one in the HYDROS app.</p>"
    ),
    "read": (
        "<p><b>This key is read only.</b> HYDROS refused a change from it, so your assistant can only read "
        "this controller. To let your assistant change things, make a key with write access in the HYDROS "
        "app and save it here in place of this one.</p>"
    ),
    None: (
        "<p><b>Read only or write: the key decides.</b> If you made it as Read only, your assistant can only "
        "look. If you made it with write access, your assistant can change things on this controller when "
        "you ask. HYDROS doesn't tell this server which kind a key is until a change is asked for, "
        "so this page shows it after the first time you ask your assistant to change something.</p>"
    ),
}


def add_setup_routes(mcp, tenants: Tenants, access: AccessList,
                     transport: httpx.AsyncBaseTransport | None = None) -> SignIn:
    settings = tenants.settings
    base_url = (settings.base_url or "").rstrip("/")
    origin = "{0.scheme}://{0.netloc}".format(urlparse(base_url))
    redirect_uri = f"{base_url}/setup/callback"
    sessions = Signer(settings.server_secret or "", "setup-session")
    states = Signer(settings.server_secret or "", "setup-state")
    admins = admin_signer(settings.server_secret or "")
    page = render

    async def current_user(request: Request) -> dict[str, Any] | None:
        session = sessions.loads(request.cookies.get(SESSION_COOKIE))
        if not session or not await access.is_allowed(str(session.get("email", ""))):
            return None
        return session

    def csrf_ok(request: Request, session: dict[str, Any], form: dict[str, str]) -> bool:
        if not origin_ok(request, origin):
            return False
        expected = sessions.token("csrf", session["sid"])
        return hmac.compare_digest(form.get("csrf", ""), expected)

    def setup_redirect(**query: str) -> RedirectResponse:
        target = "/setup" + (f"?{urlencode(query)}" if query else "")
        return RedirectResponse(target, status_code=303, headers=_HEADERS)

    @mcp.custom_route("/setup", methods=["GET"])
    async def setup_home(request: Request) -> Response:
        user = await current_user(request)
        if user is None:
            return page(
                "<p>Sign in with a Google account that is allowed on this server, then paste a "
                "device key from the HYDROS app. Everyone, the server's owner included, saves "
                "their own key here.</p>"
                "<p><a class=btn href='/setup/login'>Sign in with Google</a></p>"
                "<p class=note>Not on the list yet? <a href='/request'>Ask for access</a>.</p>"
            )
        email = str(user["email"])
        csrf = sessions.token("csrf", user["sid"])
        saved = await tenants.keys.get(email) if tenants.keys else None
        msg = request.query_params.get("msg", "")
        notes = {
            "saved": "<p class=ok>Saved. Your assistant now reads this controller for your account.</p>",
            "deleted": "<p class=ok>Your device key is deleted from this server.</p>",
        }
        can_write = bool(settings.write_tools)
        parts = [f"<p>Signed in as <b>{html.escape(email)}</b>.</p>", notes.get(msg, "")]
        if saved:
            when = datetime.fromtimestamp(int(saved.get("savedAt", 0)), timezone.utc).strftime("%Y-%m-%d")
            name = html.escape(str(saved.get("deviceName") or "your controller"))
            parts.append(f"<p>A device key is saved for <b>{name}</b> (since {when}). "
                         "It isn't shown here, by design.</p>")
            if can_write:
                parts.append(_ACCESS_SEEN[known_access(saved)])
        else:
            parts.append("<p>No device key is saved for your account yet.</p>")
        parts.append(
            "<form method=post action='/setup/key'>"
            f"<input type=hidden name=csrf value='{csrf}'>"
            f"<label for=k>{'Replace with a new' if saved else 'Your'} device key</label><br>"
            "<input id=k type=password name=device_key autocomplete=off required minlength=8 maxlength=512>"
            "<p class=note>In the HYDROS app: the menu at the top right, Device Properties, Manage "
            "Device Keys at the bottom, "
            "tap + to add a key, pick this server's provider, and choose its access. "
            + _ACCESS_NOTE[bool(settings.write_tools)] +
            " The key is checked with one read, then stored encrypted.</p>"
            "<button type=submit>Save key</button></form>"
        )
        if saved:
            parts.append(
                "<form method=post action='/setup/key/delete'>"
                f"<input type=hidden name=csrf value='{csrf}'>"
                "<button type=submit>Delete my key from this server</button>"
                "<p class=note>To cut off access completely, also revoke the key in the HYDROS app.</p></form>"
            )
        parts.append(
            "<form method=post action='/setup/logout'>"
            f"<input type=hidden name=csrf value='{csrf}'><button type=submit>Sign out</button></form>"
        )
        return page("".join(parts))

    def start_login(target: str, extra: dict[str, Any] | None = None, status: int = 302) -> Response:
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        query = urlencode({
            "client_id": settings.google_client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        })
        resp = RedirectResponse(f"{GOOGLE_AUTH_URL}?{query}", status_code=status, headers=_HEADERS)
        resp.set_cookie(STATE_COOKIE, states.dumps({**(extra or {}), "s": state, "v": verifier, "n": target},
                                                   STATE_SECONDS),
                        max_age=STATE_SECONDS, path="/setup", secure=True, httponly=True, samesite="lax")
        return resp

    signin = SignIn(start_login)

    @mcp.custom_route("/setup/login", methods=["GET"])
    async def setup_login(_: Request) -> Response:
        return start_login("setup")

    @mcp.custom_route("/admin/login", methods=["GET"])
    async def admin_login(_: Request) -> Response:
        return start_login("admin")

    @mcp.custom_route("/setup/callback", methods=["GET"])
    async def setup_callback(request: Request) -> Response:
        saved_state = states.loads(request.cookies.get(STATE_COOKIE))
        state = request.query_params.get("state", "")
        code = request.query_params.get("code", "")
        if not saved_state or not code or not hmac.compare_digest(state, str(saved_state.get("s", ""))):
            return page("<p class=err>That sign-in link expired or didn't match. "
                        "<a href='/setup/login'>Try again</a>.</p>", 400)
        other = signin.after.get(str(saved_state.get("n", "")))
        try:
            async with httpx.AsyncClient(timeout=15, transport=transport, follow_redirects=False) as http:
                resp = await http.post(GOOGLE_TOKEN_URL, data={
                    "code": code,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": saved_state["v"],
                })
            if resp.status_code != 200:
                raise ValueError(f"token endpoint returned {resp.status_code}")
            claims = _decode_id_token(str(resp.json().get("id_token", "")))
        except (httpx.RequestError, ValueError) as exc:
            log.warning("Setup sign-in failed: %s", type(exc).__name__)
            if other is not None:
                resp = await other(False, "", saved_state)
                resp.delete_cookie(STATE_COOKIE, path="/setup")
                return resp
            return page("<p class=err>Google sign-in didn't complete. "
                        "<a href='/setup/login'>Try again</a>.</p>", 400)
        email = str(claims.get("email") or "").lower()
        good = (
            claims.get("iss") in GOOGLE_ISSUERS
            and claims.get("aud") == settings.google_client_id
            and int(claims.get("exp", 0)) > time.time()
            and claims.get("email_verified") in (True, "true")
        )
        if other is not None:
            # Another page's sign-in (the request page): it decides what happens next.
            resp = await other(bool(good and email), email if good else "", saved_state)
            resp.delete_cookie(STATE_COOKIE, path="/setup")
            return resp
        to_admin = saved_state.get("n") == "admin"
        if to_admin:
            if not good or not access.is_admin(email):
                log.warning("Admin page refused an account that is not an admin")
                resp = page("<p class=err>This Google account isn't an admin of this server.</p>", 403)
                resp.delete_cookie(STATE_COOKIE, path="/setup")
                return resp
            resp = RedirectResponse("/admin", status_code=303, headers=_HEADERS)
            resp.set_cookie(ADMIN_COOKIE, admins.dumps({"email": email, "sid": secrets.token_urlsafe(16)},
                                                       ADMIN_SECONDS),
                            max_age=ADMIN_SECONDS, path="/admin", secure=True, httponly=True, samesite="lax")
            resp.delete_cookie(STATE_COOKIE, path="/setup")
            log.info("An admin signed in to the admin page")
            return resp
        if not good or not await access.is_allowed(email):
            log.warning("Setup page refused an account that is not on the allow-list")
            resp = page("<p class=err>This Google account isn't on this server's list. "
                        "<a href='/request'>Ask for access</a>, or ask the server's owner to add it.</p>", 403)
            resp.delete_cookie(STATE_COOKIE, path="/setup")
            return resp
        resp = setup_redirect()
        resp.set_cookie(SESSION_COOKIE, sessions.dumps({"email": email, "sid": secrets.token_urlsafe(16)},
                                                       SESSION_SECONDS),
                        max_age=SESSION_SECONDS, path="/setup", secure=True, httponly=True, samesite="lax")
        resp.delete_cookie(STATE_COOKIE, path="/setup")
        return resp

    @mcp.custom_route("/setup/key", methods=["POST"])
    async def setup_save_key(request: Request) -> Response:
        user = await current_user(request)
        form = await read_form(request)
        if user is None or form is None or not csrf_ok(request, user, form):
            return page("<p class=err>Your session expired. <a href='/setup'>Start again</a>.</p>", 403)
        device_key = form.get("device_key", "").strip()
        problem = check_device_key_format(device_key)
        if problem is None:
            try:
                name = await tenants.check_key(device_key)
                # HYDROS answered for this key, so CoralVue counts it this quarter.
                await tenants.usage.checked(str(user["email"]), device_key)
            except HydrosError as exc:
                problem = (
                    "HYDROS didn't accept that key with this server's provider. Check that you picked "
                    "this server's provider when you made the key, and that it wasn't revoked."
                    if exc.status in (401, 403) else
                    "Couldn't check the key with HYDROS just now. Try again in a minute."
                )
        if problem is None and not await tenants.room_for_new_key(str(user["email"]), access):
            problem = (
                f"This server has reached its limit of {settings.max_device_keys} saved device keys, "
                "so it can't take a new one. Ask the server's owner."
            )
        if problem:
            return page(f"<p class=err>{html.escape(problem)}</p><p><a href='/setup'>Back</a></p>", 400)
        await tenants.usage.keep(str(user["email"]), await tenants.keys.get(str(user["email"])))
        await tenants.keys.put(str(user["email"]), device_key, name)
        log.info("A user saved a device key")
        return setup_redirect(msg="saved")

    @mcp.custom_route("/setup/key/delete", methods=["POST"])
    async def setup_delete_key(request: Request) -> Response:
        user = await current_user(request)
        form = await read_form(request)
        if user is None or form is None or not csrf_ok(request, user, form):
            return page("<p class=err>Your session expired. <a href='/setup'>Start again</a>.</p>", 403)
        await tenants.usage.keep(str(user["email"]), await tenants.keys.get(str(user["email"])))
        await tenants.keys.delete(str(user["email"]))
        log.info("A user deleted their device key")
        return setup_redirect(msg="deleted")

    @mcp.custom_route("/setup/logout", methods=["POST"])
    async def setup_logout(request: Request) -> Response:
        user = await current_user(request)
        form = await read_form(request)
        if user is None or form is None or not csrf_ok(request, user, form):
            return setup_redirect()
        resp = setup_redirect()
        resp.delete_cookie(SESSION_COOKIE, path="/setup")
        return resp

    return signin
