"""The setup guide's pictures and pieces, shown inside the app page's wizard.

The guide used to be its own page; now its steps are the wizard on the app
page (app_page.py, at /), and /guide leads there (the approval email links to
it). This module keeps what the wizard shows:

- `SHOTS`: real pictures, cut from screenshots: the HYDROS app for the device
  key step (static/guide-app-*.png) and, where the owner captured them, an
  assistant's own screens for the Connect step (static/guide-<slug>-*.png).
  They are small PNG files in the package, served from fixed addresses under
  /guide/ like the logo: no sign-in, no cookies, nothing read from the
  request, and never a file name taken from the address. Each shows only the
  app's or the AI assistant's own labels. This is a public repo: a picture must
  never show a device or collective name, a serial number, a reading, a key
  or its name, an account, a person's name or picture, a chat or notebook
  title, or the connectors someone has added. Look at every pixel of a new
  one before it is committed. An AI assistant's screen is cut, never redrawn or
  marked up, and only where its maker's brand rules allow screenshots.
- Sketches (`_sketch`) drawn by the page itself, with no image file: a step
  of an AI assistant's wizard that has no real picture yet, and a first
  question. A sketch is plain text in a frame, never a real link, button or
  box, and never made to look like an AI assistant's own screen.
- `PICKS` and `OTHERS`: the Connect step lets a person pick their assistant
  (five tiles and "something else") and shows that one's own steps, each with
  its real picture (`Step.shot`) or a sketch of its menus. Each is tied to
  that assistant's entry in `clients.KNOWN`, the list of assistants the
  sign-in accepts, so the wizard never sends someone to an AI assistant the
  server would refuse (a test checks). The page says "your AI assistant" and names one only there. No link
  to another site: the way there is in words.
- `changes_section`: reading versus changing, the part most likely to change.
  It must match what the app page and the write tools do today.

Every address comes from `addresses`, built from `Settings.site` (BASE_URL)
and `MCP_PATH`.
"""

from __future__ import annotations

import html
from typing import NamedTuple

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from .brand import _HEADERS as _PICTURE_HEADERS, _asset
from .clients import KNOWN
from .config import DEFAULT_PROVIDER_NAME, MCP_PATH, Settings
from .public_pages import _CAN_CHANGE

GUIDE_PATH = "/guide"
READ_ONLY_KEY = "HYDROS refused the change because this device key is read-only."
NO_KEY_YET = "No HYDROS device key is saved for this account yet."
# Words the server says elsewhere, quoted in the wizard's help. The test
# `test_wizard_quotes_what_the_server_really_says` checks each is still in the code.
QUOTED = {
    "tenants.py": (NO_KEY_YET,),
    "hydros.py": (READ_ONLY_KEY,),
}

class Shot(NamedTuple):
    """One real picture: its file in static/, its size, and its words."""

    file: str
    width: int
    height: int
    alt: str

    @property
    def path(self) -> str:
        return f"{GUIDE_PATH}/{self.file.removeprefix('guide-')}"


# The pictures in the device key step, in the order the app shows the screens,
# then the AI assistants' own screens. The last two of the app's show this
# project's own provider name, so `key_screens` leaves them out when
# PROVIDER_NAME names another one.
SHOTS = {
    "menu": Shot(
        "guide-app-menu.png", 762, 390,
        "The HYDROS app's main screen with the menu at the top right open. Device Properties, "
        "the second entry under Account, is outlined."),
    "manage": Shot(
        "guide-app-manage-keys.png", 744, 508,
        "The buttons at the bottom of the Device Properties screen. Manage Device Keys, the "
        "last one on the right, is outlined."),
    "add": Shot(
        "guide-app-add-key.png", 593, 196,
        "The bottom of the Device Keys screen, with the plus button outlined."),
    "provider": Shot(
        "guide-app-provider.png", 762, 138,
        "HYDROS MCP as it appears in the list of providers."),
    "form": Shot(
        "guide-app-issue-key.png", 762, 740,
        "The Issue Device Key screen: the provider HYDROS MCP at the top, then Key Name, then "
        "Permissions showing Read and write, which is outlined, then the Issue Key button."),
    # Gemini's own screens for its Connect wizard, cut from screenshots of
    # gemini.google.com (Dec 2026) and otherwise left as they were. The form
    # is cut just inside its rounded corners, because the dimmed page behind
    # them showed the connectors the account had added.
    "gemini-menu": Shot(
        "guide-gemini-menu.png", 535, 308,
        "Gemini's sidebar with More open. Customize is the first entry in its menu."),
    "gemini-connectors": Shot(
        "guide-gemini-connectors.png", 730, 201,
        "Gemini's Customize page on its Connectors tab. The Custom button, with a plus sign, "
        "is at the top right."),
    "gemini-form": Shot(
        "guide-gemini-form.png", 490, 395,
        "Gemini's Connect to an MCP server form: a box for the MCP Server URL, then Cancel "
        "and Next."),
}
SHOT_WIDTH = 360  # shown this wide (CSS pixels) or narrower; the files are about twice that


