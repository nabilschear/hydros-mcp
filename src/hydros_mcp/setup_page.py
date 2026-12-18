"""The browser sign-in and the pieces every page shares.

The pages sign in with Google (OAuth code flow with PKCE) using the same
Google OAuth client as the connector. It needs one more redirect URI on that
client: {BASE_URL}/setup/callback. The app page (app_page.py, at /), the
request sign-in (request_page.py) and the admin page all sign in through that
callback, so they need no other URI.

Also here: `render` (the one look of every page), signed cookies (`Signer`),
`read_form` (small forms read with a cap) and `origin_ok`.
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
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urlencode, urlparse

import httpx2 as httpx
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from .access import AccessList, clean_zone
from .brand import HEAD_LINKS, HEADER_IMG, PNG_PATH
from .idle_keys import day_text
from .tenants import Tenants

log = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}

SESSION_COOKIE = "hydros_session"
OLD_SESSION_COOKIE = "hydros_setup"  # the setup page's own cookie before the app page; deleted when seen
STATE_COOKIE = "hydros_setup_state"
OLD_ADMIN_COOKIE = "hydros_admin"  # the admin page's one-hour cookie before it shared the sign-in; deleted when seen
SESSION_SECONDS = 30 * 86400
STATE_SECONDS = 600
MAX_BODY = 4096
# The My setup tab's address. A bare / opens the Admin tab for an admin; this keeps them on their own setup.
SETUP_VIEW = "view=setup"

_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src 'self'; "
                               "form-action 'self' "
                               "https://accounts.google.com; frame-ancestors 'none'; base-uri 'none'",
    "X-Frame-Options": "DENY",
    # Not "no-referrer": with that policy browsers send `Origin: null` with these
    # pages' own forms. "same-origin" still gives other sites no referrer at all.
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    # Browsers ignore this on plain http (a local run), so it only ever applies
    # to the https site. No includeSubDomains: the server may share a domain.
    "Strict-Transport-Security": "max-age=31536000",
}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def same(a: str, b: str) -> bool:
    """Whether two strings are equal, compared in constant time.

    As bytes: the standard comparison raises on a str with a character outside
    ASCII, and these values come from cookies, forms and the address."""
    return hmac.compare_digest(a.encode("utf-8", "surrogatepass"), b.encode("utf-8", "surrogatepass"))


def small_number(text: str, most: int = 99) -> int | None:
    """A page number from the address (1 to `most`), or None. ASCII digits only:
    `str.isdigit` also says yes to characters like "²" that `int` can't read."""
    if text.isascii() and text.isdigit() and len(text) <= 3 and 0 < int(text) <= most:
        return int(text)
    return None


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
        if not same(mac, self._mac(body)):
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


