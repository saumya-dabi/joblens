"""Layout pass (2026-11-04, PLAN R1): one filter pill row at every width.

Fictional data only (the /demo persona and the test slice).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.test_redesign_feed_cards import chrome, page_file, show  # noqa: F401 - pytest fixture
from tests.test_sample_feed import client  # noqa: F401 - pytest fixture
from tests.test_web_pages import env  # noqa: F401 - pytest fixture


def _demo_feed(client, query: str = "") -> str:  # noqa: F811 - a TestClient, not the fixture
    client.cookies.clear()
    r = client.get("/demo", follow_redirects=False)
    pid = int(re.search(r"/p/(\d+)/feed", r.headers["location"]).group(1))
    return client.get(f"/p/{pid}/feed{query}").text


def test_pills_name_their_values_and_clear_all_shows_only_when_a_filter_is_on(client):  # noqa: F811
    off = _demo_feed(client)
    assert off.count('<form class="fbar"') == 1
    assert re.search(r'<a class="fp-clear"[^>]*data-fp-clear hidden', off)
    assert not re.search(r'class="fp-v">:', off)  # no value shown while nothing is on
    on = _demo_feed(client, "?age=7&min_fit=75&seniority=senior&seniority=lead&remote=1")
    vals = re.findall(r'class="fp-v">([^<]*)<', on)
    assert vals[:3] == [": 7 days", ": High only", ": Senior +1"], vals
    assert not re.search(r'<a class="fp-clear"[^>]*hidden', on)
    assert re.search(r'id="filter-count"[^>]*>4<span class="visually-hidden"> active</span>', on)
    # without JS every panel still submits (a visible Apply button the .js class hides), and so does the row itself
    # for Remote only, which has no panel (T6 review I5); with JS every panel has a Done button instead (I4)
    assert on.count('type="submit">Apply</button>') == 5
    assert on.count("data-fp-done>Done</button>") == 4


@pytest.mark.parametrize("w,h", [(1440, 900), (1280, 800), (1024, 768), (768, 1024)])
def test_every_filter_panel_stays_inside_the_viewport(client, chrome, tmp_path, w, h):  # noqa: F811
    """F1: the old "More filters" popover ran to x=1696 at 1440. Now each pill's panel opens under it and stays
    inside the viewport; opening one closes the others."""
    f = page_file(_demo_feed(client), tmp_path, f"feed-{w}.html")
    show(chrome, f, w, h, mobile=w < 1061, touch=w < 1061)
    m = chrome.eval("""(async () => {
      const vw = document.documentElement.clientWidth, out = [];
      for (const key of ['age', 'min_fit', 'seniority', 'source']) {
        document.querySelector(`details.fp[data-fp="${key}"] > summary`).click();
        await new Promise(r => setTimeout(r, 150));
        const p = document.querySelector(`details.fp[data-fp="${key}"] .fp-panel`).getBoundingClientRect();
        out.push({ key, left: p.left, right: p.right, open: document.querySelectorAll('details.fp[open]').length,
                   scrollW: document.documentElement.scrollWidth });
      }
      return { vw, out };
    })()""")
    for p in m["out"]:
        assert p["left"] >= 0 and p["right"] <= m["vw"], p
        assert p["open"] == 1, p
        assert p["scrollW"] <= m["vw"], p


@pytest.mark.parametrize("w,h", [(390, 844), (320, 640)])
def test_phone_all_filters_sheet_is_fixed_with_its_footer_on_screen(client, chrome, tmp_path, w, h):  # noqa: F811
    f = page_file(_demo_feed(client), tmp_path, f"sheet-{w}.html")
    show(chrome, f, w, h, mobile=True, touch=True)
    m = chrome.eval("""(async () => {
      document.querySelector('.fp-all').click();
      await new Promise(r => setTimeout(r, 300));
      const s = document.querySelector('.fbar-pills'), foot = document.querySelector('.fsheet-foot');
      const sb = s.getBoundingClientRect(), fb = foot.getBoundingClientRect();
      const before = { pos: getComputedStyle(s).position, top: sb.top, bottom: sb.bottom, footTop: fb.top,
                       footBottom: fb.bottom, open: document.querySelectorAll('details.fp[open]').length,
                       expanded: document.querySelector('.fp-all').getAttribute('aria-expanded'),
                       scrollW: document.documentElement.scrollWidth };
      document.querySelector('[data-fsheet-close]').click();
      await new Promise(r => setTimeout(r, 100));
      return { before, afterOpen: document.querySelectorAll('details.fp[open]').length,
               afterSheet: document.querySelector('form.fbar').classList.contains('is-sheet'), vh: innerHeight };
    })()""")
    b = m["before"]
    assert b["pos"] == "fixed" and b["expanded"] == "true" and b["open"] == 4, b
    assert b["top"] >= 0 and abs(b["bottom"] - m["vh"]) <= 1, b
    assert 0 < b["footTop"] < b["footBottom"] <= m["vh"] + 1, b
    assert b["scrollW"] <= w, b
    assert m["afterOpen"] == 0 and not m["afterSheet"], m


def test_picking_a_radio_names_the_value_on_the_pill_and_closes_its_panel(client, chrome, tmp_path):  # noqa: F811
    html = _demo_feed(client).replace(
        'hx-get="', 'data-hx-off="'
    )  # no server behind the file: keep the form put
    f = page_file(html, tmp_path, "pick.html")
    show(chrome, f, 1280, 800, mobile=False)
    m = chrome.eval("""(async () => {
      const d = document.querySelector('details.fp[data-fp="age"]');
      d.querySelector('summary').click();
      await new Promise(r => setTimeout(r, 100));
      const input = d.querySelector('input[value="7"]');
      input.closest('.fopt').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
      input.checked = true;
      input.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise(r => setTimeout(r, 100));
      return { open: d.open, value: d.querySelector('.fp-v').textContent, on: d.hasAttribute('data-on'),
               clear: !document.querySelector('.fp-clear').hidden,
               focus: document.activeElement === d.querySelector('summary') };
    })()""")
    assert m == {"open": False, "value": ": 7 days", "on": True, "clear": True, "focus": True}, m


def _job_url(client) -> str:  # noqa: F811 - a TestClient, not the fixture
    html = _demo_feed(client)
    return re.search(r'href="(/jobs/\d+\?p=\d+)"', html).group(1)


@pytest.mark.parametrize("w,h", [(390, 844), (320, 640)])
def test_phone_job_page_meta_starts_in_its_column_and_panels_use_one_inset(client, chrome, tmp_path, w, h):  # noqa: F811
    """F6: the meta row's dot strip no longer paints left of the page (x=-6 at <= 412); panels keep one 16 px inset on
    phones; Apply and Save share one row at 390."""
    f = page_file(client.get(_job_url(client)).text, tmp_path, f"job-{w}.html")
    show(chrome, f, w, h, mobile=True, touch=True)
    m = chrome.eval("""(() => {
      const col = document.querySelector('.jobhead > div:first-child');
      const acts = [...document.querySelectorAll('.jobhead .actions > .btn, .jobhead .actions .save-form > *')]
        .filter(e => e.offsetParent).map(e => e.getBoundingClientRect().top);
      return { clip: getComputedStyle(col).overflowX, colLeft: col.getBoundingClientRect().left,
               pads: [...document.querySelectorAll('.job-page .report-main > .panel')].map(p => getComputedStyle(p).paddingLeft),
               acts, scrollW: document.documentElement.scrollWidth };
    })()""")
    assert m["clip"] == "clip" and m["colLeft"] >= 0, m
    assert m["pads"] and all(p == "16px" for p in m["pads"]), m
    assert m["scrollW"] <= w, m
    if w >= 360:
        assert len(m["acts"]) == 2 and abs(m["acts"][0] - m["acts"][1]) < 1, m


def test_tablet_job_page_keeps_the_rail_beside_the_posting(client, chrome, tmp_path):  # noqa: F811
    f = page_file(client.get(_job_url(client)).text, tmp_path, "job-1024.html")
    show(chrome, f, 1024, 768, mobile=False)
    m = chrome.eval("""(() => { const a = document.querySelector('.report-main').getBoundingClientRect(),
      b = document.querySelector('.rail').getBoundingClientRect(); return { mainR: a.right, railL: b.left, railT: b.top, mainT: a.top }; })()""")
    assert m["railL"] > m["mainR"] and abs(m["railT"] - m["mainT"]) < 1, m


def test_start_aside_lines_up_with_the_upload_panel_and_the_button_never_wraps(client, chrome, tmp_path):  # noqa: F811
    """F7: at 1440 the aside's heading starts on the upload panel's first line; at 320 "Upload your resume" stays one
    line (52 px, the btn-lg height)."""
    html = client.get("/start").text
    f = page_file(html, tmp_path, "start.html")
    show(chrome, f, 1440, 900, mobile=False)
    js = """(() => { const a = document.querySelector('.start-aside').firstElementChild.getBoundingClientRect().top,
      u = document.querySelector('.upload').firstElementChild.getBoundingClientRect().top,
      b = document.querySelector('.upload-btn').getBoundingClientRect(); return { a, u, h: b.height }; })()"""
    m = chrome.eval(js)
    assert abs(m["a"] - m["u"]) <= 4, m
    show(chrome, f, 320, 640, mobile=True, touch=True)
    m = chrome.eval(js)
    assert m["h"] <= 53, m


def test_fit_start_page_is_one_centred_column(client, chrome, tmp_path):  # noqa: F811
    """F2: crumbs, head and form of the "Full fit report" start page share one centred column."""
    path, _, q = _job_url(client).partition("?")
    f = page_file(client.get(f"{path}/fit?{q}").text, tmp_path, "fit-start.html")
    show(chrome, f, 1440, 900, mobile=False)
    m = chrome.eval("""(() => [...document.querySelectorAll('.fit-page .crumbs, .fit-head, .fit-start')].map(e => {
      const b = e.getBoundingClientRect(); return [Math.round(b.left), Math.round(innerWidth - b.right)]; }))()""")
    assert len(m) == 3 and len({tuple(x) for x in m}) == 1, m
    assert abs(m[0][0] - m[0][1]) <= 16, m  # centred (the scrollbar may take a few px)


def test_profile_columns_match_and_page_head_buttons_sit_level_with_the_title(client, chrome, tmp_path):  # noqa: F811
    """F8: two equal profile columns whose first fields start on one line; F9: the page head's side button is
    top-aligned with the h1 (it drifted with the lede's wrap)."""
    html = _demo_feed(client)
    pid = re.search(r'href="/p/(\d+)"', html).group(1)
    f = page_file(client.get(f"/p/{pid}").text, tmp_path, "profile.html")
    show(chrome, f, 1440, 900, mobile=False)
    m = chrome.eval("""(() => ({
      cols: [...document.querySelectorAll('.profile-grid > .panel')].map(x => [Math.round(x.getBoundingClientRect().width),
             Math.round(x.querySelector('.field label').getBoundingClientRect().top)]),
      h1: document.querySelector('.pagehead .h1').getBoundingClientRect().top,
      btn: document.querySelector('.pagehead-side .btn').getBoundingClientRect().top }))()""")
    (w1, t1), (w2, t2) = m["cols"]
    assert w1 == w2 and abs(t1 - t2) <= 2, m
    assert abs(m["h1"] - m["btn"]) <= 2, m


def test_phone_page_heads_stay_compact(client, chrome, tmp_path):  # noqa: F811
    """T6 regression: the desktop flex-basis for the page head's text column must not apply when the head stacks
    (<= 600 px), where it became a 448 px tall blank between the h1 and its side button."""
    html = _demo_feed(client)
    pid = re.search(r'href="/p/(\d+)"', html).group(1)
    f = page_file(client.get(f"/p/{pid}").text, tmp_path, "profile-phone.html")
    for w, h in ((320, 640), (390, 844)):
        show(chrome, f, w, h, mobile=True)
        hh = chrome.eval("document.querySelector('.pagehead').getBoundingClientRect().height")
        assert hh < 200, (w, hh)


def test_arrow_keys_move_through_a_radio_panel_without_closing_it(client, chrome, tmp_path):  # noqa: F811
    """T6 review I1: arrow keys in a radio group fire change; only a pointer pick closes the panel."""
    html = _demo_feed(client).replace('hx-get="', 'data-hx-off="')
    f = page_file(html, tmp_path, "keys.html")
    show(chrome, f, 1280, 800, mobile=False)
    m = chrome.eval("""(async () => {
      const d = document.querySelector('details.fp[data-fp="min_fit"]');
      d.querySelector('summary').click();
      await new Promise(r => setTimeout(r, 100));
      const input = d.querySelector('input[value="60"]');
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
      input.checked = true;
      input.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise(r => setTimeout(r, 100));
      return { open: d.open, value: d.querySelector('.fp-v').textContent };
    })()""")
    assert m == {"open": True, "value": ": Medium or high"}, m


@pytest.mark.parametrize("w,h", [(1024, 768), (768, 1024)])
def test_without_js_the_source_panel_opens_inside_the_viewport(client, chrome, tmp_path, w, h):  # noqa: F811
    """T6 review I6: the wide Source panel opens leftwards from its pill in CSS alone (the JS clamp is a refinement)."""
    html = re.sub(r"<script[^>]*app\.js[^>]*></script>", "", _demo_feed(client))
    f = page_file(html, tmp_path, f"nojs-{w}.html")
    show(chrome, f, w, h, mobile=True, touch=True)
    m = chrome.eval("""(() => {
      document.documentElement.classList.remove('js');
      const d = document.querySelector('details.fp[data-fp="source"]'); d.open = true;
      const p = d.querySelector('.fp-panel').getBoundingClientRect();
      return { left: p.left, right: p.right, vw: document.documentElement.clientWidth,
               apply: getComputedStyle(document.querySelector('.fp-apply')).display };
    })()""")
    assert m["left"] >= 0 and m["right"] <= m["vw"], m
    assert m["apply"] != "none", m


@pytest.mark.parametrize("w,h", [(390, 844), (360, 780)])
def test_a_saved_jobs_actions_do_not_overlap_on_phones(client, chrome, tmp_path, w, h):  # noqa: F811
    """T6 review I2: "Saved · Interview" is wider than "Save"; sharing a row would squeeze Apply to ~170 px and wrap its
    label over three lines, so Apply takes its own full row and keeps one line."""
    html = client.get(_job_url(client)).text
    html = re.sub(
        r'<(button|a) class="btn btn-secondary[^"]*"([^>]*)>Save</\1>',
        r'<a class="btn btn-secondary btn-saved" href="/tracker">Saved · Interview</a>',
        html,
        count=1,
    )
    assert "btn-saved" in html
    f = page_file(html, tmp_path, f"saved-job-{w}.html")
    show(chrome, f, w, h, mobile=True, touch=True)
    m = chrome.eval("""(() => [...document.querySelectorAll('.jobhead .actions > *')].map(e => {
      const b = (e.querySelector('.btn') || e).getBoundingClientRect(), c = e.querySelector('.btn') || e;
      return [Math.round(b.left), Math.round(b.right), Math.round(b.top), c.scrollWidth <= c.clientWidth + 1,
              Math.round(b.height)]; }))()""")
    assert len(m) >= 2, m
    (_l1, r1, t1, fit1, h1), (l2, _r2, t2, fit2, _h2) = m[0], m[1]
    assert fit1 and fit2, m
    assert r1 <= l2 or t2 > t1, m  # side by side without overlap, or stacked
    assert h1 <= 52, m  # Apply's label on one line


def test_tab_stays_inside_the_open_filters_sheet(client, chrome, tmp_path):  # noqa: F811
    """T6 re-review: the sheet is aria-modal while open, so Tab from its last control wraps to its first."""
    f = page_file(_demo_feed(client), tmp_path, "trap.html")
    show(chrome, f, 390, 844, mobile=True, touch=True)
    m = chrome.eval("""(async () => {
      document.querySelector('.fp-all').click();
      await new Promise(r => setTimeout(r, 300));
      const sheet = document.querySelector('.fbar-pills');
      const close = document.querySelector('[data-fsheet-close]'); close.focus();
      const ev = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
      close.dispatchEvent(ev);
      return { prevented: ev.defaultPrevented, inside: sheet.contains(document.activeElement),
               role: sheet.getAttribute('role'), modal: sheet.getAttribute('aria-modal') };
    })()""")
    assert m == {"prevented": True, "inside": True, "role": "dialog", "modal": "true"}, m


@pytest.mark.parametrize("w,h", [(320, 640), (390, 844)])
def test_each_phone_filter_sheet_keeps_its_done_button_on_screen(client, chrome, tmp_path, w, h):  # noqa: F811
    """T6 review I4: every single-filter sheet has a close control, and a long list (Source at 320) scrolls under it."""
    f = page_file(_demo_feed(client), tmp_path, f"done-{w}.html")
    show(chrome, f, w, h, mobile=True, touch=True)
    m = chrome.eval("""(async () => {
      const out = {};
      for (const key of ['age', 'min_fit', 'seniority', 'source']) {
        const d = document.querySelector(`details.fp[data-fp="${key}"]`);
        d.querySelector('summary').click();
        await new Promise(r => setTimeout(r, 150));
        const b = d.querySelector('[data-fp-done]').getBoundingClientRect();
        out[key] = [Math.round(b.top), Math.round(b.bottom), Math.round(b.width)];
        d.open = false;
      }
      return { out, vh: innerHeight, vw: document.documentElement.clientWidth };
    })()""")
    for key, (top, bottom, width) in m["out"].items():
        assert 0 < top < bottom <= m["vh"] and width >= m["vw"] - 48, (key, m)


def test_capped_count_never_wraps_alone_on_phones():
    """Follow-up: "· 5 capped" wrapped onto its own line at 390 px. "weak" and "capped" now share one no-wrap group."""
    import re as _re

    from joblens.web.router import templates as _t

    html = _t.env.get_template("partials/deep_check.html").render(
        deep={
            "status": "done",
            "fits": {1: {}, 2: {}},
            "n_done": 2,
            "n_total": 2,
            "counts": {"r80": 0, "r60": 1, "r_low": 1, "capped": 5, "fallback": 0},
            "trial": {"is_guest": False, "allowed": True, "remaining": None},
        },
        profile_id=7,
        ids="1,2",
        use_llm=True,
    )
    tail = _re.search(r'<span class="tally-tail">(.*?)</span></p>', html, _re.S).group(1)
    assert "weak" in tail and "capped" in tail and 'class="sep"' in tail
    css = (Path(__file__).resolve().parents[1] / "joblens" / "web" / "static" / "app.css").read_text()
    assert (
        ".deep-row .tally > span { white-space: nowrap; }" in css
    )  # the group is a direct child, so it never splits


def test_feed_shows_the_free_check_meter_once(env):  # noqa: F811
    """Follow-up: the guest feed read "3 left" twice (top bar + deep-check box). The box keeps the live meter; the top
    bar drops it on the feed only (other pages still show it)."""
    web, pid = env
    feed = web.get(f"/p/{pid}/feed").text
    assert feed.count('<p class="meter">') == 1
    header = feed.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]
    assert 'class="meter"' not in header
    assert 'class="meter"' in feed.split('id="deep-check"', 1)[1]


