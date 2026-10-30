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
| `ph-gallery-3-report.png` | 1270 x 760 | 191,816 | Product Hunt gallery 3: JD Fit report, requirement to evidence map with the first strong must-have traced to its resume line (fictional demo persona) | real report `/fit/{id}` rendered on the VM by a second instance of the API run from the working tree (`http://127.0.0.1:8731`; same DB, templates and CSS as the public site) |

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
- **Gallery 3** (report mode of the same script): on 30 Oct 2026 a fresh `/demo` guest session on the VM's local API
  ran one JD Fit report for the fictional Alex Rivera resume against a live posting (Senior Product Manager I at
  Smartsheet; real model output: low fit, capped at 49, 7 strong, 1 partial, 3 gaps). The script opens that report
  with the session cookie, scrolls the evidence map to the top of a 1270 x 760 frame, waits for the wires, and moves
  the pointer over the first strong must-have so its wire and cited line (L3) light up. The public site was not used
  because the VM IP's guest checks were spent for the day; the page is the same code, database and stylesheet.
  Re-run with `JL_SID=<jl_sid of the session that made the report> .venv/bin/python deploy/brand/capture_gallery.py
  deploy/brand report http://127.0.0.1:8710 <report id>` (the report and its guest session expire after 24 hours,
  so make a new one first).

## Known caveat

The guest deep-check quota is per IP. When gallery 2 was captured, the capture host's IP had used its 3 checks, so the
shot shows `0 of 3 free deep checks left today` and the "You've used today's 3 free AI checks" sign-in card. A
first-time visitor instead sees `3 of 3` and a "Deep check top 10" button. For a cleaner launch image, re-run the
capture after 00:00 UTC (before any deep check from that IP) or from another network.

**Regenerate after 00:00Z.** QA run 11 (30 Oct 2026, 19:10 UTC) tried to recapture gallery 2 from the local API and
left it unchanged: the meter is `max(session, IP)` uses (`joblens/trial.py`), and both the VM's public IP and
`127.0.0.1` (the IP the local API sees for direct requests) had already used today's 3 deep checks, so a fresh guest
session still shows `0 of 3`. Re-run `.venv/bin/python deploy/brand/capture_gallery.py deploy/brand` after 00:00 UTC,
before anything on the VM runs a deep check or a fit report (the capture itself spends none).

Only the fictional demo persona appears; no real user data is visible in any image.
