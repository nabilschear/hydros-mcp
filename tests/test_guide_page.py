"""The setup guide at /guide: public, static, and in step with the pages it describes."""

from __future__ import annotations

from importlib.resources import files

import httpx2 as httpx
from starlette.testclient import TestClient

from hydros_mcp import guide_page
from hydros_mcp.config import DEFAULT_SOURCE_URL, MCP_PATH, Settings
from hydros_mcp.server import create_server

from test_multiuser import BASE, OWNER, net, settings
from test_server import DEVICE, PROVIDER


def app_for(**over):
    return create_server(settings(**over), transport=httpx.MockTransport(net)).http_app(
        path=MCP_PATH, stateless_http=True)


def page(path="/guide", **over) -> str:
    with TestClient(app_for(**over), base_url=BASE) as tc:
        resp = tc.get(path)
        assert resp.status_code == 200, path
        return resp.text


def test_guide_is_public_static_and_looks_like_the_other_pages():
    with TestClient(app_for(), base_url=BASE) as tc:
        resp = tc.get("/guide", headers={"cookie": "hydros_setup=anything"})
        home = tc.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert "set-cookie" not in resp.headers
    # Same shell as the home page: same security headers, same logo, same styles.
    for header in ("content-security-policy", "x-content-type-options", "referrer-policy"):
        assert resp.headers.get(header) == home.headers.get(header), header
    assert "default-src 'none'" in resp.headers["content-security-policy"]
    assert "<h1>Hydros MCP setup guide</h1>" in resp.text
    assert "/logo.svg" in resp.text or "/logo.png" in resp.text
    assert resp.text.split("<style>")[1].split("</style>")[0] == home.text.split("<style>")[1].split("</style>")[0]
    assert "<script" not in resp.text


def test_home_page_links_to_the_guide():
    assert "href='/guide'" in page("/")
    assert "href='/guide'" in page("/", write_tools=False)


def test_unofficial_line_is_on_the_home_page_and_the_guide():
    for path in ("/", "/guide"):
        for over in ({}, {"write_tools": False}):
            text = page(path, **over)
            assert "<b>Unofficial.</b>" in text, path
            assert "not affiliated with, made by or endorsed by CoralVue" in text, path


def test_every_address_comes_from_the_base_url_setting():
    text = page()
    assert f"{BASE}/setup" in text and f"<code>{BASE}/mcp</code>" in text and f"{BASE}/privacy" in text
    # Another domain is one setting, with or without a trailing slash.
    moved = page(base_url="https://reef.example.org/")
    assert "<code>https://reef.example.org/mcp</code>" in moved
    assert "https://reef.example.org/setup" in moved and "https://reef.example.org/privacy" in moved
    assert BASE not in moved and "run.app" not in moved
    assert "//mcp" not in moved.replace("https://", "")


def test_addresses_are_built_in_one_place():
    a = guide_page.addresses(settings(base_url="https://reef.example.org/"))
    assert a == {
        "home": "https://reef.example.org/",
        "guide": "https://reef.example.org/guide",
        "request": "https://reef.example.org/request",
        "setup": "https://reef.example.org/setup",
        "connector": "https://reef.example.org/mcp",
        "privacy": "https://reef.example.org/privacy",
    }
    assert settings(base_url="https://reef.example.org/").site == "https://reef.example.org"
    assert Settings(provider_key=PROVIDER, device_key=None).site == ""


def test_guide_names_the_provider_the_app_lists(monkeypatch):
    # This project's own listing is the default, as the HYDROS app shows it.
    assert "pick <b>HYDROS MCP</b> from the list of providers" in page()
    assert "pick this server's provider" not in page()
    # A copy with its own provider key names its own.
    named = page(provider_name="  Reef   Helper <b>  ")
    assert "pick <b>Reef Helper &lt;b&gt;</b> from the list of providers" in named
    assert "HYDROS MCP</b>" not in named and "pick this server's provider" not in named
    # Set to nothing, the guide names none.
    unnamed = page(provider_name="")
    assert "pick this server's provider from the list of providers" in unnamed
    assert "HYDROS MCP</b>" not in unnamed

    monkeypatch.setenv("HYDROS_PROVIDER_KEY", PROVIDER)
    monkeypatch.delenv("PROVIDER_NAME", raising=False)
    assert Settings.from_env().provider_name == "HYDROS MCP"
    monkeypatch.setenv("PROVIDER_NAME", "  Reef Helper ")
    assert Settings.from_env().provider_name == "Reef Helper"
    monkeypatch.setenv("PROVIDER_NAME", "")
    assert Settings.from_env().provider_name == ""