# ----------------------------------------------------------------------------------------------- final sweep (S1)
# Saumya 2026-11-05: "the save button in feed is overlapping with the title in case of long title". The 2026-11-04
# pass measured viewport overflow, clipped text and target sizes only; nothing compared one element's box with
# another's, and the demo titles were short. These tests put the longest real-world shapes into the cards (a title
# that fills every line to the right edge, an unbroken 60+ character token) and require that no glyph of the title
# sits under the Save control and nothing leaves the card.

LONG_TITLES = [
    "Senior Product Manager, Payments Platform and Merchant Experience (Cross-Border, APAC) - Bengaluru",
    "Principal Software Development Engineer in Test II - Distributed Storage Infrastructure Reliability",
    "Supercalifragilisticexpialidociousmanagerofeverythingimportantandmore",
    "Staff Machine Learning Engineer, Recommendations & Ranking (Ads Quality, Marketplace Integrity) - Remote India",
]

COLLIDE_JS = """(async () => {
  const t = %s;
  [...document.querySelectorAll('#job-list > li .title a')].slice(0, t.length).forEach((a, i) => { a.textContent = t[i]; });
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const hit = (a, b) => !(a.right <= b.left + 0.5 || b.right <= a.left + 0.5 || a.bottom <= b.top + 0.5 || b.bottom <= a.top + 0.5);
  return [...document.querySelectorAll('#job-list > li')].slice(0, t.length).map(li => {
    const a = li.querySelector('.title a'), save = li.querySelector('.action .icon-btn, .action a, .action button');
    const rng = document.createRange(); rng.selectNodeContents(a);
    const lines = [...rng.getClientRects()].filter(r => r.width > 1 && r.height > 1);
    const card = li.getBoundingClientRect(), sb = save.getBoundingClientRect();
    return { title: a.textContent.slice(0, 30), lines: lines.length,
             underSave: lines.filter(r => hit(r, sb)).length,
             outside: lines.filter(r => r.right > card.right + 0.5 || r.left < card.left - 0.5).length,
             saveInCard: sb.left >= card.left && sb.right <= card.right && sb.top >= card.top - 0.5 };
  });
})()"""