def shot(key: str, step: str) -> str:
    """One screen of a wizard: its words, then the real picture."""
    pic = SHOTS[key]
    height = round(pic.height * SHOT_WIDTH / pic.width)
    return (
        f"<div class=slide><p>{step}</p>"
        f"<img src='{pic.path}' width={SHOT_WIDTH} height={height} "
        f"alt='{html.escape(pic.alt, quote=True)}'></div>"
    )


def _sketch(label: str, body: str) -> str:
    """A drawing made of page markup: read aloud as one picture, nothing in it works."""
    return (
        f"<figure class=shot><div class=sketch role=img aria-label='{html.escape(label, quote=True)}'>"
        f"{body}</div></figure>"
    )


class Pic(NamedTuple):
    """What one wizard screen's drawing shows (drawn by `step_sketch`, never a copy of a screen).

    kind "menu": the menu names in `parts`, the last one outlined.
    kind "form": `fields` as labels and boxes, then the `press` button outlined.
    kind "press": the `press` button outlined, after `parts` if any (say, a row's name).
    kind "chat": typing @ in a chat and picking Hydros.
    kind "allow": Google's sign-in, then the AI assistant's own allow page."""

    kind: str
    parts: tuple[str, ...] = ()
    fields: tuple[tuple[str, str], ...] = ()
    press: str = ""


class Step(NamedTuple):
    """One wizard screen: its words, its drawing, and the real picture (a key
    of `SHOTS`) that is shown in the drawing's place when there is one."""

    words: str
    pic: Pic
    shot: str = ""


class Assistant(NamedTuple):
    """One assistant in the Connect step's picker, as its maker's help page gives it.

    `slug` is the fixed word in the page's address (/?step=connect&app=<slug>);
    `known` its entry in clients.KNOWN; `steps` its wizard, one screen each, with
    `{connector}` standing for this server's address; `note` who can use it;
    `help` the maker's own help page; `short` the whole thing in two lines
    (where to go, what to do there), shown after "Copy the address"."""

    slug: str
    known: str
    name: str
    steps: tuple[Step, ...]
    note: str
    help: str
    short: tuple[str, str]


ADDRESS = "{connector}"


def _signin(name: str) -> Step:
    return Step(f"Sign in with <b>this same Google account</b>. Check that the page names {name}, "
                "then allow it.", Pic("allow", (name,)))


_CHAT = Step("In a chat, type <b>@</b> and pick Hydros.", Pic("chat"))

