"""Check the job header meta row at 390 px: which items start a line (their dot must sit in the clipped strip)."""

import json
import sys

from playwright.sync_api import sync_playwright

url = sys.argv[1]
with sync_playwright() as p:
    b = p.chromium.launch(args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 390, "height": 844})
    pg.goto(url)
    out = pg.evaluate(
        """(() => { const m = document.querySelector('.jobhead .meta'); if (!m) return null;
      const mr = m.getBoundingClientRect(); const cs = getComputedStyle(m);
      return { left: mr.left, clip: cs.clipPath, ml: cs.marginLeft,
        items: [...m.children].map(s => { const r = s.getBoundingClientRect();
          return { t: s.textContent.trim().slice(0, 24), x: Math.round(r.left - mr.left), y: Math.round(r.top - mr.top) }; }) }; })()"""
    )
    print(json.dumps(out, indent=1))
    b.close()