@pytest.mark.parametrize(
    "w,h", [(320, 640), (360, 780), (390, 844), (412, 915), (600, 900), (768, 1024), (834, 1194), (1440, 900)]
)
def test_save_never_overlaps_a_long_title_and_titles_stay_in_their_card(client, chrome, tmp_path, w, h):  # noqa: F811
    import json

    f = page_file(_demo_feed(client), tmp_path, f"long-{w}.html")
    show(chrome, f, w, h, mobile=w < 1061, touch=w < 1061)
    cards = chrome.eval(COLLIDE_JS % json.dumps(LONG_TITLES))
    assert len(cards) == len(LONG_TITLES), cards
    for c in cards:
        assert c["underSave"] == 0, (w, c)
        assert c["outside"] == 0, (w, c)
        assert c["saveInCard"], (w, c)


# S3 (2026-11-05 sweep): user text with an unbroken token (real catalog shapes: "Semtech_Semiconductor_(Malaysia)_Sdn
# Bhd", a 69-character title token, a German compound list) ran past the 320 px job-page head and the fit-report
# head, clipping "_Sdn" and "at". Every surface that prints a job's title, company, location or a user's note must
# wrap such a token inside its column.
LONG_TOKEN_CO = "Semtech_Semiconductor_(Malaysia)_Sdn_Bhd_International_Holdings"
LONG_TOKEN_TITLE = "Supercalifragilisticexpialidociousmanagerofeverythingimportantandmore"

