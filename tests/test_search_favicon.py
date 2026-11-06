"""Google Search shows a favicon next to a result only when it can index the icon file (2026-11-06: joblens.club had
the default globe in Google results while the browser tab showed the J-loupe).

Live evidence on 2026-11-06: every icon URL was served with `X-Robots-Tag: noindex` by the Vercel header rules
(joblens.ops.vercel._robots_headers: `noindex` on everything outside PUBLIC_PATHS); Google's favicon service
(t3.gstatic.com/faviconV2) answered 404 for https://joblens.club while the portfolio, whose icons carry no robots
header, got its icon. Google's favicon guidelines list BMP, GIF, ICO, PNG, JPEG, PPM and TIFF, not SVG, and ask for a
stable favicon URL, but `static()` versioned every file by mtime, so each deploy changed the icon URLs.

Fixed by: icons exempt from the noindex rule (ICON_PATHS), a real multi-size ICO at /favicon.ico, and content-hash
`?v=` versions (unchanged bytes keep the same URL across deploys). Fictional data only.
"""

from __future__ import annotations

import io
import os
import re
import struct
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.ops import vercel
from joblens.ops.vercel import vercel_json
from joblens.web import router as web_router
from joblens.web import stats as web_stats
from tests.test_proxy_sync_config import _robots_values

ORIGIN = "https://abc-def.trycloudflare.com"


@pytest.fixture
def plain(tmp_path):
    web_stats.clear()
    settings = Settings(PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / "w.db")
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[dict[str, str]] = []

    def handle_starttag(self, tag, attrs):
        if tag == "link":
            self.links.append({k: v or "" for k, v in attrs})


def _icon_links(html: str) -> list[dict[str, str]]:
    p = _Links()
    p.feed(html.split("</head>", 1)[0])
    return [a for a in p.links if a.get("rel") in ("icon", "shortcut icon", "apple-touch-icon")]


def test_every_icon_the_homepage_names_is_indexable_at_the_edge(plain):
    """Googlebot-Image must be allowed to index the favicon file: no `noindex` on any icon URL the homepage links,
    nor on /favicon.ico or the root apple-touch paths (crawlers ask for those without reading the HTML)."""
    hrefs = [a["href"].split("?", 1)[0] for a in _icon_links(plain.get("/").text)]
    assert hrefs, "the homepage links no icon"
    cfg = vercel_json(ORIGIN)
    for path in [*hrefs, "/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"]:
        assert _robots_values(cfg, path) == ["all"], path
    assert set(hrefs) <= set(vercel.ICON_PATHS)


def test_icon_exemption_stays_narrow():
    """Only the icon files lose the noindex header: other static files and private pages keep it."""
    cfg = vercel_json(ORIGIN)
    for path in (
        "/static/app.css",
        "/static/og.png",
        "/static/favicon.svgx",
        "/static/icon-192.png/x",
        "/p/1/feed",
    ):
        assert _robots_values(cfg, path) == ["noindex"], path


def test_homepage_names_a_raster_icon_of_48px_or_more(plain):
    """Google Search supports BMP, GIF, ICO, PNG, JPEG, PPM and TIFF favicons (not SVG) and recommends more than 48 px:
    the homepage must link at least one PNG/ICO icon that is square and >= 48 px, served as an image."""
    from PIL import Image

    good = []
    for a in _icon_links(plain.get("/").text):
        r = plain.get(a["href"])
        assert r.status_code == 200, a["href"]
        if not r.headers["content-type"].startswith(
            ("image/png", "image/x-icon", "image/vnd.microsoft.icon")
        ):
            continue
        im = Image.open(io.BytesIO(r.content))
        sizes = im.info.get("sizes") or {im.size}
        if any(w == h and w >= 48 for w, h in sizes):
            good.append(a["href"])
    assert good, "no raster (PNG/ICO) icon of 48 px or more is linked"


def test_favicon_ico_is_a_real_multi_size_icon(plain):
    """/favicon.ico (asked for by crawlers and old browsers without reading the HTML) is an ICO, not an SVG."""
    from PIL import Image

    for method in ("get", "head"):
        r = getattr(plain, method)("/favicon.ico", follow_redirects=False)
        assert r.status_code == 200, method
        assert r.headers["content-type"] in ("image/x-icon", "image/vnd.microsoft.icon"), r.headers[
            "content-type"
        ]
    body = plain.get("/favicon.ico").content
    assert body[:4] == b"\x00\x00\x01\x00"  # ICONDIR: reserved 0, type 1 (icon)
    n = struct.unpack("<H", body[4:6])[0]
    sizes = {(body[6 + 16 * i] or 256, body[7 + 16 * i] or 256) for i in range(n)}
    assert {(16, 16), (32, 32), (48, 48)} <= sizes
    big = Image.open(io.BytesIO(body)).ico.getimage((48, 48)).convert("RGB")
    r, g, b = big.getpixel((24, 4))
    assert max(r, g, b) < 40  # the ink J-loupe tile, not a blank or white square
    links = _icon_links(plain.get("/").text)
    assert any(a["href"].startswith("/favicon.ico") for a in links), "the homepage should name /favicon.ico"


def test_static_versions_follow_the_bytes_not_the_mtime(tmp_path, monkeypatch):
    """`?v=` is a content hash: touching a file (every deploy writes fresh files) keeps its URL, editing it changes it.
    Google asks for a stable favicon URL; the old mtime version moved with every release."""
    monkeypatch.setattr(web_router, "STATIC_DIR", tmp_path)
    web_router._STATIC_VERSIONS.clear()
    f = tmp_path / "favicon-test.png"
    f.write_bytes(b"\x89PNG fictional bytes one")
    first = web_router._static_url("favicon-test.png")
    assert re.fullmatch(r"/static/favicon-test\.png\?v=[0-9a-f]{10}", first), first
    os.utime(f, (1_800_000_000, 1_800_000_000))  # same bytes, new mtime (a new release dir)
    web_router._STATIC_VERSIONS.clear()
    assert web_router._static_url("favicon-test.png") == first
    f.write_bytes(b"\x89PNG fictional bytes two")
    os.utime(f, (1_800_000_100, 1_800_000_100))
    assert web_router._static_url("favicon-test.png") != first  # a changed file gets a new URL at once
    assert web_router._static_url("missing.png") == "/static/missing.png?v=0"


def test_icon_urls_are_identical_across_two_app_starts(tmp_path):
    """Two processes (two releases) serving the same files render the same icon URLs."""
    hrefs = []
    for n in range(2):
        web_stats.clear()
        web_router._STATIC_VERSIONS.clear()
        settings = Settings(PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / f"w{n}.db")
        with TestClient(create_app(settings), base_url="https://testserver") as c:
            hrefs.append(sorted(a["href"] for a in _icon_links(c.get("/").text)))
    assert hrefs[0] == hrefs[1]
