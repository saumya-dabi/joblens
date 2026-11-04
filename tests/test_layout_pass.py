"""Layout pass (2026-11-04, PLAN R1): one filter pill row at every width.

Fictional data only (the /demo persona and the test slice).
"""

from __future__ import annotations

import re

import pytest

from tests.test_redesign_feed_cards import chrome, page_file, show  # noqa: F401 - pytest fixture
from tests.test_sample_feed import client  # noqa: F401 - pytest fixture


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
    on = _demo_feed(client, "?age=7&min_fit=70&seniority=senior&seniority=lead&remote=1")
    vals = re.findall(r'class="fp-v">([^<]*)<', on)
    assert vals[:3] == [": 7 days", ": 70+", ": Senior +1"], vals
    assert not re.search(r'<a class="fp-clear"[^>]*hidden', on)
    assert re.search(r'id="filter-count"[^>]*>4<span class="visually-hidden"> active</span>', on)
    # without JS every panel still submits: a visible Apply button the .js class hides
    assert on.count('type="submit">Apply</button>') == 4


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
      input.checked = true;
      input.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise(r => setTimeout(r, 100));
      return { open: d.open, value: d.querySelector('.fp-v').textContent, on: d.hasAttribute('data-on'),
               clear: !document.querySelector('.fp-clear').hidden,
               focus: document.activeElement === d.querySelector('summary') };
    })()""")
    assert m == {"open": False, "value": ": 7 days", "on": True, "clear": True, "focus": True}, m