# The five a person can add for themselves, from each maker's help page
# (checked Dec 2026); Gemini's first three steps are from its real screens,
# which had moved on from its help page. Grok is left to "something else":
# only a Grok Business admin can add a custom connector there. Each one's
# `short` says the same as its screens in two lines; keep the two in step.
PICKS: tuple[Assistant, ...] = (
    Assistant("claude", "Claude", "Claude", (
        Step("On claude.ai or the desktop app, open <b>Customize</b>, then <b>Connectors</b>.",
             Pic("menu", ("Customize", "Connectors"))),
        Step("Press <b>+ Add</b>, then <b>Add custom connector</b>.",
             Pic("menu", ("+ Add", "Add custom connector"))),
        Step("Paste the address and press <b>Continue</b>.",
             Pic("form", fields=(("Server URL", ADDRESS),), press="Continue")),
        Step("Name it <b>Hydros</b>, keep <b>OAuth</b> and press <b>Add</b>.",
             Pic("form", fields=(("Name", "Hydros"), ("Sign-in method", "OAuth")), press="Add")),
        Step("Press <b>Connect</b> next to Hydros.", Pic("press", ("Hydros",), press="Connect")),
        _signin("Claude"),
    ), "Add it on a computer once. It then works in the phone app too.",
        "https://support.claude.com/en/articles/11175166",
        ("In Claude, open <b>Customize</b>, then <b>Connectors</b>. Press <b>+ Add</b>, then "
         "<b>Add custom connector</b>.",
         "Paste the address and press <b>Continue</b>, then <b>Add</b>. Press <b>Connect</b> and "
         "sign in with <b>this same Google account</b>.")),
    Assistant("chatgpt", "ChatGPT", "ChatGPT", (
        Step("On chatgpt.com in a web browser, open <b>Plugins</b>.", Pic("menu", ("Plugins",))),
        Step("Press <b>+</b>, then <b>Add custom MCP server</b>.",
             Pic("menu", ("+", "Add custom MCP server"))),
        Step("Name it <b>Hydros</b>, paste the address as the <b>Server URL</b> and choose "
             "<b>OAuth</b>.",
             Pic("form", fields=(("Name", "Hydros"), ("Server URL", ADDRESS),
                                 ("Authentication", "OAuth")))),
        Step("Press <b>I understand and want to continue</b>, then <b>Create as a plugin</b>.",
             Pic("press", ("I understand and want to continue",), press="Create as a plugin")),
        Step("Install the plugin.", Pic("press", ("Hydros",), press="Install")),
        _signin("ChatGPT"),
        _CHAT,
    ), "Set it up on the web. Your workspace's rules may turn it off.",
        "https://developers.openai.com/api/docs/guides/developer-mode",
        ("On chatgpt.com, open <b>Plugins</b>. Press <b>+</b>, then <b>Add custom MCP server</b>.",
         "Name it <b>Hydros</b>, paste the address, choose <b>OAuth</b> and create the plugin. "
         "Install it and sign in with <b>this same Google account</b>.")),
    Assistant("gemini", "Gemini", "Gemini", (
        Step("On gemini.google.com, open <b>More</b>, then <b>Customize</b>.",
             Pic("menu", ("More", "Customize")), "gemini-menu"),
        Step("Open the <b>Connectors</b> tab and press <b>+ Custom</b>.",
             Pic("menu", ("Connectors", "+ Custom")), "gemini-connectors"),
        Step("Paste the address as the <b>MCP Server URL</b> and press <b>Next</b>.",
             Pic("form", fields=(("MCP Server URL", ADDRESS),), press="Next"), "gemini-form"),
        _signin("Gemini"),
        _CHAT,
    ), "Only for personal Google accounts, 18 or over, in the US, with Gemini's history on. "
       "Gemini Enterprise won't work.",
        "https://support.google.com/gemini/answer/17209137",
        ("On gemini.google.com, open <b>More</b>, then <b>Customize</b>. On the <b>Connectors</b> "
         "tab, press <b>+ Custom</b>.",
         "Paste the address, press <b>Next</b> and sign in with <b>this same Google account</b>.")),
    Assistant("perplexity", "Perplexity", "Perplexity", (
        Step("Open <b>Plugins</b> in the sidebar.", Pic("menu", ("Plugins",))),
        Step("Press <b>Add custom</b>, <b>Add MCP connector</b>, then <b>Remote</b>.",
             Pic("menu", ("Add custom", "Add MCP connector", "Remote"))),
        Step("Name it <b>Hydros</b>, paste the address as the <b>MCP Server URL</b>, choose "
             "<b>OAuth</b> and <b>Streamable HTTP</b>.",
             Pic("form", fields=(("Name", "Hydros"), ("MCP Server URL", ADDRESS),
                                 ("Authentication", "OAuth"), ("Transport", "Streamable HTTP")))),
        Step("Tick the box about the risks and press <b>Add as plugin</b>. If the button says "
             "<b>Add</b>, press that.", Pic("press", press="Add as plugin")),
        Step("Press <b>Connect</b> next to Hydros.", Pic("press", ("Hydros",), press="Connect")),
        _signin("Perplexity"),
    ), "In a team, an admin may have to allow custom connectors first.",
        "https://www.perplexity.ai/help-center/en/articles/13915507",
        ("In Perplexity, open <b>Plugins</b>. Press <b>Add custom</b>, <b>Add MCP connector</b>, "
         "then <b>Remote</b>.",
         "Name it <b>Hydros</b>, paste the address, tick the box and add it. Press <b>Connect</b> "
         "and sign in with <b>this same Google account</b>.")),
    Assistant("mistral", "Mistral", "Mistral", (
        Step("Open <b>Connectors</b>.", Pic("menu", ("Connectors",))),
        Step("Press <b>+ Add Connector</b>, then the <b>Custom MCP Connector</b> tab.",
             Pic("menu", ("+ Add Connector", "Custom MCP Connector"))),
        Step("Name it <b>Hydros</b> (no spaces), paste the address as the <b>Server URL</b> and "
             "press <b>Connect</b>.",
             Pic("form", fields=(("Connector name", "Hydros"), ("Server URL", ADDRESS)), press="Connect")),
        _signin("Mistral"),
    ), "In a team, only an admin can add connectors.",
        "https://docs.mistral.ai/le-chat/knowledge-integrations/connectors/mcp-connectors",
        ("In Mistral, open <b>Connectors</b>. Press <b>+ Add Connector</b>, then the "
         "<b>Custom MCP Connector</b> tab.",
         "Name it <b>Hydros</b>, paste the address, press <b>Connect</b> and sign in with "
         "<b>this same Google account</b>.")),
)

