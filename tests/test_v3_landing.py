"""v3 landing (lane B, plan Task B): the actions sit under the headline in one column, the hero shows a product window
(three compact ranked rows drawn with the real macros), the 100 points split as one stacked bar above the table, the
deep check as a three-step diagram, the sources as chips. Fictional data only."""

from __future__ import annotations

import re

import pytest

from joblens.match.jdfit.engine import CAP_MULTI_GAP, CAP_ONE_GAP
from joblens.web import stats as web_stats
from joblens.web import view
from tests.test_redesign_feed_cards import chrome, page_file, show  # noqa: F401 - fixtures
from tests.test_sample_feed import client  # noqa: F401 - pytest fixture

STATS = {  # fictional index sizes
    "open_jobs": 712408,
    "week_jobs": 201377,
    "countries": 234,
    "sources": ["ashby", "greenhouse", "lever"],
    "updated_at": None,
}


def _between(page: str, start: str, end: str) -> str:
    return page.split(start, 1)[1].split(end, 1)[0]


def _hero(page: str) -> str:
    return _between(page, '<section class="hero"', "</section>")


def _window(page: str) -> str:
    return _hero(page).split('<div class="hero-window"', 1)[1]


def test_hero_actions_sit_under_the_headline(client, chrome, tmp_path):  # noqa: F811
    """One column under the headline: h1, lede, the compact AI-step row, the two actions, the fine print, in DOM and
    visual order (RD-D11-2: the opt-out comes before the file input). At 1440 the product window sits to the right of
    that column and the whole hero (actions and window) is in the first 900 px; at 390 the window stacks under the
    fine print. No separate right-hand text column."""
    page = client.get("/").text
    hero = _hero(page)
    copy = _between(hero, '<div class="hero-copy">', '<div class="hero-window"')
    marks = [
        '<h1 id="hero-h">',
        '<p class="lede">',
        '<div class="ai-row">',
        'name="use_llm" value="1"',
        '<label class="upload-btn">',
        'name="file"',
        'href="/demo"',
        'id="hero-fine"',
    ]
    pos = [copy.find(m) for m in marks]
    assert -1 not in pos and pos == sorted(pos), dict(zip(marks, pos, strict=True))
    assert "hero-side" not in page and 'class="specimen"' not in page

    f = page_file(page, tmp_path, "landing-v3.html")
    for w, h, mobile in ((1440, 900, False), (390, 844, True)):
        show(chrome, f, w, h, mobile=mobile)
        m = chrome.eval("""(() => {
          const r = s => document.querySelector(s).getBoundingClientRect().toJSON();
          return {h1: r('#hero-h'), copy: r('.hero-copy'), lede: r('.hero-copy .lede'), ai: r('#hero-upload .ai-row'),
                  up: r('#hero-upload .upload-btn'), demo: r('#hero-upload a[href="/demo"]'), fine: r('#hero-fine'),
                  win: r('.hero-window'), sw: document.documentElement.scrollWidth};
        })()""")
        for k in ("lede", "ai", "up", "fine"):  # one column, starting at the headline's left edge
            assert abs(m[k]["left"] - m["h1"]["left"]) <= 1, (w, k, m)
        assert m["h1"]["bottom"] <= m["lede"]["top"] < m["ai"]["top"], (w, m)
        assert m["ai"]["bottom"] <= m["up"]["top"] + 0.5, (w, m)  # RD-D11-2 visual order
        assert (
            m["up"]["bottom"] <= m["fine"]["top"] + 0.5 and m["demo"]["bottom"] <= m["fine"]["top"] + 0.5
        ), (w, m)
        assert m["sw"] <= w, (w, m)
        if w == 1440:
            assert abs(m["demo"]["top"] - m["up"]["top"]) <= 1, m  # both actions side by side
            assert m["win"]["left"] >= m["copy"]["right"], m  # the window is the right-hand column
            assert m["win"]["top"] < m["lede"]["top"] and m["win"]["bottom"] <= h, m  # all in the first view
            assert m["fine"]["bottom"] <= h, m
        else:
            assert m["win"]["top"] >= m["fine"]["bottom"], m  # stacks under the actions
            assert abs(m["win"]["left"] - m["h1"]["left"]) <= 1, m


def test_hero_shows_a_product_window_with_three_rows(client):  # noqa: F811
    """The product window: role="group" (its tokens are interactive, so not role="img"), labelled as a fictional
    example, holding exactly three compact rows in feed order (shown score, best first): a checked row with a cited
    line and its [L4] token, a capped row with its gap line, and an estimate."""
    page = client.get("/").text
    win = _window(page)
    assert win.split(">", 1)[0] == ' role="group" aria-label="Example ranked feed, fictional"'
    rows = win.split('<li class="hw-row')[1:]
    assert len(rows) == 3
    tok = r'<a class="tok" href="#how" aria-describedby="pop-L4">\[L4\]</a>'
    checked = [r for r in rows if 'class="onescore-state is-checked"' in r and re.search(tok, r)]
    capped = [
        r
        for r in rows
        if 'class="onescore-capped"' in r
        and f'class="sbar-cap" style="left: {CAP_ONE_GAP}%"' in r
        and '<span class="v v-gap">' in r
        and f"Capped at {CAP_ONE_GAP}:" in r
        and "has no line in your resume." in r
    ]
    est = [r for r in rows if 'class="onescore-state is-estimate"' in r and "Closest overlap:" in r]
    assert len(checked) == len(capped) == len(est) == 1, rows
    assert '<span class="v v-strong">' in checked[0] and "<q>" in checked[0]
    nums = [
        int(m.group(1))
        for r in rows
        if (m := re.search(r'class="onescore-num" aria-hidden="true">(\d+)<', r))
    ]
    assert nums == sorted(nums, reverse=True), nums  # DR-037: checked rows best first, the estimate row last
    assert 'class="onescore-state is-estimate"' in rows[-1]
    cap = re.search(r'<p class="hw-caption">(.*?)</p>', win, re.S)
    assert cap and "Example" in cap.group(1) and "fictional" in cap.group(1) and "Alex Rivera" in cap.group(1)
    assert "<a " not in "".join(
        re.sub(r'<a class="tok"[^>]*>', "", r) for r in rows
    )  # only the tokens are links