WRAP_JS = """(() => {
  const vw = document.documentElement.clientWidth, bad = [];
  const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = tw.nextNode())) {
    if (!/Semtech_Semiconductor|Supercalifragilistic/.test(n.textContent)) continue;
    const p = n.parentElement;
    if (!p || p.closest('.visually-hidden, title, script')) continue;
    const cs = getComputedStyle(p);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    const rg = document.createRange(); rg.selectNodeContents(n);
    for (const r of rg.getClientRects()) {
      if (r.width < 1) continue;
      // the nearest ancestor that clips (ellipsis rows clip on purpose) bounds what is painted
      let clip = null;
      for (let a = p; a && a !== document.body; a = a.parentElement) {
        const s = getComputedStyle(a);
        if (/(hidden|clip)/.test(s.overflowX)) { clip = a.getBoundingClientRect(); break; }
      }
      const right = clip ? Math.min(r.right, clip.right) : r.right;
      if (right > vw + 0.5) bad.push(p.tagName + '.' + p.className + ' R=' + Math.round(r.right) + ' vw=' + vw);
      if (clip && cs.textOverflow !== 'ellipsis' && !p.closest('[style*="line-clamp"]') && r.right > clip.right + 0.5
          && getComputedStyle(p).webkitLineClamp === 'none')
        bad.push('CLIPPED ' + p.tagName + '.' + p.className + ' text R=' + Math.round(r.right) + ' clip R=' + Math.round(clip.right));
    }
  }
  return bad;
})()"""