# Everything else the sign-in accepts, in words only: no links to other sites.
OTHERS: tuple[tuple[str, str, str], ...] = (
    ("Grok", "Grok Business",
     "A team admin adds it at console.x.ai: <b>Grok Business</b>, <b>Connectors</b>, "
     "<b>+ Add Connector</b>, <b>Other</b>. Then each person connects on grok.com."),
    ("Microsoft Copilot Studio", "Copilot Studio",
     "<b>Tools</b>, then <b>Add a tool</b>, then <b>Model Context Protocol</b>. Choose OAuth 2.0 "
     "with Dynamic discovery."),
    ("Cursor", "Cursor, VS Code and command-line tools",
     "Add the address as a remote MCP server in the tool's MCP settings."),
)
OTHER = "other"

# Makers' own marks, shown as is in the picker, only from files the owner
# supplied: Claude's spark from Anthropic's logo kit and Mistral's icon from
# its brand kit, both unchanged apart from leaving their metadata out. Neither
# is recolored, framed or put on a colored background. OpenAI's brand rules ask plugins not to use ChatGPT's logo, so
# ChatGPT, like any AI assistant without a file here, keeps a letter badge.
LOGOS = {slug: _asset(f"assistant-{slug}.svg").decode() for slug in ("claude", "mistral")}
SLUGS = tuple(a.slug for a in PICKS) + (OTHER,)


def others_table() -> str:
    rows = "".join(f"<tr><th>{html.escape(name)}</th><td>{way}</td></tr>"
                   for known, name, way in OTHERS if known in KNOWN)
    return f"<table class=where>{rows}</table>"


