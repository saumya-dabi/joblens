"""v3 lane C renders: the demo feed at 1440 (pane open on a checked job), 768, 390; /jobs/sample at 1440 and 390.
Also prints layout facts (card heights, pane presence, overflow) so the shots are checked by numbers as well."""

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8783"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else ".superpowers/v3/feed/shots")
OUT.mkdir(parents=True, exist_ok=True)

FACTS_JS = """() => {
  const cards = [...document.querySelectorAll('#job-list .job')];
  const pane = document.querySelector('#job-pane');
  return {
    w: innerWidth,
    overflowX: document.documentElement.scrollWidth > innerWidth,
    cards: cards.length,
    heights: cards.slice(0, 12).map(c => Math.round(c.getBoundingClientRect().height)),
    checked: document.querySelectorAll('#job-list .onescore-state.is-checked').length,
    pane: pane ? getComputedStyle(pane).display : null,
    paneTitle: (document.querySelector('#job-pane .pane-h') || {}).textContent || null,
    selected: document.querySelectorAll('#job-list .job[aria-current="true"]').length,
    tally: (document.querySelector('#deep-check .tally') || {}).textContent || null,
    deepH: Math.round((document.querySelector('#deep-check') || {getBoundingClientRect: () => ({height: 0})}).getBoundingClientRect().height),
    absence: /Applicants not shared|Pay not stated|Remote · Remote/.test(document.body.innerText),
    paneReqs: performance.getEntriesByType('resource').filter(r => r.name.includes('/pane')).length,
  };
}"""

facts = {}
with sync_playwright() as p:
    br = p.chromium.launch(args=["--no-sandbox"])
    ctx = br.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(BASE + "/demo", wait_until="networkidle")
    feed_url = page.url
    # one deep check so checked + capped cards exist
    btn = page.query_selector("form.deep-action button[type=submit]")
    if btn:
        btn.click()
        for _ in range(60):
            time.sleep(1)
            st = page.eval_on_selector("#deep-check", "e => e.className")
            if "deep-done" in st or "deep-partial" in st or "deep-fallback" in st or "deep-error" in st:
                break
        page.wait_for_load_state("networkidle")
        time.sleep(1.5)
    # select a checked job (prefer capped) in the pane
    target = page.query_selector("#job-list .job:has(.onescore-capped) .job-title a") or page.query_selector(
        "#job-list .job:has(.is-checked) .job-title a"
    )
    if target:
        target.click()
        page.wait_for_selector("#job-pane .pane-open", timeout=15000)
        time.sleep(0.8)
    facts["feed_1440"] = page.evaluate(FACTS_JS)
    page.screenshot(path=str(OUT / "feed-1440-viewport.png"))
    page.screenshot(path=str(OUT / "feed-1440-full.png"), full_page=True)
    # j moves the selection
    page.mouse.click(5, 300)
    page.keyboard.press("j")
    time.sleep(1.0)
    facts["after_j"] = page.evaluate(FACTS_JS)["paneTitle"]
    cookies = ctx.cookies()

    for w, h, mobile, name in ((768, 1024, False, "feed-768"), (390, 844, True, "feed-390")):
        c2 = br.new_context(viewport={"width": w, "height": h}, is_mobile=mobile, has_touch=mobile)
        c2.add_cookies(cookies)
        pg = c2.new_page()
        pg.goto(feed_url, wait_until="networkidle")
        time.sleep(0.5)
        facts[name] = pg.evaluate(FACTS_JS)
        pg.screenshot(path=str(OUT / f"{name}-viewport.png"))
        pg.screenshot(path=str(OUT / f"{name}-full.png"), full_page=True)
        c2.close()

    for w, h, mobile, name in ((1440, 900, False, "sample-1440"), (390, 844, True, "sample-390")):
        c3 = br.new_context(viewport={"width": w, "height": h}, is_mobile=mobile, has_touch=mobile)
        pg = c3.new_page()
        pg.goto(BASE + "/jobs/sample", wait_until="networkidle")
        facts[name] = pg.evaluate(FACTS_JS)
        pg.screenshot(path=str(OUT / f"{name}-full.png"), full_page=True)
        c3.close()
    facts["console_errors"] = errors
    br.close()

print(json.dumps(facts, indent=1))
for f in sorted(OUT.glob("*.png")):
    print(f.name, f.stat().st_size)