def _stress_job_html(client, path: str) -> str:  # noqa: F811 - a TestClient, not the fixture
    conn = client.app.state.db
    jid = int(re.search(r"/jobs/(\d+)", path).group(1))
    conn.execute(
        "UPDATE jobs SET title = ?, company_name = ?, location_raw = ? WHERE id = ?",
        (
            f"Senior Product Manager {LONG_TOKEN_TITLE} Payments",
            LONG_TOKEN_CO,
            "Bengaluru, Karnataka, India",
            jid,
        ),
    )
    return client.get(path).text


@pytest.mark.parametrize("w,h", [(320, 640), (390, 844), (768, 1024)])
def test_job_page_and_fit_start_wrap_an_unbroken_title_or_company_token(client, chrome, tmp_path, w, h):  # noqa: F811
    path, _, q = _job_url(client).partition("?")
    for name, url in (("job", f"{path}?{q}"), ("fit", f"{path}/fit?{q}")):
        f = page_file(_stress_job_html(client, url), tmp_path, f"{name}-wrap-{w}.html")
        show(chrome, f, w, h, mobile=True, touch=True)
        bad = chrome.eval(WRAP_JS)
        assert bad == [], (name, w, bad)
        assert chrome.eval("document.documentElement.scrollWidth") <= w, (name, w)


