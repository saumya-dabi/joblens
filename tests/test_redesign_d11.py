"""Plan D, Task D11 (DESIGN.md v2 "Cited"): the 500 page, the landing's AI-step opt-out before the upload (RD-D11-2),
the v1 fonts and classes gone (RD-D11-1, RA-24) and the phone feed title clamp (RD-B2 minor). The 404 and delete
contracts live in tests/test_redesign_pages.py. Fictional data only."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from joblens.config import Settings, get_settings
from joblens.main import create_app
from joblens.web import stats as web_stats
from tests.test_redesign_feed_cards import chrome, page_file, show, worst_case_demo  # noqa: F401 - fixtures
from tests.test_sample_feed import client  # noqa: F401 - pytest fixture
from tests.test_web_pages import RESUME

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "joblens" / "web" / "static"
TEMPLATES = ROOT / "joblens" / "web" / "templates"


def _main(html: str) -> str:
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def _app(tmp_path, name: str = "d11.db"):
    get_settings.cache_clear()
    web_stats.clear()
    settings = Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=tmp_path / name)
    return create_app(settings)


# ------------------------------------------------------------------------------------------------ 500


def test_500_says_something_broke_with_try_again_and_data_unchanged(tmp_path):
    """DESIGN.md states: 500 is "Something broke on our side" + "Try again" + "Your data is unchanged.": one heading,
    one sentence, at most two actions (Try again reloads the same page; the start is the second). No trace leaks, the
    page is noindex, and an API path still gets JSON."""
    app = _app(tmp_path)

    async def boom():  # a test-only route; production has no way to raise on purpose
        raise RuntimeError("fictional failure for the test")

    app.add_api_route("/d11-boom", boom)
    app.add_api_route("/api/d11-boom", boom)
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as c:
        r = c.get("/d11-boom?x=1")
        api = c.get("/api/d11-boom")
    get_settings.cache_clear()
    assert r.status_code == 500 and r.headers["content-type"].startswith("text/html")
    main = _main(r.text)
    assert re.search(r'<h1 class="h1" id="error-h">Something broke on our side</h1>', main)
    assert "Your data is unchanged." in main
    assert re.search(r'<a class="btn btn-primary" href="/d11-boom\?x=1">Try again</a>', main)
    assert re.search(r'<a class="btn btn-secondary" href="/">Go to the start</a>', main)
    assert len(re.findall(r'class="btn\b', main)) == 2  # at most two actions
    assert "fictional failure" not in r.text and "Traceback" not in r.text
    assert '<meta name="robots" content="noindex">' in r.text
    assert "chartmini" not in main and ">500<" not in main  # no big status code illustration (DESIGN: none)
    assert api.status_code == 500 and api.json() == {"detail": "Internal Server Error"}


def test_try_again_link_never_leaves_the_site():
    """The Try again href is the failing request's own path; a protocol-relative or backslash path can't turn it into
    a link to another host."""
    from joblens.web.router import _retry_href

    def req(path: str, query: str = ""):
        return SimpleNamespace(url=SimpleNamespace(path=path, query=query))

    assert _retry_href(req("/jobs/7", "p=3")) == "/jobs/7?p=3"
    assert _retry_href(req("/")) == "/"
    for bad in ("//evil.example/x", "/\\evil.example", "evil.example", ""):
        assert _retry_href(req(bad)) == "/", bad


# ------------------------------------------------------------------------------------------------ landing opt-out


def test_landing_ai_opt_out_comes_before_the_upload_and_posts_its_value(tmp_path, chrome):  # noqa: F811
    """RD-D11-2: the hero form auto-submits on file pick, so a visible "Use the AI step" switch (on by default, as on
    /start) comes before the upload control in DOM, tab and visual order at 1440 and 390, and the posted use_llm follows
    the switch: on -> the profile uses the AI step, off -> it doesn't (the value the browser really submits)."""
    app = _app(tmp_path)
    with TestClient(app, base_url="https://testserver") as c:
        html = c.get("/").text
    get_settings.cache_clear()
    form = html.split('<form class="actions" id="hero-upload"', 1)[1].split("</form>", 1)[0]
    assert 'type="hidden" name="use_llm" value="1"' not in form  # no silent opt-in any more
    sw = re.search(r'<input type="checkbox" name="use_llm" value="1" id="hero-use-llm" checked[^>]*>', form)
    assert sw and 'aria-describedby="hero-ai-help"' in sw.group(0)
    assert re.search(r'<span class="switch-label">Use the AI step</span>', form)
    assert 'id="hero-ai-help"' in form and "free AI provider" in form
    order = re.findall(r'<(?:input|a)\b[^>]*\b(?:id="([\w-]+)"|name="(file)"|href="([^"]+)")', form)
    names = [i or n or h for i, n, h in order]
    assert names.index("hero-use-llm") < names.index("file"), names
    assert form.find('name="use_llm" value="0"') < form.find(
        'id="hero-use-llm"'
    )  # hidden 0 first, the box wins

    f = page_file(html, tmp_path, "landing.html")
    posted = {}
    for w, h, mobile in ((1440, 900, False), (390, 844, True)):
        show(chrome, f, w, h, mobile=mobile)
        m = chrome.eval("""(() => {
          const row = document.querySelector('#hero-upload .ai-row').getBoundingClientRect();
          const up = document.querySelector('#hero-upload .upload-btn').getBoundingClientRect();
          const box = document.getElementById('hero-use-llm');
          const form = document.getElementById('hero-upload');
          const on = new FormData(form).getAll('use_llm');
          box.checked = false;
          const off = new FormData(form).getAll('use_llm');
          box.checked = true;
          return {rowBottom: row.bottom, rowH: row.height, upTop: up.top, on, off, w: document.documentElement.scrollWidth};
        })()""")
        assert m["rowBottom"] <= m["upTop"] + 0.5, (w, m)
        assert m["rowH"] <= 140, (w, m)  # a compact row, the hero stays calm
        assert m["w"] <= w, (w, m)
        posted = {"on": m["on"], "off": m["off"]}
    assert posted["on"] == ["0", "1"] and posted["off"] == ["0"], posted

    app = _app(tmp_path, "post.db")
    with TestClient(app, base_url="https://testserver") as c:
        for state, values in posted.items():
            c.cookies.clear()  # a fresh guest each time: the same resume in one session reuses its profile
            r = c.post(
                "/start",
                files={"file": ("fictional.txt", RESUME, "text/plain")},
                data={"use_llm": values},
                follow_redirects=False,
            )
            assert r.status_code == 303, (state, r.text[:300])
    get_settings.cache_clear()
    conn = sqlite3.connect(tmp_path / "post.db")
    stored = [row[0] for row in conn.execute("SELECT use_llm FROM profiles ORDER BY id")]
    conn.close()
    assert stored == [1, 0], stored


