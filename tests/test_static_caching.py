"""P9 S6 (Lighthouse): static assets are long-cached while dynamic pages stay no-store, and every page template keeps
the head/a11y basics Lighthouse checks (lang, meta description, viewport, font preloads that match app.css, labelled
form controls). Fictional data only."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.web import STATIC_DEFAULT, STATIC_IMMUTABLE, static_cache_control
from joblens.web import stats as web_stats

WEB = Path(__file__).resolve().parents[1] / "joblens" / "web"
TEMPLATES = WEB / "templates"
STATIC = WEB / "static"


@pytest.fixture
def client(tmp_path):
    web_stats.clear()
    settings = Settings(PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / "s.db")
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c


def test_cache_policy_rules():
    assert static_cache_control("app.css", b"v=1793323315") == STATIC_IMMUTABLE
    assert static_cache_control("app.js", b"x=1&v=2") == STATIC_IMMUTABLE
    assert static_cache_control("fonts/atkinson-next.woff2", b"") == STATIC_IMMUTABLE
    assert static_cache_control("app.css", b"") == STATIC_DEFAULT
    assert static_cache_control("og.png", b"version=1") == STATIC_DEFAULT
    assert "immutable" in STATIC_IMMUTABLE and "max-age=31536000" in STATIC_IMMUTABLE


def test_versioned_assets_from_the_page_are_immutable_and_page_is_no_store(client):
    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"  # dynamic HTML is never cached (S4)
    urls = re.findall(r'(?:href|src)="(/static/[^"]+\?v=[0-9a-f]+)"', page.text)  # sha256 prefix (DR-028)
    assert {u.split("?")[0] for u in urls} >= {"/static/app.css", "/static/app.js", "/static/htmx.min.js"}
    for url in urls:
        r = client.get(url)
        assert r.status_code == 200, url
        assert r.headers["cache-control"] == STATIC_IMMUTABLE, url


V2_FONTS = {"/static/fonts/atkinson-next.woff2", "/static/fonts/atkinson-mono.woff2"}  # DR-042


def test_fonts_are_immutable_and_preloads_match_css(client):
    """Type (DR-042, was DR-023): exactly two self-hosted OFL faces, Atkinson Hyperlegible Next (text) and Atkinson Hyperlegible
    Mono (line ids only), both preloaded and declared once each; nothing preloads the v1 faces (deleted in Task D11).
    Together they stay within the 50 KB font budget."""
    page = client.get("/").text
    preloads = re.findall(
        r'<link rel="preload" href="([^"]+)" as="font" type="font/woff2" crossorigin>', page
    )
    assert sorted(preloads) == sorted(V2_FONTS), "preload exactly the two v2 fonts"
    assert "optician" not in page.lower() and "atkinson-400" not in page and "atkinson-700" not in page
    css_fonts = {
        f"/static/{u}" for u in re.findall(r'url\("(fonts/[^"]+)"\)', (STATIC / "app.css").read_text())
    }
    assert css_fonts == V2_FONTS, "app.css declares only the two v2 faces"
    total = 0
    for href in V2_FONTS:
        data = (STATIC / href.removeprefix("/static/")).read_bytes()
        assert data[:4] == b"wOF2", href  # a real woff2, not an HTML error page or a TTF renamed
        total += len(data)
    assert total <= 50 * 1024, total
    for lic in ("OFL-atkinson-next.txt", "OFL-atkinson-mono.txt"):
        text = (STATIC / "fonts" / lic).read_text()
        assert "SIL OPEN FONT LICENSE Version 1.1" in text and "Reserved Font Name" in text, lic
    for href in preloads:
        assert href in css_fonts, f"{href} must equal an @font-face src or the font downloads twice"
        r = client.get(href)
        assert r.status_code == 200 and r.headers["cache-control"] == STATIC_IMMUTABLE
    for face in re.findall(r"@font-face\s*{[^}]*}", (STATIC / "app.css").read_text()):
        assert "font-display" in face


def test_dynamic_pages_and_errors_stay_no_store(client):
    for path in ("/", "/start", "/privacy", "/saved", "/no-such-page", "/healthz"):
        r = client.get(path)
        assert r.headers["cache-control"] == "no-store", path
    missing = client.get("/static/no-such-file.css")
    assert missing.status_code == 404 and missing.headers["cache-control"] == "no-store"


def test_base_head_basics():
    base = (TEMPLATES / "base.html").read_text()
    assert '<html lang="en">' in base
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in base
    assert '<meta name="description"' in base and "<title>" in base
    assert re.search(r"<script src=[^>]*htmx\.min\.js[^>]*defer", base)
    assert re.search(r"<script src=[^>]*app\.js[^>]*defer", base)
    assert "user-scalable=no" not in base and "maximum-scale" not in base


def _controls_without_label(html: str) -> list[str]:
    """Form controls (input/select/textarea, not hidden/submit) that have no label[for], wrapping label, aria-label
    or aria-labelledby. A template-level check: Jinja expressions inside ids are compared literally."""
    bad = []
    label_for = set(re.findall(r'<label[^>]*\bfor="([^"]+)"', html))
    for m in re.finditer(r"<(input|select|textarea)\b([^>]*)>", html):
        attrs = m.group(2)
        if re.search(r'type="(hidden|submit|button)"', attrs):
            continue
        if "aria-label" in attrs or "aria-labelledby" in attrs:
            continue
        idm = re.search(r'\bid="([^"]+)"', attrs)
        if idm and idm.group(1) in label_for:
            continue
        before = html[: m.start()]
        if before.rfind("<label") > before.rfind("</label>"):
            continue  # wrapped in a <label>
        bad.append(m.group(0)[:120])
    return bad


def test_label_checker_catches_unlabelled_controls():
    assert _controls_without_label('<input type="text" name="q">')
    assert _controls_without_label('<label for="a">A</label><select id="b"></select>')
    assert not _controls_without_label('<label for="a">A</label><input id="a">')
    assert not _controls_without_label('<label class="x"><input type="checkbox"> <span>Remote</span></label>')
    assert not _controls_without_label('<input type="hidden" name="x"><input aria-label="Search">')


@pytest.mark.parametrize("name", sorted(p.name for p in TEMPLATES.rglob("*.html")))
def test_template_form_controls_are_labelled(name):
    path = next(TEMPLATES.rglob(name))
    assert _controls_without_label(path.read_text()) == [], name