def step_sketch(name: str, pic: Pic, connector: str) -> str:
    """One wizard screen's drawing, in plain text, for a step with no real picture."""
    def mark(label: str) -> str:
        return f"<span class='press mark'>{html.escape(label)}</span>"
    if pic.kind == "menu":
        crumbs = "<span class=arrow>&rsaquo;</span>".join(
            f"<span class='crumb{' mark' if n == len(pic.parts) - 1 else ''}'>{html.escape(part)}</span>"
            for n, part in enumerate(pic.parts))
        body, label = f"<span class=crumbs>{crumbs}</span>", "The menu: " + ", then ".join(pic.parts)
    elif pic.kind == "form":
        body = "".join(
            f"<span class=line>{html.escape(field)}</span>"
            + (f"<span class='box mono'>{connector}</span>" if value == ADDRESS
               else f"<span class=box>{html.escape(value)}</span>")
            for field, value in pic.fields) + (mark(pic.press) if pic.press else "")
        label = ("A form: " + ", ".join(f for f, _ in pic.fields)
                 + (f", then the {pic.press} button" if pic.press else ""))
    elif pic.kind == "press":
        body = "".join(f"<span class=row-name>{html.escape(part)}</span>" for part in pic.parts) + mark(pic.press)
        label = f"The {pic.press} button"
    elif pic.kind == "chat":
        body = ("<span class='bubble me'>@</span><span class=pickrow>"
                "<span class='crumb mark'>Hydros</span></span>")
        label = "A chat: typing @ shows Hydros to pick"
    else:  # allow
        body = (f"<span class=line>Sign in with Google</span><span class=box>Your Google account</span>"
                f"<span class=line>{html.escape(name)} wants to use Hydros</span>{mark('Allow')}")
        label = f"Google's sign-in, then a page naming {name} with an Allow button"
    return _sketch(f"A sketch of {name}: {label}.", body)


def connect_picker(chosen: str, connector: str, at: int | None = None, copy: str = "") -> str:
    """Tiles to pick an AI assistant, then that one's three short steps and its maker's
    help page. Its screens, one at a time, are folded under them, and open once
    someone is walking through them (`at`, the screen asked for in the address).
    `copy` is the app page's Copy button for the address."""
    tiles = "".join(
        f"<li><a href='/?step=connect&amp;app={slug}#how'"
        + (" aria-current=true" if slug == chosen else "")
        + (" class=has-logo" if slug in LOGOS else "")
        + (f"><span class=logo aria-hidden=true>{LOGOS[slug]}</span>" if slug in LOGOS
           else f"><span class=mono-badge aria-hidden=true>{label[0]}</span>")
        + f"{html.escape(label)}</a></li>"
        for slug, label in [(a.slug, a.name) for a in PICKS if a.known in KNOWN]
        + [(OTHER, "Something else")])
    picker = f"<ul class=picker>{tiles}</ul>"
    pick = next((a for a in PICKS if a.slug == chosen and a.known in KNOWN), None)
    if pick is not None:
        last = len(pick.steps)
        walking = " open" if at else ""
        at = min(max(at or 1, 1), last)
        step = pick.steps[at - 1]

        def go(n: int) -> str:
            return f"/?step=connect&amp;app={pick.slug}&amp;s={n}#how"
        dots = "".join(f"<span{' class=on' if n == at else ''}></span>" for n in range(1, last + 1))
        back = f"<a class='btn plain' href='{go(at - 1)}'>Back</a>" if at > 1 else "<span></span>"
        forward = f"<a class=btn href='{go(at + 1)}'>Next</a>" if at < last else "<span></span>"
        how = (f"<h3>In {html.escape(pick.name)}</h3>"
               f"<ol class=short><li>Copy the address above.{copy}</li>"
               f"<li>{pick.short[0]}</li><li>{pick.short[1]}</li></ol>"
               f"<p>More help: <a href='{pick.help}' rel=noopener>{html.escape(pick.name)}'s "
               "own help page</a>.</p>"
               f"<p class=note>{pick.note}</p>"
               f"<details class=screens{walking}><summary>See each screen</summary>"
               f"<div class=kw><p class=kw-count>Step {at} of {last}</p>"
               f"<div class=dots aria-hidden=true>{dots}</div>"
               + (shot(step.shot, step.words) if step.shot else
                  f"<div class=slide><p>{step.words}</p></div>"
                  + step_sketch(pick.name, step.pic, connector))
               + f"<div class=kw-nav>{back}{forward}</div></div></details>")
    elif chosen == OTHER:
        how = ("<h3>Other AI assistants</h3>"
               "<p>Every AI assistant asks for a name (<b>Hydros</b>) and the address above. Leave any "
               "client ID or secret empty, then sign in with <b>this same Google account</b>.</p>"
               + others_table())
    else:
        return picker
    return (picker + f"<div id=how class=how>{how}"
            "<p class=note>Menus change. If yours looks different, look for connectors, apps or MCP "
            "in its settings. Only Claude has been tried from start to finish so far.</p></div>")