def test_phone_cards_keep_the_240px_budget_with_save_inside_the_score_row(client, chrome, tmp_path):  # noqa: F811
    """S1 put the 44 px Save wholly inside the score row (it used to hang 8 px into the title row). The worst-case
    capped card with a two-line title and a wrapped meta row must still fit DR-022's 240 px phone budget."""
    from tests.test_redesign_feed_cards import worst_case_demo

    f = page_file(worst_case_demo(client), tmp_path, "budget-390.html")
    show(chrome, f, 390, 844, mobile=True)
    m = chrome.eval("""(() => [...document.querySelectorAll('.job')].map(c => {
      const s = c.querySelector('.action .icon-btn').getBoundingClientRect(), b = c.getBoundingClientRect();
      return { h: b.height, saveTop: s.top - b.top }; }))()""")
    assert m and max(c["h"] for c in m) <= 240, m
    assert all(c["saveTop"] >= 6 for c in m), m  # Save never sits on the card's top rule


# S5 (2026-11-05 sweep): the [L4] citation popover. Measured live at 1440: the token sits at x=73 in the "How scores
# work" explainer; the 340 px popover is centred on it (left 50%, translateX(-50%)), runs off the left edge, and the
# clamp shifts it 84 px right, so it floated beside the token, one line up, covering the two lines of the sentence it
# explains and cutting the second one in half. The popover must stay attached to its token: horizontally it covers
# the token, vertically it touches the token's line (no text line between them), and it stays inside the viewport.
POP_JS = """(async (sel) => {
  const d = document.querySelector('.how-scores'); if (d) d.open = true;
  const tok = document.querySelector(sel);
  tok.scrollIntoView({ block: 'center' });
  await new Promise(r => setTimeout(r, 50));
  tok.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
  tok.focus();
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  await new Promise(r => setTimeout(r, 200));
  const pop = tok.closest('.tok-wrap').querySelector('.pop');
  const t = tok.getBoundingClientRect(), p = pop.getBoundingClientRect();
  return { shown: getComputedStyle(pop).display !== 'none', vw: document.documentElement.clientWidth,
           tok: [t.left, t.right, t.top, t.bottom], pop: [p.left, p.right, p.top, p.bottom] };
})"""


@pytest.mark.parametrize("w,h", [(1440, 900), (768, 1024), (390, 844), (320, 640)])
def test_citation_popover_stays_attached_to_its_token(client, chrome, tmp_path, w, h):  # noqa: F811
    import json

    from tests.test_redesign_feed_cards import worst_case_demo

    f = page_file(worst_case_demo(client), tmp_path, f"pop-{w}.html")
    show(chrome, f, w, h, mobile=w < 1061, touch=w < 1061)
    for sel in (".how-scores .tok", ".job-list .line .tok"):  # DR-037: cited cards sit in #job-list-checked
        m = chrome.eval(POP_JS + "(" + json.dumps(sel) + ")")
        (tl, tr, tt, tb), (pl, pr, pt, pb) = m["tok"], m["pop"]
        assert m["shown"], (sel, w, m)
        assert pl >= 0 and pr <= m["vw"], (sel, w, "popover leaves the viewport", m)
        assert pl <= tl + 1 and pr >= tr - 1, (sel, w, "popover does not cover its token horizontally", m)
        gap = (tt - pb) if pb <= tt + 1 else (pt - tb)  # above the token, or below it
        assert 0 <= gap <= 14, (sel, w, "popover is not on the token's line", gap, m)


