"""Capture competitor and craft-reference landing pages for RESEARCH-2 (public pages only, no logins).

Run from the repo root:
    .venv/bin/python docs/design/research2/tools/capture_refs.py

For each URL: open it in headless Chromium (raw CDP helpers from scripts/scorecard_cdp.py), wait, record the
first-viewport screenshot (1440x900) plus a page capped at 4500 px, and extract design facts from computed styles:
fonts weighted by visible text length, the most used text and background colours, the h1's face/size/case/tracking,
the first visible buttons' colours and radii, the header logo's box, theme-color and favicon links.
Output: PNGs in the scratch dir, facts in docs/design/research2/raw/refs.json.
"""

from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from scripts.scorecard_cdp import Browser, Page  # noqa: E402

OUT = Path.home() / ".hermes/cache/scratch/joblens-r2/refs"
RAW = ROOT / "docs/design/research2/raw"
OUT.mkdir(parents=True, exist_ok=True)

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"

TARGETS = {
    # competitors
    "jobright": "https://jobright.ai/",
    "teal": "https://www.tealhq.com/",
    "simplify": "https://simplify.jobs/",
    "huntr": "https://huntr.co/",
    "careerflow": "https://www.careerflow.ai/",
    "wttj": "https://www.welcometothejungle.com/en",
    "wellfound": "https://wellfound.com/",
    "linkedin-jobs": "https://www.linkedin.com/jobs/search?keywords=Product%20Manager&location=India",
    "indeed": "https://www.indeed.com/",
    "naukri": "https://www.naukri.com/",
    "instahyre": "https://www.instahyre.com/",
    "cutshort": "https://cutshort.io/",
    "glassdoor": "https://www.glassdoor.com/index.htm",
    # craft references
    "linear": "https://linear.app/",
    "vercel-geist": "https://vercel.com/geist/introduction",
    "raycast": "https://www.raycast.com/",
    "stripe": "https://stripe.com/",
    "arc": "https://arc.net/",
    "readcv": "https://read.cv/",
    "superhuman": "https://superhuman.com/",
    "perplexity": "https://www.perplexity.ai/",
    "mercury": "https://mercury.com/",
}

FACTS_JS = r"""
(() => {
  const vis = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const fonts = {}, colors = {}, bgs = {};
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  let n, budget = 6000;
  while ((n = walker.nextNode()) && budget-- > 0) {
    const t = n.textContent.trim(); if (!t) continue;
    const el = n.parentElement; if (!el || !vis(el)) continue;
    const s = getComputedStyle(el);
    const f = s.fontFamily.split(',')[0].replace(/["']/g, '').trim();
    fonts[f] = (fonts[f] || 0) + t.length;
    colors[s.color] = (colors[s.color] || 0) + t.length;
  }
  for (const el of document.querySelectorAll('body *')) {
    const s = getComputedStyle(el); const c = s.backgroundColor;
    if (!c || c === 'rgba(0, 0, 0, 0)' || c === 'transparent') continue;
    const r = el.getBoundingClientRect(); const top = r.top + scrollY;
    if (top > 2600) continue;
    const a = Math.max(0, Math.min(r.width, innerWidth)) * Math.max(0, r.height);
    bgs[c] = (bgs[c] || 0) + a;
  }
  const top = (o, k) => Object.entries(o).sort((a, b) => b[1] - a[1]).slice(0, k);
  const bodyBg = getComputedStyle(document.body).backgroundColor;
  const htmlBg = getComputedStyle(document.documentElement).backgroundColor;
  const h1 = [...document.querySelectorAll('h1, h2')].find(vis);
  const hs = h1 ? getComputedStyle(h1) : null;
  const btns = [...document.querySelectorAll('a, button')].filter(vis).filter(e => {
    const s = getComputedStyle(e); return s.backgroundColor !== 'rgba(0, 0, 0, 0)' && e.innerText.trim().length > 1
      && e.getBoundingClientRect().top < 1200; }).slice(0, 4).map(e => { const s = getComputedStyle(e);
      return {text: e.innerText.trim().slice(0, 40), bg: s.backgroundColor, color: s.color, radius: s.borderRadius,
              font: s.fontFamily.split(',')[0], weight: s.fontWeight, size: s.fontSize}; });
  const header = document.querySelector('header, nav, [role=banner]');
  let logo = null;
  const cand = (header || document).querySelector('a[href="/"] svg, a[href="/"] img, header svg, header img, nav svg, nav img, a[href="/"]');
  if (cand) { const r = cand.getBoundingClientRect();
    logo = {tag: cand.tagName, alt: cand.getAttribute('alt') || cand.getAttribute('aria-label') || '',
            src: cand.getAttribute('src') || '', x: r.left, y: r.top + scrollY, w: r.width, h: r.height}; }
  const icons = [...document.querySelectorAll('link[rel*=icon]')].map(l => ({rel: l.rel, href: l.href, sizes: l.sizes ? l.sizes.value : ''}));
  const theme = document.querySelector('meta[name=theme-color]');
  return {
    url: location.href, title: document.title, height: document.documentElement.scrollHeight,
    bodyBg, htmlBg, fonts: top(fonts, 6), textColors: top(colors, 6), backgrounds: top(bgs, 6),
    h1: h1 ? {text: h1.innerText.trim().slice(0, 140), font: hs.fontFamily, size: hs.fontSize, weight: hs.fontWeight,
              transform: hs.textTransform, tracking: hs.letterSpacing, lineHeight: hs.lineHeight, color: hs.color} : null,
    buttons: btns, logo, icons, themeColor: theme ? theme.content : null,
    bodyText: (document.body ? document.body.innerText : '').slice(0, 1500),
  };
})()
"""