# One stylesheet for every page. Colours are variables so the pages follow the
# reader's light or dark setting; the guide's sketches keep their own light look
# because they stand for a screen. No fonts, scripts or anything else from
# another site.
STYLE = (
    ":root{color-scheme:light dark;--bg:#f6f8fa;--card:#fff;--text:#1c2733;--muted:#5d6b78;"
    "--line:#dfe5ea;--accent:#0a6c88;--on-accent:#fff;--soft:#e4f2f6;--bad:#b42318;--bad-soft:#fdeceb;"
    "--good:#13703d;--good-soft:#e5f4ea}"
    "@media (prefers-color-scheme:dark){:root{--bg:#0f1519;--card:#172027;--text:#e3e9ee;"
    "--muted:#9aa8b4;--line:#2a3640;--accent:#56bcd9;--on-accent:#04202a;--soft:#15313b;"
    "--bad:#ff8f86;--bad-soft:#3a1e1c;--good:#7dd99c;--good-soft:#15301f}}"
    "body{font:16px/1.55 system-ui,-apple-system,'Segoe UI',sans-serif;max-width:40rem;margin:0 auto;"
    "padding:1.25rem 1rem 3rem;background:var(--bg);color:var(--text)}"
    "body.wide{max-width:60rem}a{color:var(--accent)}"
    "h1{font-size:1.55rem;line-height:1.2}h2{font-size:1.2rem;margin:2rem 0 .5rem}h3{font-size:1rem;margin:1.5rem 0 .4rem}"
    "input[type=password],input[type=email],input[type=text]{width:100%;padding:.55rem .7rem;font:inherit;"
    "box-sizing:border-box;border:1px solid var(--line);border-radius:.5rem;background:var(--card);color:var(--text)}"
    "button,.btn{font:inherit;font-weight:600;line-height:1.3;padding:.5rem 1.1rem;margin:.25rem 0;cursor:pointer;"
    "border:1px solid var(--accent);border-radius:.5rem;background:var(--accent);color:var(--on-accent);"
    "display:inline-block;text-decoration:none}"
    "button:hover,.btn:hover{filter:brightness(1.1)}"
    ":focus-visible{outline:2px solid var(--accent);outline-offset:2px}"
    "button.plain{background:transparent;color:var(--accent)}"
    "button.danger,.btn.danger{background:transparent;color:var(--bad);border-color:var(--bad)}"
    "button.small,.btn.small{font-size:.85rem;padding:.3rem .75rem;margin:0}"
    "div.summary{margin:1rem 0;padding:.75rem 1rem;border-radius:.5rem;background:var(--soft)}"
    "div.summary ul{margin:.4rem 0 0;padding-left:1.2rem}"
    ".confirm{margin:.75rem 0;padding:.75rem 1rem;border:1px solid var(--bad);border-radius:.5rem;"
    "background:var(--bad-soft)}.confirm p{margin:0 0 .6rem}"
    ".note{color:var(--muted);font-size:.9rem}.err{color:var(--bad)}.ok{color:var(--good)}"
    "p.ok,p.err{padding:.6rem .9rem;border-radius:.5rem;background:var(--good-soft)}p.err{background:var(--bad-soft)}"
    "form{margin:1rem 0}form.inline{display:inline;margin:0}"
    "table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.55rem .4rem;"
    "border-bottom:1px solid var(--line);vertical-align:top}"
    "th{font-size:.75rem;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}"
    "code{font:.85em ui-monospace,SFMono-Regular,Menlo,monospace}"
    ".brand{display:flex;align-items:center;gap:.75rem}.brand img{flex:none;display:block}.brand h1{margin:.5rem 0}"
    ".skip{position:absolute;left:-999px;top:.5rem}.skip:focus{left:.5rem;background:#fff;color:#000;"
    "padding:.4rem .7rem;border-radius:.3rem;z-index:9}"
    ".card{background:var(--card);border:1px solid var(--line);border-radius:.8rem;padding:.1rem 1.25rem 1rem;"
    "margin:1rem 0;box-shadow:0 1px 3px rgba(0,0,0,.05)}.card>h2:first-child{margin-top:1rem}"
    ".bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.25rem 1rem}"
    ".bar p{margin:.5rem 0}"
    ".tabs{display:flex;gap:.25rem;border-bottom:1px solid var(--line);margin:.5rem 0 1rem}"
    ".tabs a{padding:.55rem .9rem;text-decoration:none;font-weight:600;color:var(--muted);"
    "border-bottom:2px solid transparent;margin-bottom:-1px}"
    ".tabs a:hover{color:var(--text)}.tabs a[aria-current]{color:var(--accent);border-bottom-color:var(--accent)}"
    ".stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(13rem,1fr));gap:.75rem;margin:1rem 0}"
    ".stat{background:var(--soft);border-radius:.6rem;padding:.7rem 1rem;font-size:.85rem;color:var(--muted)}"
    ".stat b{display:block;font-size:1.5rem;line-height:1.3;color:var(--text)}"
    ".stat.bad,.stat.bad b{background:var(--bad-soft);color:var(--bad)}.stat .note{display:block}"
    ".pill{display:inline-block;font-size:.75rem;font-weight:600;line-height:1.5;padding:0 .55rem;"
    "border-radius:1rem;background:var(--soft);color:var(--accent);white-space:nowrap}"
    ".pill.bad{background:var(--bad-soft);color:var(--bad)}.pill.good{background:var(--good-soft);color:var(--good)}"
    ".actions{display:flex;flex-wrap:wrap;gap:.4rem;justify-content:flex-end}"
    ".add{display:flex;gap:.5rem;align-items:center}.add input{flex:1}.add button{margin:0}"
    "details{margin:.75rem 0}summary{cursor:pointer;color:var(--accent);font-weight:600}"
    "@media (max-width:40rem){.rows tr:has(th){display:none}.rows tr{display:block;padding:.6rem 0;"
    "border-bottom:1px solid var(--line)}.rows td{display:block;border:0;padding:.15rem 0}"
    ".rows td[data-label]::before{content:attr(data-label);display:block;font-size:.72rem;font-weight:600;"
    "text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}.actions{justify-content:flex-start;"
    "padding-top:.3rem}}"
    # The app page (app_page.py): the step row and step cards.
    ".center{text-align:center}.lead{font-size:1.45rem;font-weight:700;text-align:center;margin:1rem 0 .25rem}h2.lead{margin:1.75rem 0 .75rem}"
    ".me{display:flex;justify-content:flex-end;align-items:center;gap:.5rem;font-size:.85rem;color:var(--muted);"
    "overflow-wrap:anywhere}"
    ".stepper{display:flex;list-style:none;padding:0;margin:1rem 0;counter-reset:none}"
    ".stepper li{flex:1;position:relative;text-align:center;font-size:.78rem;color:var(--muted)}"
    ".stepper li::before{content:'';position:absolute;top:1rem;left:-50%;width:100%;height:2px;"
    "background:var(--line);z-index:0}.stepper li:first-child::before{display:none}"
    ".stepper li.done::before,.stepper li.now::before{background:var(--accent)}"
    ".stepper a{color:inherit;text-decoration:none;display:block}"
    ".stepper .dot{position:relative;z-index:1;display:flex;align-items:center;justify-content:center;"
    "width:2rem;height:2rem;margin:0 auto .3rem;border-radius:50%;background:var(--card);"
    "border:2px solid var(--line);font-weight:700;color:var(--muted)}"
    ".stepper .done .dot{background:var(--accent);border-color:var(--accent);color:var(--on-accent)}"
    ".stepper .now .dot{border-color:var(--accent);color:var(--accent);box-shadow:0 0 0 4px var(--soft)}"
    ".stepper .now{color:var(--text);font-weight:600}"
    ".step .hero{text-align:center;margin:1.25rem 0 .5rem}.step .hero h2{margin:.4rem 0 0}"
    ".big{color:var(--accent);background:var(--soft);border-radius:50%;padding:.6rem;box-sizing:content-box}"
    ".step.bad .big{color:var(--bad);background:var(--bad-soft)}.step.good .big{color:var(--good);background:var(--good-soft)}"
    ".ic{vertical-align:middle;flex:none}"
    ".welcome{text-align:left}.tiles{list-style:none;padding:0;display:grid;gap:.75rem;"
    "grid-template-columns:repeat(auto-fit,minmax(10rem,1fr));margin:1.25rem 0}"
    ".tiles li{background:var(--soft);border-radius:.8rem;padding:.9rem;display:flex;flex-direction:column;"
    "gap:.3rem;font-size:.85rem;color:var(--muted)}.tiles b{color:var(--text);font-size:.95rem}"
    ".tiles .big{background:var(--card);align-self:flex-start;padding:.45rem}"
    ".go{text-align:center}button.wide{width:100%;max-width:22rem;padding:.8rem 1rem;font-size:1.05rem}"
    ".mini{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:.5rem;justify-content:space-between}"
    ".mini li{flex:1;min-width:5rem;display:flex;flex-direction:column;align-items:center;gap:.3rem;"
    "font-size:.82rem;color:var(--muted);text-align:center;position:relative}.mini .ic{color:var(--accent)}"
    ".arr{fill:var(--accent);flex:none}"
    ".mini .arr{position:absolute;left:-.25rem;top:-3px;transform:translateX(-50%);width:28px;height:28px}"
    ".next,.tip{display:flex;gap:.6rem;align-items:center;background:var(--soft);border-radius:.6rem;"
    "padding:.6rem .8rem;font-size:.9rem;margin:1rem 0}.next .ic,.tip .ic{color:var(--accent)}"
    # The device key wizard: one screen at a time, with Back and Next.
    ".kw{background:var(--soft);border-radius:.8rem;padding:.9rem;margin:1rem 0}"
    ".kw-count{margin:0;text-align:center;font-size:.8rem;font-weight:600;color:var(--muted)}"
    ".dots{display:flex;justify-content:center;gap:.4rem;margin:.4rem 0 .8rem}"
    ".dots span{width:.5rem;height:.5rem;border-radius:50%;background:var(--line)}.dots .on{background:var(--accent)}"
    ".slide{display:flex;flex-direction:column;gap:.6rem;align-items:center}"
    ".slide p{margin:0;font-size:1rem;text-align:center}"
    ".slide img{width:100%;max-width:22.5rem;height:auto;border-radius:.5rem;border:1px solid var(--line);"
    "background:#fff}"
    ".kw-nav{display:flex;justify-content:space-between;gap:.5rem;margin-top:.9rem}.step .kw-nav .btn{margin:0}"
    ".kw .choice,.kw .keybox{margin-top:.75rem}.kw .keybox{background:var(--card)}"
    "a.btn.plain{background:var(--card);color:var(--accent);border:1px solid var(--line)}"
    # The connect step's picker and the home page's "safe and private" card.
    ".picker{list-style:none;padding:0;display:grid;gap:.5rem;grid-template-columns:repeat(auto-fit,minmax(8.5rem,1fr));"
    "margin:.75rem 0}"
    ".picker a{display:flex;align-items:center;gap:.6rem;padding:.65rem .75rem;border:1px solid var(--line);"
    "border-radius:.8rem;text-decoration:none;color:var(--text);font-weight:600;font-size:.92rem;"
    "background:var(--card)}"
    ".picker a[aria-current]{border-color:var(--accent);background:var(--soft);box-shadow:0 0 0 2px var(--accent) inset}"
    ".mono-badge{flex:none;width:1.9rem;height:1.9rem;border-radius:50%;display:inline-flex;align-items:center;"
    "justify-content:center;background:var(--soft);color:var(--accent);font-weight:700}"
    ".picker a[aria-current] .mono-badge{background:var(--accent);color:var(--on-accent)}"
    ".logo{flex:none;width:1.9rem;height:1.9rem;display:inline-flex}.logo svg{width:100%;height:100%}"
    # A maker's own mark never sits on a colored background, so its tile keeps the card's.
    ".picker a.has-logo[aria-current]{background:var(--card)}"
    ".how{border-top:1px solid var(--line);margin-top:1rem;padding-top:.25rem}"
    ".short{padding-left:1.4rem;margin:.75rem 0}.short li{margin:.5rem 0}"
    ".screens summary{font-size:.9rem}.screens .kw{margin-top:.6rem}"
    ".sketch .crumbs{display:flex;flex-wrap:wrap;align-items:center;gap:.3rem;margin-bottom:.7rem}"
    ".sketch .crumbs span{display:inline-block}.sketch .crumb{background:#eef3f8;border-radius:1rem;"
    "padding:.2rem .6rem;font-weight:600;font-size:.85rem}.sketch .arrow{color:#777}"
    ".copy{margin:0 0 0 .5rem;vertical-align:middle}.address .copy{margin-top:.4rem}"
    ".chips li{display:flex;align-items:center;justify-content:space-between;gap:.5rem}"
    ".sketch .row-name{font-weight:600;margin-bottom:.3rem}.sketch .pickrow{margin-top:.4rem}"
    ".sketch .pickrow span{display:inline-block}"
    ".safe{list-style:none;padding:0;display:flex;flex-direction:column;gap:.6rem;margin:.75rem 0}"
    ".safe li{display:flex;gap:.6rem;align-items:flex-start;font-size:.88rem;color:var(--muted)}"
    ".safe .ic{color:var(--accent);margin-top:.1rem}.safe b{color:var(--text)}"
    ".choice{display:grid;grid-template-columns:1fr 1fr;gap:.6rem;margin:1rem 0}"
    ".choice div{border:1px solid var(--line);border-radius:.8rem;padding:.75rem;display:flex;"
    "flex-direction:column;gap:.25rem;font-size:.85rem;color:var(--muted)}.choice b{color:var(--text)}"
    ".choice .big{padding:.4rem;align-self:flex-start}"
    ".keybox{background:var(--soft);border-radius:.8rem;padding:.9rem}.keybox label{font-weight:600}"
    ".keybox .add{margin-top:.4rem}.keybox .note{margin:.4rem 0 0}"
    ".saved{display:flex;align-items:center;gap:.75rem;flex-wrap:wrap;background:var(--good-soft);"
    "border-radius:.8rem;padding:.75rem 1rem;margin:1rem 0}.saved>.ic{color:var(--good)}"
    ".saved>span{flex:1;display:flex;flex-direction:column}.saved .pill{align-self:flex-start}"
    ".keyline{display:flex;align-items:center;gap:.5rem;flex-wrap:wrap;margin:0 0 .75rem;font-size:.9rem}"
    ".keyline>.ic{color:var(--good)}.keyline>span{flex:1}"
    ".address{text-align:center;margin:1rem 0}.address code{display:inline-block;font-size:.95rem;"
    "background:var(--soft);border:1px dashed var(--accent);border-radius:.5rem;padding:.6rem .8rem;"
    "user-select:all;overflow-wrap:anywhere;max-width:100%;box-sizing:border-box}"
    ".mini-steps{padding-left:1.25rem;font-size:.92rem}.mini-steps li{margin:.3rem 0}"
    ".chips{list-style:none;padding:0;display:flex;flex-direction:column;gap:.5rem}"
    ".chips li{background:var(--soft);border-radius:1rem;padding:.55rem .9rem;font-size:.9rem}"
    ".step .btn .ic{margin-left:.3rem}.step .btn{margin-top:.5rem}"
    "table.where th{font-size:.85rem;text-transform:none;letter-spacing:0;color:var(--text);width:35%}"
    ".help{margin:1.5rem 0}"
    ".start{display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:.5rem .75rem;"
    "margin:1.75rem 0 1rem}.start b{display:inline-flex;align-items:center;gap:.5rem;font-size:1.3rem}"
    ".start .gsi{margin:0;height:52px;padding:0 16px;gap:13px;border-radius:26px;"
    "font-size:18px;line-height:26px}.start .gsi svg{width:26px;height:26px}"
    ""
    # The security page's picture: boxes joined by labelled hops.
    ".flow{display:flex;flex-direction:column;max-width:24rem;margin:1rem auto}"
    ".flow .box{background:var(--card);border:1px solid var(--line);border-radius:.8rem;padding:.7rem .9rem;"
    "text-align:center}.flow .box b{display:block}.flow .box>span{display:block;font-size:.85rem;color:var(--muted)}"
    ".flow .us{border:2px solid var(--accent);background:var(--soft)}"
    ".flow ul{list-style:none;padding:0;margin:.6rem 0 0;display:grid;gap:.45rem;font-size:.88rem}"
    ".flow .hop{display:flex;align-items:center;justify-content:center;gap:.5rem;padding:.4rem .25rem;"
    "font-size:.82rem;color:var(--muted)}.flow .hop svg{flex:none}.flow .hop>svg{color:var(--accent)}"
    ".flow .pill svg{vertical-align:-1px}.flow .us .pill:not(.good){background:var(--card);color:var(--muted)}"
    ".foot{margin-top:2rem;padding-top:1rem;border-top:1px solid var(--line);text-align:center;font-size:.9rem}"
    ".foot nav{display:flex;flex-wrap:wrap;gap:.4rem 1.25rem;justify-content:center}.foot p{margin:.75rem 0 0}"
    # Google's sign-in button, to its branding guidelines: its own colours in light and dark,
    # 12px before the G, 10px after it, 12px after the words, medium 14/20 type.
    ".gsi{display:inline-flex;align-items:center;gap:10px;height:40px;box-sizing:border-box;padding:0 12px;"
    "margin:.25rem 0;border:1px solid #747775;border-radius:20px;background:#fff;color:#1f1f1f;"
    "font:500 14px/20px 'Google Sans',Roboto,Arial,sans-serif;letter-spacing:.25px;text-decoration:none;"
    "cursor:pointer;white-space:nowrap}.gsi svg{flex:none;display:block}"
    ".gsi:hover{filter:none;box-shadow:0 1px 2px rgba(60,64,67,.3),0 1px 3px 1px rgba(60,64,67,.15)}"
    "@media (prefers-color-scheme:dark){.gsi{background:#131314;border-color:#8e918f;color:#e3e3e3}}"
    "@media (max-width:30rem){.stepper .lbl{display:none}.stepper .now .lbl{display:block}.start{flex-direction:column}"
    ".mini{flex-wrap:nowrap;gap:.25rem}.mini li{min-width:0}.mini .arr{left:-.125rem;top:1px;width:20px;height:20px}.start .arr{transform:rotate(90deg)}"
    ".choice{grid-template-columns:1fr}table.where th,table.where td{display:block;width:auto;border:0;"
    "padding:.2rem 0}table.where tr{display:block;padding:.5rem 0;border-bottom:1px solid var(--line)}"
    ".mini .ic+span{font-size:.75rem}}"
    ".steps>li{margin-bottom:1.75rem}.steps>li::marker{font-weight:700}"
    ".shot{margin:.5rem 0 1.25rem;max-width:22.5rem}"
    ".shot>img,.sketch{display:block;max-width:100%;border:1px solid #ccc;border-radius:.5rem;"
    "box-shadow:0 1px 5px rgba(0,0,0,.15)}.shot>img{height:auto}"
    ".sketch{box-sizing:border-box;padding:.75rem 1rem 1rem;background:#fff;color:#1c2733;font-size:.9rem;"
    "color-scheme:light}"
    ".sketch span{display:block}.sketch .line{margin:.5rem 0 .2rem}.sketch .ok{color:#060}"
    ".sketch .head{display:flex;align-items:center;gap:.5rem;font-weight:700;font-size:1.05rem;"
    "margin-bottom:.6rem}.sketch .link{color:#00e;text-decoration:underline;width:fit-content;padding:.1rem .25rem}"
    ".sketch .box{border:1px solid #777;border-radius:.2rem;padding:.4rem .5rem;margin-bottom:.6rem}"
    ".sketch .mono{font-family:ui-monospace,monospace;font-size:.8rem;overflow-wrap:anywhere}"
    ".sketch .press{width:fit-content;border:1px solid #777;border-radius:.3rem;background:#efefef;"
    "padding:.35rem .9rem;margin-top:.7rem}"
    ".sketch .mark{outline:3px solid #e63c14;outline-offset:3px;border-radius:.3rem}"
    ".sketch .bubble{width:fit-content;max-width:85%;padding:.5rem .8rem;border-radius:1rem;"
    "background:#eef3f8;margin:.4rem 0}.sketch .bubble.me{background:#e9e9e9;margin-left:auto}"
)


