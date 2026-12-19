"""The setup guide's pieces, shown inside the app page's wizard, and its pictures.

The guide used to be its own page at /guide. Its steps are now the wizard on
the app page (/), and /guide leads there. These tests check that what the
wizard shows from guide_page.py is in step with the server it describes.
"""

from __future__ import annotations

import re
from importlib.resources import files

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from hydros_mcp import clients, guide_page
from hydros_mcp.config import DEFAULT_SOURCE_URL, MCP_PATH, Settings
from hydros_mcp.server import create_server

from test_multiuser import BASE, FRIEND, OWNER, csrf_of, net, settings, sign_in
from test_server import DEVICE, FRIEND_DEVICE, PROVIDER, reset_fake


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


def app_for(**over):
    return create_server(settings(**over), transport=httpx.MockTransport(net)).http_app(
        path=MCP_PATH, stateless_http=True)


def key_step(**over) -> str:
    """The wizard as someone on the list with no key sees it: the device key step."""
    with TestClient(app_for(**over), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        return tc.get("/").text


def connect_step(**over) -> str:
    """The wizard once a key is saved: the connect step."""
    with TestClient(app_for(**over), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/").text), "device_key": FRIEND_DEVICE})
        page = tc.get("/").text
        assert "aria-current=step" in page.split("Connect</span>")[0].split("<li")[-1]
        return page


def _pictures(text: str) -> list[str]:
    """The address of each picture of the HYDROS app, in page order."""
    return [part.split("'")[0] for part in text.split("<img src='/guide/")[1:]]


def test_the_guide_address_leads_to_the_app_page():
    with TestClient(app_for(), base_url=BASE) as tc:
        r = tc.get("/guide", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "set-cookie" not in r.headers


def test_addresses_are_built_in_one_place():
    a = guide_page.addresses(settings(base_url="https://reef.example.org/"))
    assert a == {
        "home": "https://reef.example.org/",
        "connector": "https://reef.example.org/mcp",
        "privacy": "https://reef.example.org/privacy",
    }
    assert settings(base_url="https://reef.example.org/").site == "https://reef.example.org"
    assert Settings(provider_key=PROVIDER, device_key=None).site == ""


def test_guide_pictures_are_served_by_the_app_itself():
    static = files("hydros_mcp").joinpath("static")
    shots = guide_page.SHOTS
    # Every picture file in the package is one the wizard knows about, and the other way round.
    on_disk = {f.name for f in static.iterdir() if f.name.startswith("guide-")}
    assert on_disk == {shot.file for shot in shots.values()}
    assert len({shot.path for shot in shots.values()}) == len(shots)
    with TestClient(app_for(), base_url=BASE) as tc:
        for shot in shots.values():
            body = static.joinpath(shot.file).read_bytes()
            assert body.startswith(b"\x89PNG\r\n\x1a\n"), shot.file
            # The size the page states is the file's own, and the file is small.
            assert (int.from_bytes(body[16:20], "big"), int.from_bytes(body[20:24], "big")) == (
                shot.width, shot.height), shot.file
            assert len(body) < 100_000, shot.file
            # No text or camera details travel inside the file.
            for chunk in (b"tEXt", b"iTXt", b"zTXt", b"eXIf"):
                assert chunk not in body, (shot.file, chunk)
            assert shot.path.startswith("/guide/") and shot.path.endswith(".png")
            assert shot.alt and shot.alt.endswith("."), shot.file
            resp = tc.get(shot.path, headers={"cookie": "hydros_session=anything"}, follow_redirects=False)
            assert resp.status_code == 200, shot.path
            assert resp.headers["content-type"].startswith("image/png"), shot.path
            assert resp.content == body, shot.path
            assert resp.headers["x-content-type-options"] == "nosniff"
            assert "default-src 'none'" in resp.headers["content-security-policy"]
            assert "set-cookie" not in resp.headers
        # Only the fixed addresses answer: no other file is reachable under /guide/.
        for path in ("/guide/app-menu", "/guide/logo.png", "/guide/guide-app-menu.png",
                     "/guide/app-other.png", "/guide/app-menu.png/x", "/guide/gemini-other.png",
                     "/guide/guide-gemini-menu.png"):
            assert tc.get(path, follow_redirects=False).status_code == 404, path


def key_screens(**over) -> list[str]:
    """Every screen of the device key wizard, 1 to 6, as someone with no key sees them."""
    with TestClient(app_for(**over), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        return [tc.get(f"/?step=key&k={n}").text for n in range(1, 7)]


def connect_pages(paths, **over) -> list[str]:
    """The connect step at each of `paths`, once a key is saved."""
    with TestClient(app_for(**over), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        tc.post("/setup/key", data={"csrf": csrf_of(tc.get("/").text), "device_key": FRIEND_DEVICE})
        return [tc.get(path).text for path in paths]


def _wizard(text: str) -> str:
    """The part of the page that is the wizard (the key one or an AI assistant's)."""
    return text.split("<div class=kw")[1].split("<div class=kw-nav>")[0]


def test_key_wizard_shows_each_app_screen_in_order():
    shots = guide_page.SHOTS
    order = ("menu", "manage", "add", "provider", "form")
    words = ("<b>Device Properties</b>", "<b>Manage Device Keys</b>", "<b>+</b>",
             "HYDROS MCP</b>", "<b>Issue Key</b>")
    for over in ({}, {"write_tools": False}):
        screens = key_screens(**over)
        for n, (key, said) in enumerate(zip(order, words), start=1):
            text = screens[n - 1]
            # One screen at a time: its count, its words, then its one picture.
            assert f"Step {n} of 6" in text, n
            assert _pictures(text) == [shots[key].path.removeprefix("/guide/")], n
            wizard = text.split("<div class=kw id=kw>")[1]
            assert wizard.index(said) < wizard.index(shots[key].path), n
            tag = text.split(f"<img src='{shots[key].path}'")[1].split(">")[0]
            height = round(shots[key].height * guide_page.SHOT_WIDTH / shots[key].width)
            assert f"width={guide_page.SHOT_WIDTH} height={height} " in tag, key
            # Words for someone who can't see the picture; no caption under it.
            alt = tag.split("alt='")[1].split("'")[0]
            assert len(alt) > 20 and "<" not in alt, key
            assert "<figcaption>" not in text
            # Back and Next go one screen each way, inside the page.
            assert f"href='/?step=key&amp;k={n + 1}#kw'>Next</a>" in text, n
            assert (f"href='/?step=key&amp;k={n - 1}#kw'>Back</a>" in text) == (n > 1), n
            assert "name=device_key" not in text, n
        # The first screen lets someone who already has a key skip to the box.
        assert "href='/?step=key&amp;k=6#kw'>Already have a key? Paste it</a>" in screens[0]
        # The last screen is the box for the key, with no picture and no Next.
        last = screens[5]
        assert "Step 6 of 6" in last and "name=device_key" in last and _pictures(last) == []
        assert "Paste the key you copied" in last and ">Next</a>" not in last
        assert "href='/?step=key&amp;k=5#kw'>Back</a>" in last
        # Pictures come only from the server's own address, and nothing scrolls sideways.
        for text in screens:
            for other in ("http://", "https://", "//"):
                assert f"src='{other}" not in text and f'src="{other}' not in text
            assert "<ol class=slides>" not in text


def test_the_key_wizard_ignores_a_bad_screen_number():
    with TestClient(app_for(), base_url=BASE) as tc:
        sign_in(tc, FRIEND)
        for k in ("", "0", "-1", "x", "1e3", "100"):
            text = tc.get(f"/?step=key&k={k}").text
            assert "Step 1 of 6" in text, k
        assert "Step 6 of 6" in tc.get("/?step=key&k=99").text


def test_pictures_naming_this_projects_provider_are_left_out_for_another_one():
    shots = guide_page.SHOTS
    ours = [shots[k].path.removeprefix("/guide/") for k in ("provider", "form")]
    app_only = [shots[k].path.removeprefix("/guide/") for k in ("menu", "manage", "add")]

    def all_pictures(screens):
        return [p for text in screens for p in _pictures(text)]
    assert all_pictures(key_screens(provider_name="  HYDROS   MCP ")) == app_only + ours
    for name in ("Reef Helper", ""):
        screens = key_screens(provider_name=name)
        assert all_pictures(screens) == app_only, name
        # The words for those screens stay, as screens of their own.
        assert "<b>Issue Key</b>" in screens[4] and "Step 5 of 6" in screens[4]
    # Only those two name a provider at all.
    for key, shot in shots.items():
        assert ("HYDROS MCP" in shot.alt) == (key in ("provider", "form")), key


def test_key_wizard_names_the_provider_the_app_lists(monkeypatch):
    assert "Pick <b>HYDROS MCP</b>" in key_screens()[3]
    named = key_screens(provider_name="  Reef   Helper <b>  ")[3]
    assert "Pick <b>Reef Helper &lt;b&gt;</b>" in named and "HYDROS MCP</b>" not in named
    assert "Pick this server's provider" in key_screens(provider_name="")[3]

    monkeypatch.setenv("HYDROS_PROVIDER_KEY", PROVIDER)
    monkeypatch.delenv("PROVIDER_NAME", raising=False)
    assert Settings.from_env().provider_name == "HYDROS MCP"
    monkeypatch.setenv("PROVIDER_NAME", "  Reef Helper ")
    assert Settings.from_env().provider_name == "Reef Helper"
    monkeypatch.setenv("PROVIDER_NAME", "")
    assert Settings.from_env().provider_name == ""


def test_key_wizard_offers_both_kinds_of_key_only_where_the_server_can_change_things():
    on = key_screens()[5]
    assert "<b>Read only</b>" in on and "<b>Read &amp; write</b>" in on
    assert "What can write access do?" in on
    section = on.split("What can write access do?</summary>")[1].split("</details>")[0]
    for words in (guide_page._CAN_CHANGE, "Never schedules or settings",
                  "without the controller's usual safety checks", "A key's access can't change"):
        assert words in section, words
    off = key_screens(write_tools=False)[5]
    assert "Choose <b>Read only</b>" in off
    for words in ("Read &amp; write", "What can write access do?", "write access"):
        assert words not in off, words


def _every_connect_page(**over) -> list[str]:
    paths = ["/?step=connect", f"/?step=connect&app={guide_page.OTHER}"]
    for pick in guide_page.PICKS:
        paths += [f"/?step=connect&app={pick.slug}&s={n}" for n in range(1, len(pick.steps) + 1)]
    return connect_pages(paths, **over)


def test_sketches_are_drawings_and_nothing_in_them_works():
    for text in _every_connect_page() + key_screens():
        for sketch in text.split("<div class=sketch")[1:]:
            inside = sketch.split("</div>")[0]
            assert "<a " not in inside and "href" not in inside
            for tag in ("<form", "<input", "<button", "<select", "<textarea", "<img"):
                assert tag not in inside, tag


def test_connect_step_shows_this_servers_connector_address():
    plain, claude_form = connect_pages(["/?step=connect", "/?step=connect&app=claude&s=3"])
    for step in (plain, claude_form):
        assert f"<p class=address><code>{BASE}/mcp</code>" in step
        # A Copy button for the address, and for nothing secret.
        assert f"<button type=button class='copy small plain' data-copy='{BASE}/mcp' hidden>Copy</button>" in step
    assert f"<span class='box mono'>{BASE}/mcp</span>" in claude_form
    # Another domain is one setting, with or without a trailing slash.
    moved = guide_page.addresses(settings(base_url="https://reef.example.org/"))["connector"]
    assert moved == "https://reef.example.org/mcp"
    pic = guide_page.Pic("form", fields=(("Server URL", guide_page.ADDRESS),))
    sketch = guide_page.step_sketch("Claude", pic, moved)
    assert "<span class='box mono'>https://reef.example.org/mcp</span>" in sketch and BASE not in sketch
    # It says the AI assistant's own screens may differ, and which one has been tried.
    assert "Menus change" in claude_form and "Only Claude has been tried from start to finish so far" in claude_form
    assert "Menus change" not in plain


def test_connect_step_lists_each_assistant_and_only_ones_the_sign_in_accepts():
    # Three tiles and "Something else"; the rest the sign-in accepts is listed under that.
    assert [pick.name for pick in guide_page.PICKS] == ["Claude", "ChatGPT", "Gemini"]
    assert {"Perplexity", "Mistral"} <= {name for _, name, _ in guide_page.OTHERS}
    assert len(set(guide_page.SLUGS)) == len(guide_page.SLUGS)
    plain, other = connect_pages(["/?step=connect", f"/?step=connect&app={guide_page.OTHER}"])
    picker = plain.split("<ul class=picker>")[1].split("</ul>")[0]
    for pick in guide_page.PICKS:
        # A tile is only ever for an AI assistant whose return address the sign-in accepts.
        assert pick.known in clients.KNOWN, pick.known
        assert f"<a href='/?step=connect&amp;app={pick.slug}#how'" in picker, pick.slug
        assert f"{pick.name}</a>" in picker, pick.name
        # Every wizard ends with the same sign-in, and its help page is the maker's own.
        assert any("Sign in with <b>this same Google account</b>" in s.words for s in pick.steps), pick.slug
        assert pick.help.startswith("https://") and "?" not in pick.help, pick.slug
    assert "Something else</a>" in picker and "<div id=how" not in plain
    table = other.split("<div id=how")[1].split("</table>")[0]
    for known, name, _ in guide_page.OTHERS:
        assert known in clients.KNOWN, known
        assert f"<th>{name}</th>" in table, name
    # Nobody is asked for a client secret, and the table points at no other site.
    assert "Leave any client ID or secret empty" in other
    assert "<a " not in table and "href" not in table and "http" not in table


def test_each_assistant_wizard_walks_one_screen_at_a_time():
    for pick in guide_page.PICKS:
        last = len(pick.steps)
        paths = [f"/?step=connect&app={pick.slug}&s={n}" for n in (1, 2, last)]
        first, second, end = connect_pages(paths)
        for n, text in ((1, first), (2, second), (last, end)):
            how = text.split("<div id=how class=how>")[1].split("Menus change.")[0]
            assert f"Step {n} of {last}" in how, (pick.slug, n)
            assert pick.steps[n - 1].words in how, (pick.slug, n)
            # One picture a screen: the real one where there is one, else the drawing.
            real = pick.steps[n - 1].shot
            assert how.count("<div class=sketch") == (0 if real else 1), (pick.slug, n)
            assert how.count("<img ") == (1 if real else 0), (pick.slug, n)
            go = f"/?step=connect&amp;app={pick.slug}&amp;s="
            assert (f"href='{go}{n + 1}#how'>Next</a>" in how) == (n < last), (pick.slug, n)
            assert (f"href='{go}{n - 1}#how'>Back</a>" in how) == (n > 1), (pick.slug, n)
            # Its tile is marked as the one picked.
            assert f"app={pick.slug}#how' aria-current=true" in text, pick.slug
            # The maker's help page is the one outside link.
            links = [part.split("'")[0] for part in how.split("href='")[1:]]
            outside = [link for link in links if not link.startswith("/")]
            assert outside == [pick.help], (pick.slug, outside)
            assert f"href='{pick.help}' rel=noopener>" in how
            # Who can use it is said on every screen, and the screens are never folded away.
            assert pick.note in how, pick.slug
            assert "<details" not in how and "See each screen" not in how


def test_each_assistant_leads_with_its_screens_then_three_short_steps_and_its_makers_help_page():
    pages = connect_pages([f"/?step=connect&app={pick.slug}" for pick in guide_page.PICKS])
    for pick, text in zip(guide_page.PICKS, pages):
        how = text.split("<div id=how class=how>")[1].split("Menus change.")[0]
        # Three lines: copy the address (with its own Copy button), where to go, what to do there.
        short = how.split("<ol class=short>")[1].split("</ol>")[0]
        lines = short.split("<li>")[1:]
        assert len(lines) == 3, pick.slug
        assert lines[0] == ("Copy the address above.<button type=button class='copy small plain' "
                            f"data-copy='{BASE}/mcp' hidden>Copy</button></li>")
        assert [line.removesuffix("</li>") for line in lines[1:]] == list(pick.short), pick.slug
        assert "paste the address" in pick.short[1].lower(), pick.slug
        assert pick.short[1].endswith("sign in with <b>this same Google account</b>."), pick.slug
        # Short and plain: no address, no link, and nothing the screens don't also say.
        for line in pick.short:
            assert len(line) < 150 and "http" not in line and "<a" not in line, (pick.slug, line)
            said = " ".join(step.words for step in pick.steps)
            for word in line.split("<b>")[1:]:
                assert f"<b>{word.split('</b>')[0]}</b>" in said, (pick.slug, word.split("</b>")[0])
        # The screens come first, open at the first one with nothing to expand; the short
        # steps follow, and the maker's own help page comes last.
        assert how.startswith(f"<h3>In {pick.name}</h3><div class=kw><p class=kw-count>Step 1 of {len(pick.steps)}</p>")
        assert pick.steps[0].words in how and "<details" not in how
        assert (how.index("<div class=kw-nav>") < how.index("<h3>In short</h3><ol class=short>")
                < how.index("</ol>") < how.index(f"href='{pick.help}' rel=noopener>"))
        assert how.count("href='http") == 1, pick.slug
        assert how.count("<div class=sketch") + how.count("<img ") == 1, pick.slug


def test_a_step_with_a_real_picture_shows_it_in_place_of_the_drawing():
    static = files("hydros_mcp").joinpath("static")
    used = [(pick, n, step) for pick in guide_page.PICKS
            for n, step in enumerate(pick.steps, 1) if step.shot]
    # Gemini's first three screens were captured for real; the sign-in and the chat stay drawn.
    assert [(pick.slug, n) for pick, n, _ in used] == [("gemini", 1), ("gemini", 2), ("gemini", 3)]
    # The app's own pictures belong to the device key step, never to an AI assistant's.
    assert not {step.shot for _, _, step in used} & {"menu", "manage", "add", "provider", "form"}
    # OpenAI's brand rules rule out screenshots of ChatGPT.
    assert not any(pick.slug == "chatgpt" for pick, _, _ in used)
    pages = connect_pages([f"/?step=connect&app={pick.slug}&s={n}" for pick, n, _ in used])
    for (pick, n, step), text in zip(used, pages):
        pic = guide_page.SHOTS[step.shot]
        # An AI assistant's picture is filed under that assistant's own name.
        assert pic.file.startswith(f"guide-{pick.slug}-"), pic.file
        assert static.joinpath(pic.file).is_file()
        how = _wizard(text)
        height = round(pic.height * guide_page.SHOT_WIDTH / pic.width)
        assert f"<img src='{pic.path}' width={guide_page.SHOT_WIDTH} height={height} alt='" in how
        assert how.index(step.words) < how.index("<img "), (pick.slug, n)
        # Alt text, no caption, and no address or account in the words about it.
        assert "<figcaption" not in how
        for word in ("http", "@", BASE):
            assert word not in pic.alt, (pic.file, word)
    # The drawing it replaces is still what a step without a picture gets.
    assert "<div class=sketch" in connect_pages(["/?step=connect&app=gemini&s=4"])[0]


def test_a_bad_assistant_or_step_is_ignored():
    pages = connect_pages(["/?step=connect&app=evil", "/?step=connect&app=%3Cb%3E",
                           "/?step=connect&app=claude&s=0", "/?step=connect&app=claude&s=x",
                           "/?step=connect&app=claude&s=99"])
    for text in pages[:2]:
        assert "<div id=how" not in text and "evil" not in text and "&lt;b&gt;" not in text
    last = len(guide_page.PICKS[0].steps)
    assert "Step 1 of" in pages[2] and "Step 1 of" in pages[3]
    assert f"Step {last} of {last}" in pages[4]


def test_the_wizard_names_an_assistant_only_where_the_step_is_its_own():
    names = [pick.name for pick in guide_page.PICKS]
    for text in key_screens() + key_screens(write_tools=False):
        assert not any(name in text for name in names)
        assert "Anthropic" not in text
    for over in ({}, {"write_tools": False}):
        for text in _every_connect_page(**over):
            # The tiles name each one; outside them, only the chosen assistant's own
            # wizard names it, and one line says which has been tried.
            rest = text.split("<ul class=picker>")[0] + text.split("</ul>", 1)[1] \
                if "<ul class=picker>" in text else text
            chosen = [pick.name for pick in guide_page.PICKS if f"<h3>In {pick.name}</h3>" in rest]
            rest = rest.replace("Only Claude has been tried", "")
            for name in names:
                if name not in chosen:
                    assert name not in rest, (name, chosen)
            assert "Anthropic" not in text
            assert "your AI assistant" in rest


def test_wizard_quotes_what_the_server_really_says():
    """The help box repeats messages from other modules. If one of them changes
    there, change it in guide_page.py too."""
    package = files("hydros_mcp")
    for module, quotes in guide_page.QUOTED.items():
        source = package.joinpath(module).read_text()
        for words in quotes:
            assert words in source, f"{module} no longer says {words!r}; update guide_page.py"
    on, off = key_step(), key_step(write_tools=False)
    assert guide_page.NO_KEY_YET in on and guide_page.NO_KEY_YET in off
    assert guide_page.READ_ONLY_KEY in on and guide_page.READ_ONLY_KEY not in off


def test_try_step_suggests_questions_and_answers_in_fahrenheit():
    assert 1 <= len(guide_page.THINGS_TO_TRY) <= 5
    assert "&deg;F" in guide_page.TRY_SKETCH and "Fahrenheit" in guide_page.TRY_SKETCH


def test_the_wizard_shows_no_personal_or_deployment_details_but_the_persons_own_address():
    for text in (key_step(), connect_step()):
        assert FRIEND in text  # who is signed in, in the bar at the top
        for secret in (OWNER, PROVIDER, DEVICE, FRIEND_DEVICE, "s" * 48, "test-secret",
                       "test.apps.googleusercontent.com"):
            assert secret not in text


def test_the_wizard_links_to_the_source():
    assert f"href='{DEFAULT_SOURCE_URL}'" in key_step()
    assert "https://github.com/someone/hydros-mcp'" in key_step(source_url="https://github.com/someone/hydros-mcp/")


def test_guide_only_on_the_signed_in_server():
    local = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                     host="127.0.0.1", storage="memory")
    with TestClient(create_server(local).http_app(path=MCP_PATH, stateless_http=True)) as tc:
        assert tc.get("/guide").status_code == 404
        # No wizard, so none of its pictures either.
        for shot in guide_page.SHOTS.values():
            assert tc.get(shot.path).status_code == 404, shot.path
        for icon in guide_page.ICONS.values():
            assert tc.get(icon.path(icon.file)).status_code == 404


def test_a_makers_own_mark_is_shown_as_is_and_only_where_a_file_was_supplied():
    assert set(guide_page.LOGOS) == {"claude"}
    shapes = {"claude": ("<path ", 1)}
    static = files("hydros_mcp").joinpath("static")
    assert {f.name for f in static.iterdir() if f.name.startswith("assistant-")} == {
        f"assistant-{slug}.svg" for slug in guide_page.LOGOS} | {
        f for icon in guide_page.ICONS.values() for f in (icon.file, icon.dark) if f}
    for slug, svg in guide_page.LOGOS.items():
        # Plain shapes only: nothing that runs, loads or links, and no metadata.
        tag, count = shapes[slug]
        assert svg.startswith("<svg ") and svg.rstrip().endswith("</svg>"), slug
        assert svg.count(tag) == count, slug
        bare = svg.replace("http://www.w3.org/2000/svg", "")
        for words in ("<script", "href", "<metadata", "<image", "style", "url(", "<foreign"):
            assert words not in bare, (slug, words)
        assert not re.search(r"\son[a-z]+=", svg), slug
    plain, picked = connect_pages(["/?step=connect", "/?step=connect&app=claude"])
    picker = plain.split("<ul class=picker>")[1].split("</ul>")[0]
    assert picker.count("<span class=logo") == 3 and picker.count("class=has-logo") == 3
    for pick in guide_page.PICKS:
        if pick.slug in guide_page.LOGOS:
            logo = guide_page.LOGOS[pick.slug]
            assert f"<span class=logo aria-hidden=true>{logo}</span>{pick.name}</a>" in picker
        else:
            icon = guide_page.ICONS[pick.slug]
            assert f"<img src='{icon.path(icon.file)}' width=30 height=30 alt=''></picture></span>{pick.name}</a>" in picker
    # Something else keeps a letter badge.
    assert "<span class=mono-badge aria-hidden=true>S</span>Something else</a>" in picker
    # ChatGPT's mark turns white on a dark screen, as on its own site.
    assert "<source srcset='/guide/chatgpt-dark.png' media='(prefers-color-scheme: dark)'>" in picker
    # Picked, its tile keeps the card's own background: never a colored one.
    assert "app=claude#how' aria-current=true class=has-logo>" in picked
    assert ".picker a.has-logo[aria-current]{background:var(--card)}" in picked


def test_the_makers_icons_are_small_transparent_pngs_at_fixed_addresses():
    static = files("hydros_mcp").joinpath("static")
    plain, = connect_pages(["/?step=connect"])
    for slug, icon in guide_page.ICONS.items():
        assert slug in {a.slug for a in guide_page.PICKS}
        for file in filter(None, (icon.file, icon.dark)):
            body = static.joinpath(file).read_bytes()
            assert body.startswith(b"\x89PNG\r\n\x1a\n") and len(body) < 20_000, file
            # 96 by 96, with an alpha channel (colour type 6).
            assert body[16:26] == (96).to_bytes(4, "big") * 2 + bytes([8, 6]), file
            assert icon.path(file) in plain
    with TestClient(app_for(), base_url=BASE) as tc:
        for icon in guide_page.ICONS.values():
            for file in filter(None, (icon.file, icon.dark)):
                answer = tc.get(icon.path(file))
                assert answer.status_code == 200 and answer.headers["content-type"] == "image/png"
                assert answer.content == static.joinpath(file).read_bytes()