# S8 (2026-11-05 sweep; open-state sweep + vision): the popover's edge facing its token sat 10 px off the token's line
# box, inside a 19.6-22.5 px line grid, so it cut through the glyphs of the text line beside the token (9-11 px of a
# 15-17 px line). A half-hidden line then sat between the card and [L4], which reads as a detached card. The near edge
# must cover that line whole or leave it whole: no text beside the token is cut by it. (The far edge may cover text:
# the popover is an opaque layer.)
SLICE_JS = """(async (sel, nearTop) => {
  const d = document.querySelector('.how-scores'); if (d) d.open = true;
  const tok = document.querySelector(sel);
  tok.scrollIntoView({ block: 'center' });
  if (nearTop) {  // no room above under the top bar: the popover flips below its token
    const bar = document.querySelector('.topbar'), bb = bar ? Math.max(bar.getBoundingClientRect().bottom, 0) : 0;
    window.scrollBy(0, tok.getBoundingClientRect().top - bb - 24);
  }
  await new Promise(r => setTimeout(r, 50));
  tok.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
  tok.focus();
  await new Promise(r => setTimeout(r, 250));
  const wrap = tok.closest('.tok-wrap'), pop = wrap.querySelector('.pop'), p = pop.getBoundingClientRect();
  const below = wrap.classList.contains('pop-below'), edge = below ? p.top : p.bottom;
  const host = tok.closest('.job-list > li, .how-scores, p') || document.body;
  const cut = [];
  const tw = document.createTreeWalker(host, NodeFilter.SHOW_TEXT);
  for (let n = tw.nextNode(); n; n = tw.nextNode()) {
    if (!n.textContent.trim() || wrap.contains(n)) continue;
    const rg = document.createRange();
    rg.selectNodeContents(n);
    for (const r of rg.getClientRects()) {
      if (r.width < 1 || r.right <= p.left || r.left >= p.right) continue;
      if (r.top < edge - 1 && r.bottom > edge + 1)
        cut.push([n.textContent.trim().slice(0, 24), Math.round(r.top), Math.round(r.bottom), Math.round(edge)]);
    }
  }
  return { below, edge: Math.round(edge), cut };
})"""


@pytest.mark.parametrize("w,h", [(1440, 900), (768, 1024), (390, 844), (320, 640)])
def test_citation_popover_edge_never_cuts_the_line_beside_its_token(client, chrome, tmp_path, w, h):  # noqa: F811
    import json

    from tests.test_redesign_feed_cards import worst_case_demo

    f = page_file(worst_case_demo(client), tmp_path, f"popcut-{w}.html")
    show(chrome, f, w, h, mobile=w < 1061, touch=w < 1061)
    for sel in (".how-scores .tok", ".job-list .line .tok"):  # DR-037: cited cards sit in #job-list-checked
        for near_top in (False, True):
            show(chrome, f, w, h, mobile=w < 1061, touch=w < 1061)
            m = chrome.eval(SLICE_JS + "(" + json.dumps(sel) + ", " + json.dumps(near_top) + ")")
            assert m["below"] == near_top, (sel, w, near_top, "placement not exercised", m)
            assert not m["cut"], (sel, w, near_top, m)


# S11 (2026-11-05 production check): phone cards print "Company · Location · Remote" on ONE ellipsised line, so a
# long company or location cut the workplace tag off: 6 of 20 demo cards at 320 px, 4 at 360, 2 at 390 lost "Remote"
# (e.g. "Actionstep · Denver, Colorado, United States · Remote"). The tag is a filterable fact: it must stay visible;
# only the location may give way.
TAG_JS = """(() => [...document.querySelectorAll('#job-list > li .job-co')].map(co => {
  const tag = co.querySelector('.wp');
  const cr = co.getBoundingClientRect(), tr = tag ? tag.getBoundingClientRect() : null;
  return { text: co.textContent.trim().slice(0, 60), hasTag: !!tag,
           visible: !!tr && tr.width > 0 && tr.left >= cr.left - 1 && tr.right <= cr.right + 1 && tag.scrollWidth <= tag.clientWidth + 1,
           oneLine: cr.height < 30 };
}))()"""