def shot(page: Page, path: Path, w: int, h: int, clip_y: int = 0) -> None:
    data = page.call(
        "Page.captureScreenshot", format="png", captureBeyondViewport=True,
        clip={"x": 0, "y": clip_y, "width": w, "height": h, "scale": 1},
    )["data"]  # fmt: skip
    path.write_bytes(base64.b64decode(data))


def main(names: list[str]) -> None:
    facts: dict[str, dict] = {}
    path = RAW / "refs.json"
    if path.exists():
        facts = json.loads(path.read_text())
    for name, url in TARGETS.items():
        if names and name not in names:
            continue
        br = Browser()
        t = time.time()
        try:
            page = Page(br.port)
            page.call("Network.setUserAgentOverride", userAgent=UA, acceptLanguage="en-US,en;q=0.9")
            page.call(
                "Emulation.setDeviceMetricsOverride",
                width=1440,
                height=900,
                deviceScaleFactor=1,
                mobile=False,
            )
            try:
                page.call("Page.navigate", url=url)
                page.wait("document.readyState === 'complete'", 40)
            except Exception as e:  # noqa: BLE001
                facts[name] = {"error": f"nav: {e}"[:300], "url": url}
            page.pump(6)
            try:
                f = page.eval(FACTS_JS)
            except Exception as e:  # noqa: BLE001
                f = {"error": f"facts: {e}"[:300]}
            f["requested"] = url
            facts[name] = f
            page.eval("window.scrollTo(0, 0)")
            shot(page, OUT / f"{name}-fold.png", 1440, 900)
            h = min(int(f.get("height") or 900), 4500)
            shot(page, OUT / f"{name}-page.png", 1440, h)
            lg = f.get("logo") or {}
            if lg.get("w", 0) > 4 and lg.get("h", 0) > 4:
                pad = 6
                data = page.call(
                    "Page.captureScreenshot", format="png", captureBeyondViewport=True,
                    clip={"x": max(0, lg["x"] - pad), "y": max(0, lg["y"] - pad), "width": lg["w"] + 2 * pad,
                          "height": lg["h"] + 2 * pad, "scale": 2},
                )["data"]  # fmt: skip
                (OUT / f"{name}-logo.png").write_bytes(base64.b64decode(data))
            page.close()
        except Exception as e:  # noqa: BLE001
            facts[name] = {"error": str(e)[:300], "requested": url}
        finally:
            br.close()
        print(
            name,
            f"{time.time() - t:.0f}s",
            (facts[name].get("title") or facts[name].get("error") or "")[:80],
            flush=True,
        )
        path.write_text(json.dumps(facts, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