def test_guide_walks_the_app_screens_as_they_are_labelled():
    for text in (page(), page(write_tools=False)):
        for words in ("<b>Device Properties</b>", "<b>Manage Device Keys</b>",
                      "<b>Issue Device Key</b>", "<b>Key Name</b>", "<b>Permissions</b>",
                      "<b>Read only</b>", "<b>Issue Key</b>", "Read &amp; write"):
            assert words in text, words


def test_guide_says_how_to_add_a_key_and_where_permissions_start():
    for text in (page(), page(write_tools=False)):
        assert "<b>Device Keys</b> screen" in text
        assert "tap the <b>+</b> at the bottom." in text
    # A server that only reads sends everyone to Read only.
    assert ("<b>Permissions</b> starts on Read &amp; write, so change it to <b>Read only</b>"
            in page(write_tools=False))


def test_device_key_step_offers_both_kinds_of_key_and_points_to_what_write_allows():
    text = page()
    step = _steps(text).split("</li>")[1]
    assert "<b>Permissions</b>, which starts on Read &amp; write" in step
    # It offers the choice and no longer sends everyone to Read only.
    assert "so change it to" not in step
    assert "Pick <b>Read only</b> if you only want to ask" in step
    # What write allows is said in short where the choice is made, before the reader needs it.
    assert "Keep <b>Read &amp; write</b> if you also want your assistant to act on your controller when you ask" in step
    for words in ("force an output on, off or to a level until you clear it",
                  "send an output's one-off command", "switch the operating mode",
                  "can't change schedules or settings"):
        assert words in step, words
    assert "A key's access can't be changed later" in step
    # The fuller account stays in the section the step points to.
    assert "<a href='#changes'>Letting your assistant change things</a> says what can go wrong" in step
    section = text.split("<div id=changes>")[1].split("</div>")[0]
    for words in (guide_page._CAN_CHANGE, "can't change schedules or settings",
                  "without the controller's usual safety checks", "stays until it is cleared"):
        assert words in section, words
    # The choice comes after the picture of the form and before Issue Key.
    assert step.index("/guide/app-issue-key.png") < step.index("Pick <b>Read only</b>") < step.index("<b>Issue Key</b>")
    # A server that only reads offers no write key in this step.
    off = _steps(page(write_tools=False))
    assert "Keep <b>Read &amp; write</b>" not in off and "#changes" not in off


def _steps(text: str) -> str:
    return text.split("<h2>Set it up</h2><ol class=steps>")[1].split("</ol>")[0]


def _pictures(text: str) -> list[str]:
    """The address of each picture in the device key step, in page order."""
    return [part.split("'")[0] for part in text.split("<figure class=shot><img src='")[1:]]


def test_guide_pictures_are_served_by_the_app_itself():
    static = files("hydros_mcp").joinpath("static")
    shots = guide_page.SHOTS
    # Every picture file in the package is one the guide knows about, and the other way round.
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
            assert shot.path.startswith("/guide/app-") and shot.path.endswith(".png")
            resp = tc.get(shot.path, headers={"cookie": "hydros_setup=anything"}, follow_redirects=False)
            assert resp.status_code == 200, shot.path
            assert resp.headers["content-type"].startswith("image/png"), shot.path
            assert resp.content == body, shot.path
            assert resp.headers["x-content-type-options"] == "nosniff"
            assert "default-src 'none'" in resp.headers["content-security-policy"]
            assert "set-cookie" not in resp.headers
        # Only the fixed addresses answer: no other file is reachable under /guide/.
        for path in ("/guide/app-menu", "/guide/logo.png", "/guide/guide-app-menu.png",
                     "/guide/app-other.png", "/guide/app-menu.png/x"):
            assert tc.get(path, follow_redirects=False).status_code == 404, path


def test_guide_shows_a_picture_of_each_app_screen_in_order():
    shots = guide_page.SHOTS
    for over in ({}, {"write_tools": False}):
        text = page(**over)
        assert _pictures(text) == [shots[k].path for k in ("menu", "manage", "add", "provider", "form")]
        for shot in shots.values():
            tag = text.split(f"<img src='{shot.path}'")[1].split(">")[0]
            height = round(shot.height * guide_page.SHOT_WIDTH / shot.width)
            assert f"width={guide_page.SHOT_WIDTH} height={height} " in tag, shot.file
            assert "loading=lazy" in tag
            # Words for someone who can't see the picture; no caption under it.
            alt = tag.split("alt='")[1].split("'")[0]
            assert len(alt) > 20 and "<" not in alt, shot.file
        assert "<figcaption>" not in text
        # Each picture sits after the words for its screen and before the next screen's.
        order = ["tap <b>Device Properties</b>", shots["menu"].path, "tap <b>Manage Device Keys</b>",
                 shots["manage"].path, "tap the <b>+</b>", shots["add"].path,
                 "<b>Issue Device Key</b> screen", shots["provider"].path, "<b>Key Name</b>",
                 shots["form"].path, "press <b>Issue Key</b>"]
        places = [text.index(words) for words in order]
        assert places == sorted(places), order
        # Pictures come only from the server's own address.
        for other in ("http://", "https://", "//"):
            assert f"src='{other}" not in text and f'src="{other}' not in text
    # The step is still one list item of five, so the numbering holds.
    assert _steps(page()).count("<li>") == 5 and _steps(page()).count("</li>") == 5