TRY_SKETCH = _sketch(
    "A chat with an AI assistant. The question asks for the tank's temperature in Fahrenheit, and "
    "the AI assistant answers with a reading.",
    "<span class='bubble me'>What is my tank's temperature right now, in Fahrenheit?</span>"
    "<span class=bubble>Your tank is at 77.9 &deg;F right now.</span>")


def addresses(settings: Settings) -> dict[str, str]:
    """Every address the wizard shows, escaped, built from the one BASE_URL setting."""
    site = html.escape(settings.site, quote=True)
    return {
        "home": f"{site}/",
        "connector": f"{site}{MCP_PATH}",
        "privacy": f"{site}/privacy",
    }


def _provider_name(settings: Settings) -> str:
    return " ".join((settings.provider_name or "").split())[:60]


def _provider(settings: Settings) -> str:
    """How the wizard names the provider to pick in the HYDROS app."""
    name = _provider_name(settings)
    return f"<b>{html.escape(name)}</b>" if name else "this server's provider"


def key_screens(settings: Settings) -> list[str]:
    """The device key step as screens of a wizard: one short line and one picture each.

    The app page shows one at a time with Back and Next. The last two pictures
    show this project's own provider name, so they are left out (the screen
    keeps its words) when PROVIDER_NAME names another one."""
    ours = _provider_name(settings) == DEFAULT_PROVIDER_NAME

    def text_only(step: str) -> str:
        return f"<div class=slide><p>{step}</p></div>"

    pick = f"Pick {_provider(settings)}"
    issue = "Name it, choose access, tap <b>Issue Key</b>, copy the key"
    return [
        shot("menu", "Open the menu, tap <b>Device Properties</b>"),
        shot("manage", "Tap <b>Manage Device Keys</b>"),
        shot("add", "Tap <b>+</b>"),
        shot("provider", pick) if ours else text_only(pick),
        shot("form", issue) if ours else text_only(issue),
    ]


def changes_section(settings: Settings) -> str:
    """Reading versus changing, as the app page and the write tools work today.

    A device key is made Read only or with write access in the HYDROS app, and
    that is the whole choice. The server has no switch of its own; it learns
    which kind a key is from HYDROS's answer to the first change the person
    asks for, and the app page shows it from then on.
    """
    if not settings.write_tools:
        return ("<p>This server only reads. Your AI assistant can't change anything on your "
                "controller through it, whatever your key allows.</p>")
    return (
        "<p>With a <b>Read only</b> key your AI assistant can only look. With a <b>Read &amp; "
        f"write</b> key, and only when you ask it to, it can {_CAN_CHANGE}. Never schedules or "
        "settings.</p>"
        "<p>HYDROS applies an override without the controller's usual safety checks, and it "
        "stays until it's cleared, so a wrong one can harm livestock or equipment. Let your AI "
        "assistant ask you before each change.</p>"
        "<p>A key's access can't change. To switch, make a new key, save it here, and revoke the "
        "old one in the HYDROS app.</p>"
    )


THINGS_TO_TRY = (
    "Make a chart of my temperature and pH over the last week.",
    "Build me a one-page dashboard of my tank right now.",
    "Look at my water changes over the last month. Are the drain and fill getting slower?",
    "My alkalinity has been drifting down. Does it line up with my dosing?",
    "Which of my level sensors look stuck, bouncing or dead?",
)


def add_guide_routes(mcp, settings: Settings) -> None:
    @mcp.custom_route(GUIDE_PATH, methods=["GET"])
    async def guide_page(_: Request) -> Response:
        # The approval email and old links point here; the steps are the app page's wizard now.
        return RedirectResponse("/", status_code=303)

    def picture(body: bytes):
        async def guide_picture(_: Request) -> Response:
            return Response(body, media_type="image/png", headers=_PICTURE_HEADERS)
        return guide_picture

    # One fixed address for each picture; the file name never comes from the request.
    for pic in SHOTS.values():
        mcp.custom_route(pic.path, methods=["GET"])(picture(_asset(pic.file)))