# ------------------------------------------------------------------------------------------------ v1 removal


V1_FONTS = ("optician-sans.woff2", "OPTICIAN-SANS-LICENSE.md", "atkinson-400.woff2", "atkinson-400i.woff2",
            "atkinson-700.woff2")  # fmt: skip
V1_CLASS_RULES = (
    ".room",
    ".vmark",
    ".chartmini",
    ".btn-danger",
    ".btn-link-danger",
    ".error-page",
    ".error-links",
)


def _top_level_single_class_blocks(css: str) -> dict[str, int]:
    """How many top-level (outside @media) rule blocks have exactly `.name` as their whole selector (a grouped
    `.menu-m, .acct { ... }` is a shared rule, not a second definition)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    top, i = [], 0
    while i < len(css):
        if css.startswith("@", i):
            j, depth = css.index("{", i) + 1, 1
            while depth:
                depth += {"{": 1, "}": -1}.get(css[j], 0)
                j += 1
            i = j
            continue
        top.append(css[i])
        i += 1
    counts: dict[str, int] = {}
    for prelude in re.findall(r"([^{}]+)\{[^{}]*\}", "".join(top)):
        sel = " ".join(prelude.split())
        if re.fullmatch(r"\.[\w-]+", sel):
            counts[sel] = counts.get(sel, 0) + 1
    return counts


def test_v1_fonts_classes_and_duplicate_blocks_are_gone():
    """RD-D11-1 / RA-24: the v1 faces (Optician Sans, Atkinson Hyperlegible) are deleted from the shipped static files
    (docs keep their own copies); no stylesheet keeps a v1-only class rule (the ink room, the vmark disc, the chart
    404, the "danger" buttons); each component is one block (icon button, chips, page head, tag, fresh, narrow)."""
    for name in V1_FONTS:
        assert not (STATIC / "fonts" / name).exists(), name
    assert sorted(p.name for p in (STATIC / "fonts").iterdir()) == [
        "OFL-atkinson-mono.txt", "OFL-public-sans.txt", "atkinson-mono.woff2", "public-sans.woff2",
    ]  # fmt: skip
    css = (STATIC / "app.css").read_text()
    fit = (STATIC / "fit.css").read_text()
    for sheet in (css, fit):
        for cls in V1_CLASS_RULES:
            assert not re.search(
                re.escape(cls) + r"(?![\w-])", re.sub(r"/\*.*?\*/", "", sheet, flags=re.S)
            ), cls
    assert ".chip[aria-pressed]" not in css  # filter chips are .fchip; the tag input's .chip is one block
    blocks = _top_level_single_class_blocks(css)
    dupes = {k: v for k, v in blocks.items() if v > 1}
    assert not dupes, dupes
    for name in (".icon-btn", ".chip", ".chips", ".page-head", ".tag", ".fresh", ".narrow"):
        assert blocks.get(name) == 1, name
    macros = (TEMPLATES / "_macros.html").read_text()
    assert "macro vmark" not in macros  # nothing called it; verdict() is the one mark
    for f in TEMPLATES.rglob("*.html"):
        src = f.read_text()
        for gone in ("btn-danger", "chartmini", "isn't on the chart", 'class="room', "vmark("):
            assert gone not in src, (f.name, gone)


# ------------------------------------------------------------------------------------------------ phone title clamp


LONG_TITLE = (
    "Senior Staff Product Manager, Payments Platform Reliability, Cross-Border Settlement and Merchant Risk "
    "Operations (Fictional)"
)


def test_phone_card_title_clamps_to_two_lines_and_keeps_the_budget(client, chrome, tmp_path):  # noqa: F811
    """RD-B2 minor: on phones a card title clamps to two lines, so a very long title can't push the worst-case card
    (checked, capped, several 60+ character gaps) past 240 px. The full title stays in the link (accessible name)."""
    html = worst_case_demo(client)
    html, n = re.subn(
        r'(<h3 class="title job-title" id="jt-\d+">\s*<a href="/jobs/\d+[^"]*"[^>]*>)[^<]+(</a>)',
        lambda m: m.group(1) + LONG_TITLE + m.group(2),
        html,
        count=3,
    )
    assert n == 3
    f = page_file(html, tmp_path, "feed-390-long.html")
    show(chrome, f, 390, 844, mobile=True)
    m = chrome.eval("""(() => [...document.querySelectorAll('.job')].slice(0, 3).map(c => {
        const a = c.querySelector('.title a');
        const cs = getComputedStyle(a);  // the 44 px target pad is padding, not a line of text
        return {h: c.getBoundingClientRect().height, lines: (a.getBoundingClientRect().height -
                parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom)) / parseFloat(cs.lineHeight),
                target: a.getBoundingClientRect().height, text: a.textContent.trim()};
      }))()""")
    for card in m:
        assert card["text"] == LONG_TITLE
        assert card["lines"] <= 2.05, m
        assert card["h"] <= 240, m
        assert card["target"] >= 43.5, m  # pre-sign-off B: the title link is a 44 px touch target


TITLE_70 = (
    "Senior Product Manager - New Product. Global Legal Tech SaaS. Remote."  # the V-3 card, 2 lines at 390
)


def test_phone_capped_card_with_a_two_line_title_and_wrapped_meta_keeps_the_budget(client, chrome, tmp_path):  # noqa: F811
    """Pre-sign-off V-3: a capped card with a two-line title (70 characters), a three-gap cap line and a meta row that
    wraps measured 257-260 px at 390. Every card stays <= 240 px: the cap line runs its tail inline and clamps to two
    lines, the title clamps to two lines."""
    html = worst_case_demo(client)
    html, n = re.subn(
        r'(<h3 class="title job-title" id="jt-\d+">\s*<a href="/jobs/\d+[^"]*"[^>]*>)[^<]+(</a>)',
        lambda m: m.group(1) + TITLE_70 + m.group(2),
        html,
    )
    assert n >= 10
    html = re.sub(
        r'(<p class="job-co">)[^<]*',
        r"\1Fictional Legal Tech Holdings International · San Francisco Bay Area, California, United States",
        html,
    )
    f = page_file(html, tmp_path, "feed-390-v3.html")
    show(chrome, f, 390, 844, mobile=True)
    m = chrome.eval("""(() => [...document.querySelectorAll('.job')].map(c => {
        const cap = c.querySelector('.line.cap'), cs = cap && getComputedStyle(cap);
        return {h: c.getBoundingClientRect().height, capLines: cap ? cap.getBoundingClientRect().height /
                parseFloat(cs.lineHeight) : 0, meta: c.querySelector('.meta').getBoundingClientRect().height};
      }))()""")
    assert any(c["capLines"] for c in m)
    for c in m:
        assert c["h"] <= 240, m
        assert c["capLines"] <= 2.05, m