# What a link preview, a search result and a phone's address bar show for every page.
DESCRIPTION = ("Ask your AI assistant about your CoralVue HYDROS reef tank: live readings, "
               "history and equipment run times.")
THEME_COLOR = "#0a6c88"


# The pages' one small script, served at /copy.js (the route is in app_page.py). Only the
# signed-in pages carry it. It makes no request of its own. It shows the Copy buttons and makes
# them work, rewrites every <time> element in the viewer's own time zone, and notes that
# zone's name in a cookie, which the app and admin pages read (`browser_zone`) so mails to
# the person can use it. Without the script the text is still there to select and the times
# stay as the server wrote them, in DISPLAY_TZ.
ZONE_COOKIE = "hydros_tz"
ZONE_COOKIE_SECONDS = 30 * 86400
COPY_SCRIPT_PATH = "/copy.js"
COPY_SCRIPT = (
    "document.querySelectorAll('button.copy[data-copy]').forEach(function(b){b.hidden=false;"
    "b.addEventListener('click',function(){navigator.clipboard.writeText(b.dataset.copy).then("
    "function(){b.textContent='Copied';setTimeout(function(){b.textContent='Copy'},1500)})})});"
    "document.querySelectorAll('time[datetime]').forEach(function(t){try{"
    "var d=new Date(t.getAttribute('datetime'));if(isNaN(d))return;"
    "var day=function(y){var o={month:'short',day:'numeric'};if(y)o.year='numeric';"
    "return d.toLocaleDateString('en-US',o)};"
    "var full=day(1)+' '+d.toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit'});"
    "var k=t.getAttribute('data-local');"
    "if(k)t.textContent=k=='full'?full:day(k=='dayyear');"
    "if(t.title)t.title=full}catch(e){}});"
    "try{var z=Intl.DateTimeFormat().resolvedOptions().timeZone;"
    "if(/^[A-Za-z0-9_+\\/-]{1,64}$/.test(z))"
    f"document.cookie='{ZONE_COOKIE}='+z+';path=/;max-age={ZONE_COOKIE_SECONDS};samesite=lax;secure'"
    "}catch(e){}"
)
SCRIPT_TAG = f"<script src='{COPY_SCRIPT_PATH}' defer></script>"


