"""The project logo, served by the app itself.

The files live in the package (static/logo.svg and static/logo.png) so the
pages, the browser tab icon and the README all use the same two files and
nothing is loaded from another host. The routes are public and static: no
sign-in, no cookies, nothing read from the request.
"""

from __future__ import annotations

from importlib.resources import files

from starlette.requests import Request
from starlette.responses import Response

SVG_PATH = "/logo.svg"
PNG_PATH = "/logo.png"
PNG_SIZE = "512x512"

# Goes in every page's <head> (setup_page.render).
HEAD_LINKS = (
    f"<link rel=icon type='image/svg+xml' href='{SVG_PATH}'>"
    f"<link rel=icon type='image/png' sizes='{PNG_SIZE}' href='{PNG_PATH}'>"
    f"<link rel=apple-touch-icon href='{PNG_PATH}'>"
)
# Goes in front of every page's heading.
HEADER_IMG = f"<img src='{SVG_PATH}' width=48 height=48 alt=''>"

_HEADERS = {
    "Cache-Control": "public, max-age=86400",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
}


def _asset(name: str) -> bytes:
    return files("hydros_mcp").joinpath("static", name).read_bytes()


def add_brand_routes(mcp) -> None:
    svg = _asset("logo.svg")
    png = _asset("logo.png")

    @mcp.custom_route(SVG_PATH, methods=["GET"])
    async def logo_svg(_: Request) -> Response:
        return Response(svg, media_type="image/svg+xml", headers=_HEADERS)

    async def logo_png(_: Request) -> Response:
        return Response(png, media_type="image/png", headers=_HEADERS)

    # Browsers ask for /favicon.ico (and Apple devices for the touch icon) on
    # their own when a page doesn't name one, so answer those with the PNG too.
    for path in (PNG_PATH, "/favicon.ico", "/apple-touch-icon.png"):
        mcp.custom_route(path, methods=["GET"])(logo_png)
