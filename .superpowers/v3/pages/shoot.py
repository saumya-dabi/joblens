"""Lane D render harness: one Playwright context (cookies kept) walks the demo flow on the scratch server, then shoots
full-page 1440x900 and 390x844 renders of every lane-D page.

Usage: ~/.venvs/pw/bin/python .superpowers/v3/pages/shoot.py PREFIX [--base URL] [--only name,name]
Writes .superpowers/v3/pages/shots/PREFIX-<page>-<vp>.png and PREFIX-state.json (urls used, metrics).
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
SHOTS = HERE / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)

prefix = sys.argv[1] if len(sys.argv) > 1 else "before"
base = "http://127.0.0.1:8784"
only: set[str] | None = None
args = sys.argv[2:]
for i, a in enumerate(args):
    if a == "--base":
        base = args[i + 1]
    if a == "--only":
        only = set(args[i + 1].split(","))

METRICS = r"""
(() => {
  const de = document.documentElement, vw = de.clientWidth;
  const over = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.right <= vw + 1) continue;
    let p = el.parentElement, clipped = false;
    while (p && p !== document.body) { if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(p).overflowX)) { clipped = true; break; } p = p.parentElement; }
    if (!clipped) over.push(el.tagName + '.' + (el.className || '') + ' right=' + Math.round(r.right));
  }
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, summary';
  const small = [];
  const touch = matchMedia('(pointer: coarse)').matches || vw <= 600;
  const min = touch ? 44 : 24;
  for (const el of document.querySelectorAll(sel)) {
    let box = el;
    if (el.tagName === 'INPUT' && /^(checkbox|radio|file)$/.test(el.type)) { const lab = el.closest('label'); if (lab) box = lab; }
    const cs = getComputedStyle(box);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    const r = box.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) continue;
    if (el.tagName === 'A' && /^inline/.test(getComputedStyle(el).display) && !/flex|grid/.test(getComputedStyle(el).display)) {
      let blk = el.parentElement;
      while (blk && blk !== document.body && /^inline/.test(getComputedStyle(blk).display)) blk = blk.parentElement;
      if (blk) {
        const all = (blk.textContent || '').replace(/\s+/g, '').length;
        const links = [...blk.querySelectorAll('a')].reduce((n, a) => n + (a.textContent || '').replace(/\s+/g, '').length, 0);
        if (all - links > 10) continue;
      }
    }
    const m = Math.min(r.width, r.height);
    if (m + 0.5 < min) small.push(el.tagName.toLowerCase() + '.' + String(el.className || '').split(' ')[0] + ' "' + (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 30) + '" ' + Math.round(r.width) + 'x' + Math.round(r.height));
  }
  const fonts = [];
  const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = tw.nextNode(); n; n = tw.nextNode()) {
    if (!n.textContent.trim()) continue;
    const el = n.parentElement; const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    const r = el.getBoundingClientRect(); if (r.width <= 1 || r.height <= 1) continue;
    const fs = parseFloat(cs.fontSize); if (fs < 12) fonts.push(el.tagName + ' ' + fs);
  }
  return {scroll_width: de.scrollWidth, client_width: vw, height: de.scrollHeight, overflow: over.slice(0, 6), small_targets: small.slice(0, 12), small_fonts: fonts.slice(0, 6)};
})()
"""


def main() -> None:
    state: dict = {"base": base, "urls": {}, "metrics": {}}
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.set_default_timeout(60000)
        # 1. the demo feed
        page.goto(base + "/demo")
        page.wait_for_url(re.compile(r"/p/\d+/feed"), timeout=60000)
        feed = page.url.replace(base, "")
        state["urls"]["feed"] = feed
        pid = re.search(r"/p/(\d+)/feed", feed).group(1)
        # 2. deep check once
        btn = page.query_selector("form.deep-action button[type=submit]")
        if btn:
            btn.click()
            for _ in range(90):
                time.sleep(1)
                if (
                    not page.query_selector("#deep-check [aria-busy=true]")
                    and page.query_selector("form.deep-action, .deep-limit, .deep-done") is not None
                ):
                    break
            time.sleep(1)
        page.goto(base + feed)
        page.wait_for_load_state("networkidle")
        cards = page.eval_on_selector_all(
            "li.job, .job",
            "els => els.map(e => ({href: (e.querySelector('.title a, .job-title a') || {}).getAttribute ? e.querySelector('.title a, .job-title a').getAttribute('href') : null, checked: !!e.querySelector('.onescore-state.is-checked'), capped: !!e.querySelector('.onescore-capped')}))",
        )
        cards = [c for c in cards if c.get("href")]
        state["cards"] = cards[:20]
        checked = [c for c in cards if c["checked"]]
        capped = [c for c in checked if c["capped"]]
        est = [c for c in cards if not c["checked"]]
        jc = (capped or checked or cards)[0]["href"]
        je = (est or cards)[-1]["href"]
        state["urls"]["job_checked"] = jc
        state["urls"]["job_estimate"] = je
        jid = re.search(r"/jobs/(\d+)", jc).group(1)
        jid_e = re.search(r"/jobs/(\d+)", je).group(1)
        # 3. the fit report for the checked job
        page.goto(base + f"/jobs/{jid}/fit")
        state["urls"]["fit_start"] = f"/jobs/{jid}/fit"
        sub = page.query_selector("form.fit-start button[type=submit]")
        if sub:
            sub.click()
            page.wait_for_url(re.compile(r"/fit/[A-Za-z0-9_-]+$"), timeout=60000)
            for _ in range(90):
                if not page.query_selector("#fit-report[hx-trigger]"):
                    break
                time.sleep(1)
            state["urls"]["fit_report"] = page.url.replace(base, "")
        # 4. save 2 jobs, move one to Applied
        for href in (jc, je):
            page.goto(base + href)
            b = page.query_selector(".jobhead form.save-form button[type=submit]")
            if b and b.get_attribute("aria-pressed") == "false":
                b.click()
                time.sleep(1.2)
        page.goto(base + jc)
        sel = page.query_selector("#track-status")
        if sel:
            sel.select_option("applied")
            page.click("#track-box button[type=submit]")
            page.wait_for_load_state("networkidle")
        # a check form left as is: /check ; a 404
        targets = {
            "job-checked": jc,
            "job-estimate": je,
            "fit-report": state["urls"].get("fit_report", f"/jobs/{jid}/fit"),
            "fit-start": f"/jobs/{jid_e}/fit",
            "check": "/check",
            "start": "/start",
            "saved": "/saved",
            "tracker": "/tracker",
            "privacy": "/privacy",
            "terms": "/terms",
            "delete": "/delete",
            "404": "/no-such-page-v3",
            "profile": f"/p/{pid}",
        }
        state["urls"].update(targets)
        for name, path in targets.items():
            if only and name not in only:
                continue
            for vp, (w, h) in {"1440": (1440, 900), "390": (390, 844)}.items():
                page.set_viewport_size({"width": w, "height": h})
                page.goto(base + path)
                page.wait_for_load_state("networkidle")
                page.evaluate("document.fonts.ready")
                time.sleep(0.3)
                out = SHOTS / f"{prefix}-{name}-{vp}.png"
                page.screenshot(path=str(out), full_page=True)
                fold = SHOTS / f"{prefix}-{name}-{vp}-fold.png"
                page.screenshot(path=str(fold), full_page=False)
                m = page.evaluate(METRICS)
                m["bytes"] = out.stat().st_size
                state["metrics"][f"{name}-{vp}"] = m
                print(
                    f"{name:14} {vp:5} h={m['height']:5} sw={m['scroll_width']}/{m['client_width']} small={len(m['small_targets'])} {m['bytes'] // 1024}KB",
                    flush=True,
                )
        page.set_viewport_size({"width": 1440, "height": 900})
        br.close()
    (HERE / f"{prefix}-state.json").write_text(json.dumps(state, indent=1))


if __name__ == "__main__":
    main()