def test_landing_has_no_null_meta(client):  # noqa: F811
    """Cards never print the two absence facts (spec R6), and the window copies the cards."""
    win = _window(client.get("/").text)
    assert "Applicants not shared" not in win and "Pay not stated" not in win
    assert "Remote · Remote" not in win


def test_points_band_has_one_stacked_bar(client):  # noqa: F811
    """#how: one stacked 100-point bar (seven segments in the signals' order, widths summing to 100%) above the
    points table, which stays for assistive tech; the deep-check note is a three-step diagram (requirement, cited
    line, points or cap) that still states both caps."""
    how = _between(client.get("/").text, '<section class="band" id="how"', "</section>")
    assert how.count('class="pbar-stack"') == 1
    assert '<div class="pbar-wrap" aria-hidden="true">' in how  # the table carries the same numbers
    bar = _between(how, '<div class="pbar-stack">', "</div>")
    segs = re.findall(r'<span class="pseg[^"]*" style="--w: ([\d.]+)%">', bar)
    weights = [w for _, _, w, _ in view.COMPONENTS]
    assert len(segs) == len(weights) == 7
    assert sum(float(s) for s in segs) == pytest.approx(100, abs=0.05)
    assert [float(s) for s in segs] == pytest.approx([100 * w / sum(weights) for w in weights], abs=0.01)
    assert how.find('class="pbar-stack"') < how.find('<table class="points">')
    table = _between(how, '<table class="points">', "</table>")
    assert table.count('<th scope="row">') == 7 and '<td class="pts">100</td>' in table
    steps = re.findall(r'<li class="dc-step">(.*?)</li>', how, re.S)
    assert len(steps) == 3, steps
    assert "requirement" in steps[0].lower() and "[L4]" in steps[1] and "cap" in steps[2].lower()
    assert f"caps the score at {CAP_ONE_GAP}" in how and f"cap it at {CAP_MULTI_GAP}" in how
    assert "deep-note" not in how


def test_sources_are_chips(client, monkeypatch):  # noqa: F811
    """The live source names render as a wrapped list of plain chips (not a run-on comma list), from the stats."""
    monkeypatch.setattr(web_stats, "index_stats", lambda conn, key="default": STATS)
    src = _between(client.get("/").text, 'aria-labelledby="src-h"', "</section>")
    chips = re.search(r'<ul class="src-chips"[^>]*>(.*?)</ul>', src, re.S)
    assert chips, src
    assert re.findall(r"<li>([^<]+)</li>", chips.group(1)) == ["Ashby", "Greenhouse", "Lever"]
    assert "Ashby, Greenhouse, Lever" not in src
    monkeypatch.setattr(web_stats, "index_stats", lambda conn, key="default": {**STATS, "sources": []})
    assert "src-chips" not in client.get("/").text


def test_compare_cards_are_equal_height(client, chrome, tmp_path):  # noqa: F811
    """ "Which is clearer, 1 or 2?": the two cards share one height at 1440 (subgrid rows), side by side; at 390 they
    stack. Option 2 is the real card: one score with the cap on its bar and two cited lines."""
    page = client.get("/").text
    clearer = _between(page, 'aria-labelledby="clearer-h"', "</section>")
    assert clearer.count('class="tok"') == 2 and "Score 69 out of 100, checked, capped at 69." in clearer
    f = page_file(page, tmp_path, "landing-v3-compare.html")
    for w, h, mobile in ((1440, 900, False), (390, 844, True)):
        show(chrome, f, w, h, mobile=mobile)
        m = chrome.eval("""(() => {
          const r = s => document.querySelector(s).getBoundingClientRect().toJSON();
          return {a: r('.compare .typical'), b: r('.compare .rescard'), sw: document.documentElement.scrollWidth};
        })()""")
        assert m["sw"] <= w, (w, m)
        if w == 1440:
            assert (
                abs(m["a"]["height"] - m["b"]["height"]) <= 1 and abs(m["a"]["top"] - m["b"]["top"]) <= 1
            ), m
        else:
            assert m["b"]["top"] >= m["a"]["bottom"], m


def test_window_example_label_and_capped_score_follow_the_cap(client):  # noqa: F811
    """Integration fixes (landing review minors 1 and 7): the capped example row shows the cap constant as its score
    (a changed CAP_ONE_GAP can never leave the number above or below its own cap tick), and the window header says it
    is an example right next to the fictional count, so "610 jobs match" never reads as a live number."""
    win = _window(client.get("/").text)
    head = re.search(r'<p class="hw-head">(.*?)</p>', win, re.S)
    assert head and "Example" in head.group(1), head
    capped = [r for r in win.split('<li class="hw-row')[1:] if 'class="onescore-capped"' in r]
    assert len(capped) == 1
    assert f'class="onescore-num" aria-hidden="true">{CAP_ONE_GAP}<' in capped[0]