def test_pictures_naming_this_projects_provider_are_left_out_for_another_one():
    shots = guide_page.SHOTS
    ours = [shots[k].path for k in ("provider", "form")]
    app_only = [shots[k].path for k in ("menu", "manage", "add")]
    assert _pictures(page(provider_name="  HYDROS   MCP ")) == app_only + ours
    for name in ("Reef Helper", ""):
        text = page(provider_name=name)
        assert _pictures(text) == app_only, name
        # The words for those screens stay.
        assert "<b>Issue Device Key</b> screen" in text and "<b>Key Name</b>" in text
    # Only those two name a provider at all.
    for key, shot in shots.items():
        assert ("HYDROS MCP" in shot.alt) == (key in ("provider", "form")), key


def test_every_step_has_a_picture():
    for over in ({}, {"write_tools": False}, {"provider_name": "Reef Helper"}):
        text = page(**over)
        per_step = [step.count("<figure class=shot>") for step in _steps(text).split("</li>")[:5]]
        # Step 1 shows the request page.
        assert per_step[0] == 1
        assert per_step[1] == (3 if over.get("provider_name") else 5)
        assert per_step[2:] == [3, 1, 1], over
        # Every picture or sketch has words for someone who can't see it.
        assert text.count("<figure class=shot>") == sum(per_step)
        assert text.count("alt='") + text.count("aria-label='") >= sum(per_step)
        assert text.count("<div class=sketch role=img aria-label='") == per_step[0] + sum(per_step[2:])


def test_sketches_are_drawings_and_nothing_in_them_works():
    text = page()
    # The guide has no form, box or button of its own, and no link inside a sketch.
    for tag in ("<form", "<input", "<button", "<select", "<textarea"):
        assert tag not in text, tag
    for sketch in text.split("<div class=sketch")[1:]:
        inside = sketch.split("</div>")[0]
        assert "<a " not in inside and "href" not in inside
        # The only image a sketch may hold is the server's own logo.
        for src in inside.split("<img src='")[1:]:
            assert src.startswith("/logo.svg'"), src[:40]


def test_setup_page_sketches_use_the_setup_pages_own_words():
    step = _steps(page()).split("</li>")[2]
    for words in (guide_page.SETUP_TITLE, guide_page.SIGN_IN_BUTTON, guide_page.NO_KEY_SAVED,
                  guide_page.SAVE_BUTTON, guide_page.SAVED_NOTE):
        assert f">{words}</span>" in step, words
    # No key, and nothing that looks like one, is drawn: only dots.
    assert "hydros_" not in step and "&bull;" in step
    # In order: sign in, the key box, the saved line.
    places = [step.index(words) for words in (
        f"mark'>{guide_page.SIGN_IN_BUTTON}</span>", f"mark'>{guide_page.SAVE_BUTTON}</span>",
        f"ok'>{guide_page.SAVED_NOTE}</span>")]
    assert places == sorted(places)


def test_first_step_sends_people_to_the_request_page_in_its_own_words():
    from hydros_mcp import request_page
    step = _steps(page()).split("</li>")[0]
    assert "href='/request'" in step
    for words in (request_page.REQUEST_TITLE, request_page.NOTE_LABEL):
        assert f">{words}</span>" in step, words
    assert f"mark'>{request_page.ASK_BUTTON}</span>" in step
    assert f"&ldquo;{request_page.SENT}&rdquo;" in step and f"&ldquo;{request_page.ON_THE_LIST}&rdquo;" in step
    # The words the guide quotes are what the request page itself shows.
    with TestClient(app_for(), base_url=BASE) as tc:
        asking = tc.get("/request").text
        assert f">{request_page.ASK_BUTTON}</button>" in asking and request_page.NOTE_LABEL in asking
        assert f"<h1>{request_page.REQUEST_TITLE}</h1>" in asking
        assert request_page.SENT in tc.get("/request?r=sent").text
        assert request_page.ON_THE_LIST in tc.get("/request?r=in").text
    text = page()
    assert f"<a href='/request'>{BASE}/request</a>" in text
    assert "https://reef.example.org/request" in page(base_url="https://reef.example.org/")