def browser_zone(request: Request) -> str | None:
    """The time zone name the pages' script left in its cookie, if it is a real one."""
    return clean_zone(request.cookies.get(ZONE_COOKIE))


def when_text(ts: float, tz: str = "UTC") -> str:
    """A date and time as people read it, like "Jan 16, 2027 4:05 PM", in the server's display time zone."""
    return f"{day_text(ts, tz, year=True)} {day_text(ts, tz, fmt='%-I:%M %p')}"


def local_time(ts: float | None, tz: str = "UTC", show: str = "full", tip: bool = False,
               text: str | None = None) -> str:
    """A time for a page: written in the server's display time zone, and marked so the
    pages' script shows it in the viewer's own zone instead.

    `show` is "full" (date and time), "day" or "dayyear"; `text` keeps words of its own
    (like "3 hours ago") in place of the time; `tip` puts the full date and time in the
    hover title. The page must carry `SCRIPT_TAG`, or the server's zone is what shows."""
    if not ts:
        return "never"
    stamp = datetime.fromtimestamp(int(ts), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    full = when_text(ts, tz)
    if text is None:
        text = full if show == "full" else day_text(ts, tz, year=show == "dayyear")
        mark = f" data-local={show}"
    else:
        mark = ""
    title = f" title='{html.escape(full, quote=True)}'" if tip else ""
    return f"<time datetime='{stamp}'{mark}{title}>{html.escape(text)}</time>"


# Google's "G", as Google publishes it for a sign-in button: its own four colours,
# never recoloured, resized out of shape or shown without the button around it.
GOOGLE_G = (
    "<svg width=20 height=20 viewBox='0 0 48 48' aria-hidden=true focusable=false>"
    "<path fill='#EA4335' d='M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 "
    "14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z'/>"
    "<path fill='#4285F4' d='M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 "
    "5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z'/>"
    "<path fill='#FBBC05' d='M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 "
    "16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z'/>"
    "<path fill='#34A853' d='M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 "
    "2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z'/>"
    "</svg>"
)
GOOGLE_SIGN_IN = "Sign in with Google"


def google_button(href: str | None = None) -> str:
    """Google's "Sign in with Google" button: a form's submit button, or a link when given an address.

    Only the look is Google's. The sign-in is still this server's own; no Google script is loaded."""
    inner = f"{GOOGLE_G}<span>{GOOGLE_SIGN_IN}</span>"
    if href:
        return f"<a class=gsi href='{html.escape(href, quote=True)}'>{inner}</a>"
    return f"<button type=submit class=gsi>{inner}</button>"


def render(body: str, status: int = 200, title: str = "Hydros MCP", wide: bool = False) -> HTMLResponse:
    doc = (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title>"
        f"<meta name=description content='{DESCRIPTION}'>"
        f"<meta name=theme-color content='{THEME_COLOR}'>"
        "<meta property=og:title content='Hydros MCP'>"
        f"<meta property=og:description content='{DESCRIPTION}'>"
        f"<meta property=og:image content='{PNG_PATH}'>"
        f"{HEAD_LINKS}<style>{STYLE}</style></head>"
        f"<body{' class=wide' if wide else ''}>"
        "<a class=skip href='#main'>Skip to content</a>"
        f"<header class=brand><a href='/' class=home aria-label='Hydros MCP home'>{HEADER_IMG}</a>"
        f"<h1>{html.escape(title)}</h1></header><main id=main>{body}</main></body></html>"
    )
    return HTMLResponse(doc, status_code=status, headers=_HEADERS)


def tabs(on: str) -> str:
    """The two tabs an admin sees: the app page (/) and the admin page. Nobody else sees them."""
    links = (("setup", f"/?{SETUP_VIEW}", "My setup"), ("admin", "/admin", "Admin"))
    return "<nav class=tabs>" + "".join(
        f"<a href='{href}'{' aria-current=page' if name == on else ''}>{label}</a>"
        for name, href, label in links) + "</nav>"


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
    if declared.isascii() and declared.isdigit() and int(declared) > MAX_BODY:
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return None
    parsed = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
    return {k: v[0] for k, v in parsed.items()}


class SignIn:
    """The one Google sign-in, and the session it leaves, for the pages to share.

    `start(target, extra)` sends the browser to Google; when it comes back to
    /setup/callback, the handler filed under `after[target]` gets
    `(verified, email, state)`: whether Google vouched for the address (right
    issuer and audience, not expired, address verified), the address in lower
    case ("" when the sign-in didn't complete), and what `start` put in the
    state. The handler decides what the person may do.

    A handler that lets someone in calls `remember(resp, email)`: a signed
    session cookie for the whole site that lasts SESSION_SECONDS, so the app
    page knows them when they come back. It says only who Google verified,
    never what they may do: every page checks the allow-list (and admin rights,
    from ADMIN_EMAILS) afresh on each request, so the Admin tab uses the same
    session and stops working for someone the moment they stop being an admin.
    """

    def __init__(self, start: Callable[..., Response], sessions: Signer, origin: str) -> None:
        self.start = start
        self.after: dict[str, Callable[[bool, str, dict[str, Any]], Awaitable[Response]]] = {}
        self._sessions = sessions
        self._origin = origin

    def session(self, request: Request) -> dict[str, Any] | None:
        """The signed-in person's session ({"email", "sid"}), or None."""
        session = self._sessions.loads(request.cookies.get(SESSION_COOKIE))
        if not session or not session.get("email") or not session.get("sid"):
            return None
        return session

    def remember(self, resp: Response, email: str) -> Response:
        resp.set_cookie(SESSION_COOKIE, self._sessions.dumps({"email": email, "sid": secrets.token_urlsafe(16)},
                                                             SESSION_SECONDS),
                        max_age=SESSION_SECONDS, path="/", secure=True, httponly=True, samesite="lax")
        resp.delete_cookie(OLD_SESSION_COOKIE, path="/setup")
        resp.delete_cookie(OLD_ADMIN_COOKIE, path="/admin")
        return resp

    def forget(self, resp: Response) -> Response:
        resp.delete_cookie(SESSION_COOKIE, path="/")
        resp.delete_cookie(OLD_SESSION_COOKIE, path="/setup")
        resp.delete_cookie(OLD_ADMIN_COOKIE, path="/admin")
        resp.delete_cookie(ZONE_COOKIE, path="/")
        return resp

    def csrf(self, session: dict[str, Any]) -> str:
        return self._sessions.token("csrf", str(session["sid"]))

    def csrf_ok(self, request: Request, session: dict[str, Any], form: dict[str, str]) -> bool:
        return origin_ok(request, self._origin) and same(form.get("csrf", ""), self.csrf(session))


def _decode_id_token(id_token: str) -> dict[str, Any]:
    # The token comes straight from Google's token endpoint over TLS, so per
    # OpenID Connect Core 3.1.3.7 its claims can be read without checking the
    # signature. The issuer, audience and expiry are still checked.
    try:
        return json.loads(_unb64(id_token.split(".")[1]))
    except (IndexError, ValueError) as exc:
        raise ValueError("unreadable id_token") from exc


def add_setup_routes(mcp, tenants: Tenants, access: AccessList,
                     transport: httpx.AsyncBaseTransport | None = None) -> SignIn:
    settings = tenants.settings
    base_url = (settings.base_url or "").rstrip("/")
    origin = "{0.scheme}://{0.netloc}".format(urlparse(base_url))
    redirect_uri = f"{base_url}/setup/callback"
    sessions = Signer(settings.server_secret or "", "setup-session")
    states = Signer(settings.server_secret or "", "setup-state")
    page = render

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

    signin = SignIn(start_login, sessions, origin)

    @mcp.custom_route("/setup/login", methods=["GET"])
    async def setup_login(_: Request) -> Response:
        # The app page's sign-in as a plain link (old links and bookmarks).
        return start_login("request")

    @mcp.custom_route("/admin/login", methods=["GET"])
    async def admin_login(_: Request) -> Response:
        return start_login("admin")

    @mcp.custom_route("/setup/callback", methods=["GET"])
    async def setup_callback(request: Request) -> Response:
        saved_state = states.loads(request.cookies.get(STATE_COOKIE))
        state = request.query_params.get("state", "")
        code = request.query_params.get("code", "")
        if not saved_state or not code or not same(state, str(saved_state.get("s", ""))):
            return page("<p class=err>That sign-in link expired or didn't match. "
                        "<a href='/'>Try again</a>.</p>", 400)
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
                        "<a href='/'>Try again</a>.</p>", 400)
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
        if saved_state.get("n") != "admin":
            return page("<p class=err>That sign-in link expired or didn't match. "
                        "<a href='/'>Try again</a>.</p>", 400)
        if not good or not access.is_admin(email):
            log.warning("Admin page refused an account that is not an admin")
            resp = page("<p class=err>This Google account isn't an admin of this server. "
                        "<a href='/'>Back</a></p>", 403)
            resp.delete_cookie(STATE_COOKIE, path="/setup")
            return resp
        resp = signin.remember(RedirectResponse("/admin", status_code=303, headers=_HEADERS), email)
        resp.delete_cookie(STATE_COOKIE, path="/setup")
        log.info("An admin signed in to the admin page")
        return resp

    return signin
