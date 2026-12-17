"""The setup guide's pieces, shown inside the app page's wizard, and its pictures.

The guide used to be its own page at /guide. Its steps are now the wizard on
the app page (/), and /guide leads there. These tests check that what the
wizard shows from guide_page.py is in step with the server it describes.
"""

from __future__ import annotations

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
            assert shot.path.startswith("/guide/app-") and shot.path.endswith(".png")
            resp = tc.get(shot.path, headers={"cookie": "hydros_session=anything"}, follow_redirects=False)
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


def test_key_step_shows_each_app_screen_in_order():
    shots = guide_page.SHOTS
    for over in ({}, {"write_tools": False}):
        text = key_step(**over)
        assert _pictures(text) == [shots[k].path.removeprefix("/guide/")
                                   for k in ("menu", "manage", "add", "provider", "form")]
        for shot in shots.values():
            tag = text.split(f"<img src='{shot.path}'")[1].split(">")[0]
            height = round(shot.height * guide_page.SHOT_WIDTH / shot.width)
            assert f"width={guide_page.SHOT_WIDTH} height={height} " in tag, shot.file
            assert "loading=lazy" in tag
            # Words for someone who can't see the picture; no caption under it.
            alt = tag.split("alt='")[1].split("'")[0]
            assert len(alt) > 20 and "<" not in alt, shot.file
        assert "<figcaption>" not in text
        # One slide per screen, each with its words above its picture.
        slides = text.split("<ol class=slides>")[1].split("</ol>")[0]
        assert slides.count("<li class=slide>") == 5
        order = ["<b>Device Properties</b>", shots["menu"].path, "<b>Manage Device Keys</b>",
                 shots["manage"].path, "<b>+</b>", shots["add"].path, "HYDROS MCP</b>",
                 shots["provider"].path, "<b>Issue Key</b>", shots["form"].path]
        places = [slides.index(words) for words in order]
        assert places == sorted(places), order
        # Pictures come only from the server's own address.
        for other in ("http://", "https://", "//"):
            assert f"src='{other}" not in text and f'src="{other}' not in text
        # The slides come before the box for the key.
        assert text.index("<ol class=slides>") < text.index("name=device_key")


def test_pictures_naming_this_projects_provider_are_left_out_for_another_one():
    shots = guide_page.SHOTS
    ours = [shots[k].path.removeprefix("/guide/") for k in ("provider", "form")]
    app_only = [shots[k].path.removeprefix("/guide/") for k in ("menu", "manage", "add")]
    assert _pictures(key_step(provider_name="  HYDROS   MCP ")) == app_only + ours
    for name in ("Reef Helper", ""):
        text = key_step(provider_name=name)
        assert _pictures(text) == app_only, name
        # The words for those screens stay, as slides of their own.
        assert text.split("<ol class=slides>")[1].count("<li class=slide>") == 5
        assert "<b>Issue Key</b>" in text
    # Only those two name a provider at all.
    for key, shot in shots.items():
        assert ("HYDROS MCP" in shot.alt) == (key in ("provider", "form")), key


def test_key_step_names_the_provider_the_app_lists(monkeypatch):
    assert "Pick <b>HYDROS MCP</b>" in key_step()
    named = key_step(provider_name="  Reef   Helper <b>  ")
    assert "Pick <b>Reef Helper &lt;b&gt;</b>" in named and "HYDROS MCP</b>" not in named
    assert "Pick this server's provider" in key_step(provider_name="")

    monkeypatch.setenv("HYDROS_PROVIDER_KEY", PROVIDER)
    monkeypatch.delenv("PROVIDER_NAME", raising=False)
    assert Settings.from_env().provider_name == "HYDROS MCP"
    monkeypatch.setenv("PROVIDER_NAME", "  Reef Helper ")
    assert Settings.from_env().provider_name == "Reef Helper"
    monkeypatch.setenv("PROVIDER_NAME", "")
    assert Settings.from_env().provider_name == ""


def test_key_step_offers_both_kinds_of_key_only_where_the_server_can_change_things():
    on = key_step()
    assert "<b>Read only</b>" in on and "<b>Read &amp; write</b>" in on
    assert "What can write access do?" in on
    section = on.split("What can write access do?</summary>")[1].split("</details>")[0]
    for words in (guide_page._CAN_CHANGE, "Never schedules or settings",
                  "without the controller's usual safety checks", "A key's access can't change"):
        assert words in section, words
    off = key_step(write_tools=False)
    assert "Choose <b>Read only</b>" in off
    for words in ("Read &amp; write", "What can write access do?", "write access"):
        assert words not in off, words


def test_sketches_are_drawings_and_nothing_in_them_works():
    for text in (connect_step(), key_step()):
        for sketch in text.split("<div class=sketch")[1:]:
            inside = sketch.split("</div>")[0]
            assert "<a " not in inside and "href" not in inside
            for tag in ("<form", "<input", "<button", "<select", "<textarea", "<img"):
                assert tag not in inside, tag


def test_connect_step_shows_this_servers_connector_address():
    step = connect_step()
    assert f"<p class=address><code>{BASE}/mcp</code></p>" in step
    assert f"<span class='box mono'>{BASE}/mcp</span>" in step
    assert "<span class=box>Hydros</span>" in step
    # Another domain is one setting, with or without a trailing slash.
    moved = guide_page.addresses(settings(base_url="https://reef.example.org/"))["connector"]
    assert moved == "https://reef.example.org/mcp"
    sketch = guide_page.connector_sketch(moved)
    assert "<span class='box mono'>https://reef.example.org/mcp</span>" in sketch and BASE not in sketch
    # It says the assistant's own screens may differ, and which one has been tried.
    assert "Menus change" in step and "Only Claude has been tried from start to finish so far" in step


def test_connect_step_lists_each_assistant_and_only_ones_the_sign_in_accepts():
    step = connect_step()
    assert len(guide_page.CONNECT) >= 6
    table = step.split("Where is it in my assistant?</summary>")[1].split("</table>")[0]
    for known, name, way in guide_page.CONNECT:
        # A row is only ever for an assistant whose return address the sign-in accepts.
        assert known in clients.KNOWN, known
        assert f"<tr><th>{name}</th><td>{way}</td></tr>" in table, name
    for name in ("Claude", "ChatGPT", "Gemini", "Grok", "Perplexity", "Mistral"):
        assert f"<th>{name}" in table, name
    # The sign-in is the same everywhere, and nobody is asked for a client secret.
    assert "Leave any client ID or secret empty" in step
    assert "sign in with <b>this same Google account</b>" in step
    # The table holds no links: nothing points at another site's sign-in.
    assert "<a " not in table and "href" not in table and "http" not in table


def test_the_wizard_names_an_assistant_only_where_the_step_is_its_own():
    for text in (connect_step(), connect_step(write_tools=False), key_step()):
        table = text.split("Where is it in my assistant?</summary>")[1].split("</table>")[0] \
            if "Where is it in my assistant?" in text else ""
        rest = text.replace(table, "")
        # Outside the table of assistants, only the line that says which one has been tried.
        assert rest.count("Claude") <= 1, rest.count("Claude")
        assert "Anthropic" not in text
        assert "your assistant" in rest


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
