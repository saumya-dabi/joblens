# JobLens brand exports

Upload-ready images for LinkedIn, Product Hunt and link previews. Rendered 2026-10-30 (UTC) with headless
Chromium (`~/.cache/ms-playwright/chromium-1243`), device scale factor 1. Dimensions verified from each PNG's IHDR.
Colours follow DESIGN.md: room `#101820`, chart `#f2f4f5`/white, duochrome red `#f05a4f` / green `#46b873`,
Optician Sans display + Atkinson Hyperlegible text.

| File | Size (px) | Bytes | Purpose | Provenance |
|---|---|---|---|---|
| `logo-400.png` | 400 x 400 | 10,002 | LinkedIn company logo; general avatar | `docs/design/prototype/brand/logo-400.html` |
| `ph-thumb-240.png` | 240 x 240 | 5,167 | Product Hunt thumbnail (mark only; PH crops to a rounded square) | `docs/design/prototype/brand/ph-thumb-240.html` |
| `linkedin-banner-1128x191.png` | 1128 x 191 | 17,409 | LinkedIn company page banner | `docs/design/prototype/brand/linkedin-banner-1128x191.html` |
| `og.png` | 1200 x 630 | 56,443 | Open Graph / Twitter card; identical copy of `joblens/web/static/og.png` (served at `/static/og.png`) | `docs/design/prototype/brand/og-1200x630.html` |
| `ph-gallery-1-landing.png` | 1270 x 760 | 138,080 | Product Hunt gallery 1: landing hero | live `https://getjoblens.vercel.app/` |
| `ph-gallery-2-feed.png` | 1270 x 760 | 141,123 | Product Hunt gallery 2: ranked feed (fictional demo persona Alex Rivera) | live `https://getjoblens.vercel.app/demo` -> `/p/20/feed` |

`ph-gallery-3-report.png` (deep-check report with the wire map) is not here yet; it is captured after the report
restyle ships.

## How they were made

- **Template renders** (logo, thumb, banner, og): each prototype HTML was copied to a scratch dir with its stylesheet
  pointed at the shipped `joblens/web/static/app.css` (which loads `joblens/web/static/fonts/*.woff2`), plus a
  `.vh` hide rule for the SVG sprite, then:
  `$CHROME --headless=new --no-sandbox --hide-scrollbars --force-device-scale-factor=1 --virtual-time-budget=3000 --window-size=W,H --screenshot=OUT file:///.../template.html`.
  The templates themselves were not edited.
- **Gallery shots**: `capture_gallery.py` (raw CDP over `websockets`, in the project venv) starts Chromium with a
  fresh profile on a free debugging port, sets a 1270 x 760 viewport, loads `/`, then `/demo` (fresh `jl_sid`
  cookie, redirect to the demo feed), waits for load + `document.fonts.ready` + 2.5 s for the landing focus
  animation, and calls `Page.captureScreenshot`. Re-run with
  `.venv/bin/python deploy/brand/capture_gallery.py <outdir>`.

## Known caveat

The guest deep-check quota is per IP. When gallery 2 was captured, the capture host's IP had used its 3 checks, so the
shot shows `0 of 3 free deep checks left today` and the "You've used today's 3 free AI checks" sign-in card. A
first-time visitor instead sees `3 of 3` and a "Deep check top 10" button. For a cleaner launch image, re-run the
capture after 00:00 UTC (before any deep check from that IP) or from another network.

Only the fictional demo persona appears; no real user data is visible in any image.
