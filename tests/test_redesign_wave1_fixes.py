"""Plan D wave-1 fixes (merge-gate review of D1-D3): the verdict colour stays on the verdict mark, sticky panels and
anchor targets clear the sticky top bar, the lens icon follows its button's text colour, the landing's points table
has headers, and the social preview is the v2 design. Fictional data only."""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path

from tests.test_web_pages import plain  # noqa: F401 - pytest fixture

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "joblens" / "web" / "static"
VERDICTS = ("strong", "partial", "gap")


def _rules(css: str) -> list[tuple[list[str], str]]:
    """(selectors, body) for every innermost rule; @media wrappers fall away because only brace-free bodies match."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [
        ([s.strip() for s in sel.split(",")], body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    ]


def _decl(body: str, prop: str) -> str | None:
    m = re.search(rf"(?:^|;)\s*{re.escape(prop)}\s*:\s*([^;]+)", body)
    return m.group(1).strip() if m else None


# ------------------------------------------------------------------------------------------------ I1 verdict scope


def test_verdict_colour_applies_only_to_the_verdict_mark():
    """A colour set on a bare .v-* class would paint any block carrying it orange/teal. Any rule whose subject carries
    a .v-* class and sets `color` must be the verdict mark itself: `.v.v-*`."""
    for name in ("app.css", "fit.css"):
        for selectors, body in _rules((STATIC / name).read_text()):
            if _decl(body, "color") is None:
                continue
            for sel in selectors:
                subject = re.split(r"[\s>+~]+", sel)[-1]
                if re.search(r"\.v-(?:strong|partial|gap)\b", subject):
                    assert subject.startswith(".v."), f"{name}: {sel} sets color on a non-verdict block"
    css = (STATIC / "app.css").read_text()
    for kind in VERDICTS:
        assert f".v.v-{kind} {{ color: var(--{kind}); }}" in css


def test_verdict_classes_live_only_on_the_verdict_mark(plain):  # noqa: F811
    """The v2 contract the scope rule above protects (RA-17: replaces the v1 guard that a planted comment kept alive):
    every element in every template that carries a verdict class (v-strong / v-partial / v-gap / v-{{ ... }}) is the
    verdict mark itself, i.e. also carries the class `v`; and the verdict macros (the only sources) emit
    `class="v v-..."`. No template comment may carry v1 block markup."""
    templates_dir = ROOT / "joblens" / "web" / "templates"
    found = 0
    for f in sorted(templates_dir.rglob("*.html")):
        src = f.read_text()
        assert "reqcard" not in src and '<article class="v-gap' not in src, f.name
        for cls in re.findall(r'class="([^"]*)"', src):
            tokens = cls.split()
            if any(re.fullmatch(r"v-(?:strong|partial|gap|\{\{.*)", t) for t in tokens):
                assert "v" in tokens, f"{f.name}: bare verdict class on a block: {cls}"
                found += 1
    assert found >= 1  # the verdict() macro (D11 deleted the duplicate vmark())
    macros = (templates_dir / "_macros.html").read_text()
    assert 'class="v v-{{ kind }}"' in macros


# ------------------------------------------------------------------------------------------------ I2 sticky offsets


def test_sticky_panels_and_anchor_targets_clear_the_top_bar():
    app = (STATIC / "app.css").read_text()
    fit = (STATIC / "fit.css").read_text()
    root = next(body for sels, body in _rules(app) if sels == [":root"] and "--bar-h" in body)
    assert _decl(root, "--bar-h") == "64px"
    assert re.search(r"@media \(max-width: 600px\) \{[^@]*:root \{ --bar-h: 56px; \}", app)
    assert re.search(r"\.topbar-inner \{[^}]*min-height: var\(--bar-h\)", app)
    html = [body for sels, body in _rules(app) if sels == ["html"]]
    assert any(_decl(b, "scroll-padding-top") == "calc(var(--bar-h) + 8px)" for b in html)
    offset = "calc(var(--bar-h) + var(--s4))"
    # the sticky .filters sidebar is gone (layout pass R1: one filter row above the results, not sticky)
    assert ".filters {" not in app
    for css, selector in ((fit, ".side"), (app, ".detail-desc")):
        sticky = [b for sels, b in _rules(css) if selector in sels and _decl(b, "position") == "sticky"]
        assert sticky and all(_decl(b, "top") == offset for b in sticky), selector
    desc = next(b for sels, b in _rules(app) if ".detail-desc" in sels and _decl(b, "position") == "sticky")
    assert _decl(desc, "max-height") == "calc(100vh - var(--bar-h) - 2rem)"


# ------------------------------------------------------------------------------------------------ icon on dark buttons


def test_lens_icon_inherits_the_button_text_colour():
    rules = _rules((STATIC / "app.css").read_text())
    assert any(".btn .icon-lens" in sels and _decl(b, "color") == "inherit" for sels, b in rules)


# ------------------------------------------------------------------------------------------------ M4 points table


def test_landing_points_table_has_column_headers_and_a_total_row_header(plain):  # noqa: F811
    page = plain.get("/").text
    table = page.split('<table class="points">', 1)[1].split("</table>", 1)[0]
    head = re.search(r'<thead class="visually-hidden">(.*?)</thead>', table, flags=re.S)
    assert head, "visually hidden <thead>"
    cols = re.findall(r'<th scope="col">([^<]+)</th>', head.group(1))
    assert cols == ["Signal", "What it measures", "Points"]
    # v3 (plan Task B): the per-row bar column moved into one stacked bar above the table, so Total spans 2 columns
    assert '<th scope="row" colspan="2">Total</th>' in table
    assert "<td colspan" not in table


# ------------------------------------------------------------------------------------------------ I3 social preview


def test_social_preview_is_the_v2_image_with_the_v2_words(plain):  # noqa: F811
    for path in (STATIC / "og.png", ROOT / "deploy" / "brand" / "og.png"):
        data = path.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", data[16:24]) == (1200, 630), path
        assert len(data) > 60_000, path  # a real capture, not a flat card
    assert (STATIC / "og.png").read_bytes() == (ROOT / "deploy" / "brand" / "og.png").read_bytes()
    head = plain.get("/").text.split("</head>", 1)[0]
    alts = re.findall(r'<meta (?:property|name)="(?:og|twitter):image:alt" content="([^"]+)"', head)
    assert len(alts) == 2 and alts[0] == alts[1]
    assert "ranked by the lines in your resume" in alts[0] and "one lens" not in alts[0].lower()
    assert re.search(r'property="og:image" content="[^"]*/static/og\.png\?v=', head)  # versioned via static()
    desc = json.loads((STATIC / "manifest.webmanifest").read_text())["description"]
    assert "ranked by the lines in your resume" in desc and "one lens" not in desc.lower()
    web = (ROOT / "docs" / "WEB.md").read_text()
    assert "is a capture of the landing hero" not in web and "og.png" in web