def test_connector_sketch_shows_this_servers_connector_address():
    step = _steps(page()).split("</li>")[3]
    assert f"<span class='box mono'>{BASE}/mcp</span>" in step
    assert "<span class=box>Hydros</span>" in step
    moved = _steps(page(base_url="https://reef.example.org/")).split("</li>")[3]
    assert "<span class='box mono'>https://reef.example.org/mcp</span>" in moved
    assert BASE not in moved
    # It says the assistant's own screens may differ, and which one has been tried.
    assert "Menus change" in step and "Only Claude has been tried from start to finish so far" in step


def test_connect_step_lists_each_assistant_and_only_ones_the_sign_in_accepts():
    from hydros_mcp import clients
    step = _steps(page()).split("</li>")[3]
    # id=connect: the "you're in" email links here for where each assistant keeps this.
    assert "<b id=connect>Add the connector in your assistant.</b>" in step
    assert len(guide_page.CONNECT) >= 6
    for known, name, way in guide_page.CONNECT:
        # A row is only ever for an assistant whose return address the sign-in accepts.
        assert known in clients.KNOWN, known
        assert f"<tr><th>{name}</th><td>{way}</td></tr>" in step, name
    for name in ("Claude", "ChatGPT", "Gemini", "Grok", "Perplexity", "Mistral"):
        assert f"<th>{name}" in step, name
    # The sign-in is the same everywhere, and nobody is asked for a client secret.
    assert "Leave any client ID or secret box empty" in step
    assert "sign in with the same Google account" in step
    # The table holds no links: nothing on the guide points at another site's sign-in.
    table = step.split("<table>")[1].split("</table>")[0]
    assert "<a " not in table and "href" not in table and "http" not in table


def test_guide_names_an_assistant_only_where_the_step_is_its_own():
    for over in ({}, {"write_tools": False}):
        text = page(**over)
        body = text.split("<h1>")[1]
        table = body.split("<p>Where to add it:</p>")[1].split("</table>")[0]
        rest = body.replace(table, "")
        # Outside the table of assistants: the list of what you need, and the one line
        # that says which assistant has been tried.
        assert rest.count("Claude") == 2, rest.count("Claude")
        assert "Anthropic" not in text
        assert "your assistant" in rest


def test_guide_follows_the_write_tools_setting():
    on = page()
    assert "Letting your assistant change things" in on and "this server has no switch of its own" in on
    assert "this device key is read-only" in on
    # The switch is gone: the key's access is the whole choice.
    for words in ("Allow changes", "Switch changes off", "unticked", "Changes are switched off"):
        assert words not in on, words
    off = page(write_tools=False)
    assert "This server only reads" in off
    for words in ("Letting your assistant change things", "write access", "this device key is read-only",
                  "no switch of its own"):
        assert words not in off, words
    # Either way Read only is named; only a server that changes things offers the other kind.
    assert "<b>Read only</b>" in on and "<b>Read only</b>" in off
    assert "If the key you made in step 2 is <b>Read only</b>" in on


def test_guide_quotes_what_the_server_really_says():
    """The guide repeats button names and messages from other modules. If one of
    them changes there, change it in guide_page.py too."""
    package = files("hydros_mcp")
    for module, quotes in guide_page.QUOTED.items():
        source = package.joinpath(module).read_text()
        for words in quotes:
            assert words in source, f"{module} no longer says {words!r}; update guide_page.py"
    text = page()
    for quotes in guide_page.QUOTED.values():
        for words in quotes:
            assert words in text, words


def test_guide_shows_no_personal_or_deployment_details():
    text = page()
    for secret in (OWNER, "friend@example.com", PROVIDER, DEVICE, "s" * 48, "test-secret",
                   "test.apps.googleusercontent.com"):
        assert secret not in text


def test_guide_links_to_the_issues_page_of_the_source():
    assert f"href='{DEFAULT_SOURCE_URL}/issues'" in page()
    assert "https://github.com/someone/hydros-mcp/issues" in page(source_url="https://github.com/someone/hydros-mcp/")


def test_guide_only_on_the_signed_in_server():
    local = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                     host="127.0.0.1", storage="memory")
    with TestClient(create_server(local).http_app(path=MCP_PATH, stateless_http=True)) as tc:
        assert tc.get("/guide").status_code == 404
        # No guide, so none of its pictures either.
        for shot in guide_page.SHOTS.values():
            assert tc.get(shot.path).status_code == 404, shot.path
