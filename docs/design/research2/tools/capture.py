"""Capture the live JobLens site for RESEARCH-2 (read-only; a guest session only).

Run from the repo root:
    .venv/bin/python docs/design/research2/tools/capture.py [1440|390 ...]

Reuses the raw-CDP Browser/Page helpers in scripts/scorecard_cdp.py (imported, not edited). For each width it opens a
fresh Chromium profile, walks the public pages as a guest (landing, sample feed, one job, /demo feed, save the first
demo job, saved, tracker, check, connect, privacy, 404), takes a full-page PNG into the scratch dir and records simple
DOM metrics (title, page height, horizontal overflow, fonts in use, repeated strings) to raw/metrics-<w>.json.
Compression to webp happens in compress.py.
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

BASE = "https://getjoblens.vercel.app"
OUT = Path.home() / ".hermes/cache/scratch/joblens-r2/png"
RAW = ROOT / "docs/design/research2/raw"
OUT.mkdir(parents=True, exist_ok=True)

METRICS_JS = r"""
(() => {
  const d = document.documentElement;
  const fonts = new Set();
  for (const el of document.querySelectorAll('h1,h2,h3,p,a,button,li,span,div')) {
    const f = getComputedStyle(el).fontFamily.split(',')[0].replace(/["']/g, '').trim();
    if (el.textContent.trim()) fonts.add(f);
  }
  const text = document.body ? document.body.innerText : '';
  const count = (s) => (text.match(new RegExp(s, 'g')) || []).length;
  const firstCard = document.querySelector('article, .job-card, [class*=card]');
  const h1 = document.querySelector('h1');
  const btns = [...document.querySelectorAll('a,button')].filter(e => e.offsetParent !== null);
  const small = btns.filter(e => { const r = e.getBoundingClientRect(); return r.height > 0 && r.height < 24; }).length;
  return {
    title: document.title, url: location.href, height: d.scrollHeight, width: d.scrollWidth,
    innerWidth: innerWidth, overflowX: d.scrollWidth > innerWidth + 1,
    fonts: [...fonts], h1: h1 ? h1.innerText.slice(0, 160) : null,
    h1Top: h1 ? Math.round(h1.getBoundingClientRect().top + scrollY) : null,
    firstCardTop: firstCard ? Math.round(firstCard.getBoundingClientRect().top + scrollY) : null,
    notDeepChecked: count('Not deep-checked yet'), saveButtons: count('Save'),
    interactive: btns.length, tinyTargets: small,
    articles: document.querySelectorAll('article').length,
  };
})()
"""


def full_shot(page: Page, path: Path, w: int, cap: int) -> None:
    h = int(page.eval("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)") or 900)
    h = min(h, cap)
    data = page.call(
        "Page.captureScreenshot", format="png", captureBeyondViewport=True,
        clip={"x": 0, "y": 0, "width": w, "height": h, "scale": 1},
    )["data"]  # fmt: skip
    path.write_bytes(base64.b64decode(data))


def run(w: int) -> None:
    mobile = w < 600
    h = 844 if mobile else 900
    cap = 9000 if mobile else 7000
    br = Browser()
    metrics: dict[str, dict] = {}
    try:
        page = Page(br.port)
        page.call(
            "Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=mobile
        )
        if mobile:
            page.call("Emulation.setTouchEmulationEnabled", enabled=True)

        def visit(name: str, url: str, settle: float = 2.5) -> None:
            try:
                page.nav(url)
            except Exception as e:  # noqa: BLE001
                metrics[name] = {"error": f"nav: {e}"}
                return
            page.pump(settle)
            page.eval("window.scrollTo(0, 0)")
            try:
                metrics[name] = page.eval(METRICS_JS)
            except Exception as e:  # noqa: BLE001
                metrics[name] = {"error": f"metrics: {e}"}
            full_shot(page, OUT / f"{name}-{w}.png", w, cap)
            print(name, w, metrics[name].get("height"), metrics[name].get("url"), flush=True)

        visit("landing", f"{BASE}/")
        visit("sample", f"{BASE}/jobs/sample")
        job = page.eval(
            "(() => { const a = [...document.querySelectorAll('a[href^=\"/jobs/\"]')]"
            ".map(a => a.getAttribute('href')).find(h => /^\\/jobs\\/\\d+$/.test(h)); return a || null; })()"
        )
        if job:
            visit("job", BASE + job, 3)
        visit("demo-feed", f"{BASE}/demo", 9)
        # Save the first card so saved/tracker show a populated state.
        saved = page.eval(
            "(() => { const b = [...document.querySelectorAll('button, a')].find(e => /^\\s*Save\\s*$/.test(e.innerText));"
            " if (!b) return false; b.click(); return true; })()"
        )
        page.pump(3)
        metrics["_saved_clicked"] = {"value": bool(saved)}
        # Second feed shot after deep check progress (if any).
        visit("demo-feed-later", page.eval("location.href"), 12)
        visit("saved", f"{BASE}/saved")
        visit("tracker", f"{BASE}/tracker")
        visit("check", f"{BASE}/check")
        visit("connect", f"{BASE}/connect")
        visit("privacy", f"{BASE}/privacy")
        visit("404", f"{BASE}/nope")
        page.close()
    finally:
        br.close()
        (RAW / f"metrics-{w}.json").write_text(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    widths = [int(a) for a in sys.argv[1:]] or [1440, 390]
    for width in widths:
        t = time.time()
        run(width)
        print(f"width {width} done in {time.time() - t:.0f}s", flush=True)
