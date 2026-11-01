"""Capture the 1200x630 social preview (og.png) from the v2 landing hero over raw CDP.

    .venv/bin/python deploy/brand/capture_og.py BASE OUT.png

BASE is a running JobLens (a scratch server is enough: the hero is static copy and the specimen is fictional). The page
is laid out at 1440 px wide (the desktop hero: headline, intro, actions and the annotated specimen with its margin
notes), then scaled to 1200 px with a device scale factor of 1200/1440, so the image is the real page, not a mock-up.
A capture-only stylesheet hides what reads badly in a link preview (the top bar's nav and Sign in, the upload fine
print, the specimen caption and the phone footnote list) and tightens the hero's vertical spacing so the headline and
the whole specimen fit 630 px. The live site is never changed.
"""

from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from scorecard_cdp import Browser, Page  # noqa: E402

W, H = 1200, 630
LAYOUT_W = 1440
SCALE = W / LAYOUT_W
CAPTURE_CSS = """
.skip, .topnav, .topbar-right, .demo-strip, .banner-demo, .fineprint, .specimen-caption, .fnotes { display: none !important; }
.hero { padding-top: 36px !important; padding-bottom: 0 !important; }
.hero-grid { row-gap: 28px !important; }
main > :not(.hero), .footer { display: none !important; }
html { scrollbar-width: none; }
"""


def main(base: str, out: str) -> dict:
    b = Browser()
    try:
        pg = Page(b.port)
        pg.call(
            "Emulation.setDeviceMetricsOverride",
            width=LAYOUT_W,
            height=round(H / SCALE),
            deviceScaleFactor=SCALE,
            mobile=False,
        )
        pg.nav(base.rstrip("/") + "/")
        pg.eval("document.fonts.ready.then(() => 1)")
        pg.eval(
            "(() => { const s = document.createElement('style'); s.textContent = "
            + json.dumps(CAPTURE_CSS)
            + "; document.head.append(s); return 1; })()"
        )
        time.sleep(1.0)
        probe = json.loads(
            pg.eval(
                "JSON.stringify({fonts: [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family),"
                " specimenBottom: document.querySelector('#specimen').getBoundingClientRect().bottom,"
                " viewportH: innerHeight})"
            )
        )
        shot = pg.call("Page.captureScreenshot", format="png", fromSurface=True)
        Path(out).write_bytes(base64.b64decode(shot["data"]))
        probe["errors"] = pg.errors()
        return probe
    finally:
        b.close()


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1], sys.argv[2]), indent=1))