@pytest.mark.parametrize("w,h", [(320, 640), (360, 780), (390, 844), (600, 900), (768, 1024), (1440, 900)])
def test_workplace_tag_is_never_cut_off_the_company_line(client, chrome, tmp_path, w, h):  # noqa: F811
    html = _demo_feed(client)
    html = re.sub(
        r'(<p class="job-co">)([^<]*?)( · )',
        r"\1Fictional Legal Tech Holdings International\3San Francisco Bay Area, California, United States · ",
        html,
        count=4,
    )
    f = page_file(html, tmp_path, f"tag-{w}.html")
    show(chrome, f, w, h, mobile=w < 1061, touch=w < 1061)
    rows = chrome.eval(TAG_JS)
    tagged = [r for r in rows if r["hasTag"]]
    assert len(tagged) >= 10, rows[:3]
    hidden = [r["text"] for r in tagged if not r["visible"]]
    assert not hidden, (w, hidden[:3])
    if w <= 600:
        assert all(r["oneLine"] for r in rows), (w, [r["text"] for r in rows if not r["oneLine"]][:3])


@pytest.mark.parametrize("w,h", [(320, 640), (390, 844), (1440, 900)])
def test_saved_card_company_line_stays_inside_its_card(env, chrome, tmp_path, w, h):  # noqa: F811
    """S11 regression caught by the 144-check sweep: saved cards reuse .job, and the phone company-line rule became a
    flex row that no longer clipped its text, so a long company on /saved ran up to ~570 px past its card (3 cards at
    320/360/390/412). Saved cards keep one row, clipped inside the card."""
    from tests.test_redesign_pages import _first_job_id

    tc, pid = env
    job_id = _first_job_id(tc, pid)
    tc.post(f"/saved/{job_id}", data={"next": "/saved"})
    long_co = (
        "Semtech_Semiconductor_(Malaysia)_Sdn_Bhd_International_Holdings · Kuala Lumpur, Federal Territory"
    )
    page, n = re.subn(
        r'(<p class="job-co">)[^<]*', lambda mm: mm.group(1) + long_co, tc.get("/saved").text, count=1
    )
    assert n == 1, "no saved card company line"
    f = page_file(page, tmp_path, f"saved-co-{w}.html")
    show(chrome, f, w, h, mobile=w < 1061, touch=w < 1061)
    m = chrome.eval(
        """(() => [...document.querySelectorAll('.scard')].map(c => {
          const co = c.querySelector('.job-co'), cb = c.getBoundingClientRect(), xb = co.getBoundingClientRect();
          const clips = getComputedStyle(co).overflowX !== 'visible';
          const rg = document.createRange(); rg.selectNodeContents(co);
          let right = 0; for (const r of rg.getClientRects()) right = Math.max(right, r.right);
          const painted = clips ? Math.min(right, xb.right) : right;
          return { text: co.textContent.slice(0, 24), over: Math.round(painted - cb.right), lines: Math.round(xb.height) };
        }))()"""
    )
    assert any(x["text"].startswith("Semtech") for x in m), m
    assert all(x["over"] <= 1 for x in m), (w, m)


# S13 (2026-11-05): tablets (601-1060 px) keep the base .job-co rule, a wrapping flex row with a 10 px column gap.
# S11's two spans became two flex items there: "United States  · Remote" gained a 10 px hole, and a long line pushed
# " · Remote" onto a line of its own. At these widths the line reads as one run of text again.
@pytest.mark.parametrize("w,h", [(601, 900), (768, 1024), (1024, 768)])
def test_tablet_company_line_reads_as_one_run(client, chrome, tmp_path, w, h):  # noqa: F811
    html = _demo_feed(client)
    html = re.sub(
        r'(<p class="job-co"><span class="co-loc">)([^<]*?)( · )',
        r"\1Fictional Legal Tech Holdings International\3San Francisco Bay Area, California, United States · ",
        html,
        count=4,
    )
    f = page_file(html, tmp_path, f"tabco-{w}.html")
    show(chrome, f, w, h, mobile=True, touch=True)
    m = chrome.eval(
        """(() => [...document.querySelectorAll('#job-list > li .job-co')].map(co => {
          const a = co.querySelector('.co-loc'), t = co.querySelector('.wp'); if (!a || !t) return null;
          const rg = document.createRange(); rg.selectNodeContents(a); const rs = [...rg.getClientRects()];
          const last = rs[rs.length - 1], tr = t.getBoundingClientRect();
          const sameLine = Math.abs(tr.top - last.top) < 4;
          // a tag that starts a new line is only right when the line above had no room left for it
          const roomLeft = Math.round(co.getBoundingClientRect().right - last.right);
          return { text: co.textContent.trim().slice(0, 40), sameLine, gap: Math.round(tr.left - last.right),
                   orphan: !sameLine && roomLeft > Math.round(tr.width) + 2, roomLeft, tagW: Math.round(tr.width) };
        }).filter(Boolean))()"""
    )
    assert len(m) >= 10, m[:2]
    bad = [x for x in m if (x["sameLine"] and x["gap"] > 2) or x["orphan"]]
    assert not bad, (w, bad[:3])
