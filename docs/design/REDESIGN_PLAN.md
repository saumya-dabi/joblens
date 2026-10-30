# JobLens redesign: implementation plan

For the next build run. Inputs: [DESIGN.md](../../DESIGN.md) (tokens and rules, normative),
[PRODUCT.md](../../PRODUCT.md), [RESEARCH.md](RESEARCH.md), [DIRECTION.md](DIRECTION.md), the prototype in
[prototype/](prototype/) (`joblens.css`, `build.py`, `proto.js`) and its screenshots in [shots/](shots/).

Ground rules for the run
- Server-rendered Jinja + HTMX only. No framework, no build step for the app. CSP stays as is: no inline `<script>`,
  no `on*=` attributes. Inline `style="--w: …"` custom properties are allowed (CSP has `style-src 'unsafe-inline'`)
  but new code should prefer classes; the prototype's few inline `style=` attributes must become classes.
- Two font families, self-hosted woff2. No CDN, no hosted CSS.
- Keep every test-coupled hook listed in section 0. Run `make check` after every numbered step; it must stay green.
- The JD Fit report and Check any JD templates are owned by another agent until they land. Style them through the
  class contract in step 9; don't rewrite their markup without coordinating.
- Prototype class names `fit-high | fit-med | fit-low` map to the app's existing `BAND_CLASS` outputs
  `fit-strong | fit-partial | fit-gap` (and `req-strong | req-partial | req-gap`). Use the app's names; don't add new
  Python just to rename classes.

## 0. Hooks the tests depend on (do not break)

| Hook | Where | Test |
|---|---|---|
| `<li class="job">` wrapping `<article class="job-card">` | partials/job_card.html | test_web_pages (`class="job"`), test_launch_readiness (`class="job-card"` count) |
| `id="fit-{{ job_id }}"` on the fit slot | partials/job_card.html | test_web_pages (3 places) |
| `<p class="job-co">` with company/location inside | job_card.html, job.html | test_qa_s7 |
| `class="your-strip"`, `class="your-item"`, `id="results"`, "Your jobs", "See all on Connect" | partials/your_jobs.html, feed.html | test_feed_userjobs |
| The demo link keeps `data-demo` | landing.html | test_launch_readiness |
| `/` contains "Every" | landing.html | test_web_pages |
| og/twitter image = `/static/og.png`; favicon.svg served as SVG; `/favicon.ico` returns SVG | base.html, static/ | test_web_pages, test_launch_readiness |
| Every `<link rel="preload" as="font">` href equals an `url("fonts/…")` in app.css (same string) | base.html + app.css | test_static_caching |
| Every form control has a label | all forms | test_static_caching `_controls_without_label` |
| 404 page has exactly one `.btn` linking to `/` | error.html | test_qa_s7 |

Before starting, grep the tests once more (`grep -rn 'class=\|id=' tests/*.py`) in case the JD Fit agent added hooks.

## 1. Fonts

1. Add `joblens/web/static/fonts/optician-sans.woff2` from `docs/design/prototype/fonts/optician-sans.woff2`
   (upstream https://github.com/anewtypeofinterference/Optician-Sans, OFL 1.1). Add its licence text to
   `joblens/web/static/fonts/OPTICIAN-SANS-LICENSE.md` (copy from the prototype folder) and a line in README's credits.
2. Subset (optional, it is already 12.9 KB): in a scratch venv, `pip install fonttools brotli`, then
   `pyftsubset optician-sans.woff2 --unicodes="U+0020-007E,U+00A0-00FF,U+2013-2014,U+2018-201D,U+2022"
   --flavor=woff2 --output-file=optician-sans.woff2`. Keep the Atkinson files as they are (already subset).
3. Delete `bricolage-var.woff2` once nothing references it.
4. app.css `@font-face`: Optician Sans (400) + the three Atkinson faces. base.html preloads: `optician-sans.woff2` and
   `atkinson-400.woff2` only (drop the 700 preload; it is not in the first paint on mobile). Strings must match the
   `url("fonts/…")` values exactly.

## 2. Token migration (`joblens/web/static/app.css` `:root`)

Replace the `:root` block with DESIGN.md's tokens (copy from `docs/design/prototype/joblens.css` lines 13 to 45),
then alias the old names for one run so the rest of the file keeps working while sections are rewritten:

| Old token | New value / token | Notes |
|---|---|---|
| `--paper #f6f3ea` | `--chart #f2f4f5` | page ground |
| `--paper-2 #ece7da` | `--chart` or `--rule` | code bg, badge bg |
| `--card #fffdf8` | `--paper #ffffff` | name swap: old `--paper` meant ground, new `--paper` means card. Rename usages, don't alias. |
| `--ink #17202e` | `--ink #0f1419` | |
| `--ink-2`, `--ink-3` | `#39424d`, `#59636e` | |
| `--rule`, `--rule-strong` | `#d3d9de`, `#a7b0b8` (`--rule-2`) | |
| `--accent #f26a2e`, `--accent-hover`, `--accent-deep` | removed | buttons become ink; links ink with rule-2 underline; freshness becomes `--lit` |
| `--mark #ffe36e` | removed | skills chips become neutral `.chip`; `::selection` uses `--lit` |
| `--strong/-bg`, `--partial/-bg`, `--gap/-bg` | new values + `-ink` variants | verdict text uses the `-ink` tokens |
| `--c-title … --c-competition` (cbar series) | ink ramp: `#0f1419, #39424d, #59636e, #7d8792, #a7b0b8, #c2c9cf, #d3d9de` | never verdict or lamp colours |
| `--font-display` | Optician Sans stack | |
| `--font-body` | `--font-text` (Atkinson) | alias `--font-body: var(--font-text)` for one run |
| `--radius 10px`, `--radius-sm 6px` | `--r`, `--r-sm` (+ `--r-lg 14px`) | |
| `--shadow`, `--shadow-lift` | `--shadow-card`, `--shadow-lift`, `--glow` | |
| new | `--room*`, `--lit*`, `--duo-red`, `--duo-green`, `--line: 1.75px`, `--s1…--s9`, `--t-xs…--t-2xl` | |

Also: `<meta name="theme-color" content="#101820">` in base.html; `::selection`, scrollbar colour, caret, focus ring
per DESIGN.md (focus = 2px ink outline + 5px lamp halo; room-ink outline on the room).

## 3. Brand assets

1. `joblens/web/static/favicon.svg`: replace with `docs/design/prototype/brand/favicon.svg`.
2. `_macros.html`: add `{% macro brand_mark(cls="brand-mark") %}` emitting the duochrome lens SVG (from the
   prototype sprite `#i-lens`; `currentColor` rim so it works on room and paper). Keep `icon("lens")` but redraw it as
   the same mark (it is used in the deep-check bar and footer).
3. `joblens/web/static/og.png` (1200 x 630): render from a real screen once steps 4 to 9 ship. Template:
   `docs/design/prototype/brand/og-1200x630.html` (draft PNG in `docs/design/shots/brand/og-1200x630.png`). Copy the
   HTML to a scratch file pointing at the shipped `app.css`, then
   `$CHROME --headless=new --no-sandbox --hide-scrollbars --force-device-scale-factor=1 --window-size=1200,630
   --screenshot=joblens/web/static/og.png file:///…/og.html`. Keep it under 300 KB (`ffmpeg -i og.png -compression_level 9`
   or pngquant if present). Bump the `?v=` on og.png if the app versions statics.
4. `deploy/brand/` (new folder; create it):
   - `logo-400.png` (400 x 400) from `docs/design/prototype/brand/logo-400.html`.
   - `ph-thumb-240.png` (240 x 240) from `brand/ph-thumb-240.html` (mark only; PH crops to a rounded square).
   - `linkedin-banner-1128x191.png` from `brand/linkedin-banner-1128x191.html`.
   - `og.png` copy of the static one (1200 x 630).
   - `ph-gallery-1-landing.png`, `ph-gallery-2-feed.png`, `ph-gallery-3-report.png` (1270 x 760 each) from the
     **real deployed screens**, not the prototype: run the demo (`/demo`), then
     `$CHROME --headless=new --no-sandbox --hide-scrollbars --window-size=1270,760 --screenshot=… <url>` for `/`,
     the demo feed, and one deep-checked job's report. Use a fresh guest cookie and the fictional demo resume only;
     check no real person's data is visible. Gallery 3 should show the wire map with one row hovered: open the
     report, focus the first requirement with the keyboard, then capture via CDP (`scripts/scorecard_cdp.py` has
     a CDP helper) or accept the resting state.
   - Draft PNGs for the first four already exist in `docs/design/shots/brand/` for review.

## 4. Shell: `templates/base.html` + app.css "masthead / footer" section

- `.masthead` becomes the room top bar (`.topbar room`): brand lockup (`brand_mark()` + `<span class="brand-word">JobLens</span>`),
  `nav.topnav` (Feed and Profile when `nav_profile_id`, then Check a JD (`/check`), Saved, Tracker, Connect), right
  side: free-check meter (when `trial` is in the context and `trial.is_guest`) + Sign in / account.
- Add `nav.subnav` (same links, `aria-label="Main (compact)"`) shown below 861px; the top nav hides there.
- The meter needs `trial` on every page. If it is only passed by some views, add it in the shared template context
  (one small change in `joblens/web/router.py` or wherever `nav_profile_id` is injected); if that file is being
  edited by the other agent, render the meter only where `trial` exists and leave a TODO in BUILD_LOG.
- The upload CTA in the bar goes away on the landing (the hero has it); keep it on other guest pages as a quiet
  button "Upload resume".
- Footer: room ground, lockup, links, the privacy note. Demo banner partial (`partials/demo_banner.html`): room-raised
  strip with the shorter copy from DESIGN.md.

## 5. Landing: `templates/landing.html` + app.css "landing" section

Rebuild to prototype `index.html` (see `shots/landing-desktop.png`, `landing-mobile.png`, `landing-desktop-full.png`):
1. Hero `section.hero.room` > `.hero-stage` > `.chart` with the caption, a real visually hidden `<h1>`, the chart rows
   (`.chart-row.cr-1…cr-3` display, `.cr-4` example job line, `.ev-row.cr-5…cr-7` evidence rows with `.vmark`), and the
   foot form. The foot keeps the existing upload form's action/enctype/field name from `start.html` (POST target and
   CSRF/hidden fields unchanged) with the file input layered over the primary button; "Try with a sample resume"
   keeps `href="/demo" data-demo rel="nofollow"`. `.lens` (aria-hidden) after the chart.
2. Ledger strip: reuse the `stats` block (live counts + "Synced {{ age_label(stats.updated_at) }}"); keep the
   unavailable fallback.
3. "Which is clearer, 1 or 2?" section; the score half uses the real gauge macro (step 7) with fictional values.
4. Duochrome band, steps + Rx slip (render rows from `view.COMPONENTS`, so weights stay true), privacy promises (reuse
   the existing four), close band, then the footer.
5. Remove `.specimen`, `.weights*`, `.source-cloud` CSS once unused. Keep the sources list somewhere honest: one line
   under the ledger, "Sources: Greenhouse, Lever, … and your own alert emails (soon)".
6. Motion: `@keyframes focus-in` / `lens-in` under `prefers-reduced-motion: no-preference` only.

## 6. Upload and profile: `start.html`, `profile.html`, `partials/profile_form.html`, `demo_confirm.html`

- Page title in `.h1`; one `.panel` with the drop target (existing `enhanceUpload()` in app.js keeps working; restyle
  `.dropzone` and `.is-over` with a 1.75px dashed rule-2 border that turns ink when over).
- AI toggle stays with its privacy hint. Errors in gap-ink under the field.
- Profile form: chips (`enhanceChips`) restyled as `.chip`; section headings `.h2`; primary "Save and rank".

## 7. Shared macros: `_macros.html`

- `gauge(value, kind, cap=None, big=False)` macro producing the SVG from `prototype/build.py` `gauge()` (port the
  maths to Jinja: arc length 157.08; fill `stroke-dasharray="{{ 157.08 * v / 100 }} 999"`; cap zone
  `"0 {{ 157.08 * cap / 100 }} {{ 157.08 * (100 - cap) / 100 }} 999"`; ticks are static, emit them once as a
  `<symbol>` in base.html and `<use>` them). Cap value: `CAP_ONE_GAP, CAP_MULTI_GAP = 69, 49` in
  `joblens/match/jdfit/engine.py` (bands: High >= 70, Medium 50 to 69, Low < 50); import the constants into the
  template context rather than hardcoding them.
- `vmark(verdict)` macro: the three verdict marks + word.
- `cbar` stays for the breakdown table, recoloured with the ink ramp.
- `source_badges`: badges become muted text "via Greenhouse, LinkedIn" on cards; linked chips stay on job detail.

## 8. Feed: `feed.html`, `partials/feed_results.html`, `job_card.html`, `fit_badge.html`, `deep_check.html`, `your_jobs.html`, `filter_count.html`, `more_button.html`, `feed_more.html`

Match prototype `feed.html` (`shots/feed-desktop.png`, `feed-mobile.png`, `feed-mobile-full.png`):
1. `feed.html`: page head (title, lede, "Edit profile and preferences"), filters wrapped in
   `<details class="filters" data-open-wide>` with a summary showing the active-filter count (reuse
   `filter_count.html`), results column with `id="results"`.
2. `job_card.html`: keep `<li class="job" id="job-…"><article class="job-card">`. Inside: `.score` column with the
   gauge (deep-check fit if `it.fit`, else first-pass match with kind "first pass"), main column (title link,
   `.job-co`, `.meta` with fresh/stale age, competition, pay or "Pay not stated", "via sources"), one evidence line
   (the first credited must-have with its quoted line, from `it.fit.requirements`; fall back to matched skills as
   chips), the must-have line (all backed / capped with the gap name / not deep-checked), actions (Deep check when not
   checked, Save, Apply). Keep `id="fit-{{ job_id }}"` on the element HTMX swaps (`fit_badge.html` target) so the
   deep-check poll still lands; `fit_badge.html` now renders the gauge + band + must-have line instead of the chip.
   Competition text only when a source shares an applicant count; otherwise "Applicants not shared".
3. `deep_check.html`: the `.deepbar` (lens mark, status, tallies, action). States: idle (button "Deep check my top
   10"), running (polling, "4 of 10 done"), done, partial fallback, limit reached (DESIGN.md limit copy; keep the
   existing `role="status"`), signed-in (no meter). Show `trial.remaining` as "2 of 3 free deep checks left today".
4. `your_jobs.html`: the strip on paper with rule separators; keep its classes and texts.
5. Mobile CSS from the prototype's `@media (max-width: 600px)` block (`.job-main { display: contents }` grid).
6. Empty states: no results, empty after filters (name the filter, offer "Show the last 3 days" / "Clear filters").

## 9. Job detail and JD Fit report: `job.html` (+ the JD Fit partials the other agent adds)

Match prototype `report.html` (`shots/report-desktop.png`, `report-desktop-full.png`, `report-mobile-full.png`).
- `job.html` header: `.h1` title, `.job-co`, `.meta`, "Seen on" linked badges, Apply (primary) + Save/track.
  Closed / hidden banners as gap-tint and neutral panels.
- `.report-grid`: main column = summary panel (big gauge, tallies, cap note), wire map panel, tailored bullets panel,
  gap talking points panel, then "The posting"; side rail = track form (existing `track-form` markup), match score
  breakdown (existing `score_parts` table, restyled), free-check meter.
- **Class contract for the JD Fit agent's markup** (style these; ask them to emit them):
  `.wiremap#wiremap` > `svg.wires` + `.col-reqs` (`ol.reqs` > `li.reqcard.v-{strong|partial|gap}[data-id][data-ev="L2,L5"][tabindex=0]`
  containing `.vmark`, `p.rt`, `p.rmeta`, `p.cite-inline`) + `.gutter` + `.col-lines` (`ol.rlines` >
  `li.rline[data-id]` with `.sec`, `.lid`). Tailored bullets: `ol.tailor > li` with `p.from`, `p.to`,
  `.guard.ok|.guard.flag`. Talking points: `.talk > article.v-gap` with `h3`, `p.say`, `p.dont`. Filters:
  `.mapfilters button[data-f][aria-pressed]`.
- The inline citation (`.cite-inline`) is always rendered server-side; wires are drawn by app.js (step 12).
- States: generating (skeleton rows), fallback (no citations), error (didn't use a free check), limit reached.

## 10. Check any JD: `check.html` (exists; owned by the JD Fit agent)

Restyle only: `.h1` + lede, one `.panel` form (textarea label, link hint, resume in use, primary "Check my fit", cost
line from `trial.remaining`). The result reuses the step 9 report classes. States per DESIGN.md.

## 11. Saved and tracker: `saved.html`, `partials/saved_row.html`, `tracker.html`, `partials/board.html`, `partials/save_button.html`

- Saved: rows with a 40px mini gauge, title/company, age, stage `<select>`, remove. Empty state per DESIGN.md.
- Tracker: five columns (Saved, Applied, Interview, Offer, Rejected), headers with Optician Sans counts; cards keep the
  stage select (keyboard path) and announce moves through `#announcer`. Mobile: stage tabs above one list (CSS only:
  radio inputs + `:has()` or server-side `?stage=` links; prefer links for robustness).
- `save_button.html`: quiet button with bookmark icon; saved state = ink-filled "Saved".

## 12. Behaviour: `joblens/web/static/app.js` (external, CSP-safe)

Add, adapted from `docs/design/prototype/proto.js` and the old `~/ai-portfolio/jdfit/web/app.js` `wires()`:
1. `details[data-open-wide]` opens at `min-width: 861px` on load.
2. Wire map: draw cubic paths from each `.reqcard` right edge to its `.rline` nodes; redraw on resize (debounced),
   on `document.fonts.ready`, and on `htmx:afterSwap` inside the report; hover/focus trace (`.focus`, `.on`);
   filter buttons toggle `hidden` and redraw. Skip when `svg.wires` is `display: none` (mobile).
3. Gauge draw-in on the report (CSS transition on `stroke-dasharray` from 0, triggered by adding a class after load;
   off under reduced motion) and numeral count-up (textContent only, final value already in the HTML).
4. Keep every existing behaviour (chips, upload, announcer, HTMX config).

## 13. Connect, privacy, terms, delete, error

- `connect.html`: room top band "Bring in your own jobs", then rows for paste-a-link / Gmail / extension, sign-in panel
  (Google, GitHub, LinkedIn "coming soon" disabled with reason). Keep every form and id.
- `privacy.html`, `terms.html`: Read mode: 65ch, `.h1`, `.h2` sections.
- `delete.html`: one panel, list of what is deleted, gap-coloured destructive button.
- `error.html`: the mini chart 404 (`.chartmini`), one `.btn` to `/` (test), plus "My ranked jobs" as a quiet text link
  when a profile exists (not a second `.btn` with `href="/"`).

## 14. CSS clean-up

After all templates switch: delete unused selectors (`.specimen*`, `.weights*`, `.display-accent`, `.ledger-row`, old
`.fit-*` chip styles, `.mark`/highlighter rules, `.masthead*`), drop the alias tokens from step 2, and run a quick
unused-class check (`grep -o 'class="[^"]*"' -r joblens/web/templates | tr ' ' '\n'` vs selectors in app.css).
Target: app.css under 40 KB unminified.

## 15. Verification checklist (all must pass before calling the redesign done)

- [ ] `make check` green (ruff, format, pytest; passed count >= previous S1 count).
- [ ] `make scorecard` (or at least `ROWS=S1,S6,S12` plus any row that was green before): nothing green turns red.
- [ ] Lighthouse mobile on `/` and the demo feed: Perf >= 90, A11y >= 95, BP >= 95, SEO >= 95
      (`npx -y lighthouse <url> --form-factor=mobile`, as the scorecard does). Watch LCP: the hero `<h1>` is
      visually hidden, so LCP is the chart row text; keep the Optician Sans preload.
- [ ] CSP unchanged and no console CSP violations (open DevTools or check `Content-Security-Policy-Report-Only` if
      configured); `grep -rn ' on[a-z]*=' joblens/web/templates` returns nothing; no `<script>` without `src`.
- [ ] No external requests: `grep -rnE 'https?://' joblens/web/static/app.css` is empty; fonts load from /static.
- [ ] Screenshots at 1440 x 900 and 375 x 812 of `/`, `/start`, demo feed, a deep-checked job (report), `/check`,
      `/saved`, `/tracker`, `/connect`, `/privacy`, a 404, and the limit state (use a guest after 3 checks), saved to
      `docs/screenshots/` and compared against `docs/design/shots/`: no overlaps, no clipped text, first job card
      title visible above 812px on mobile, upload button above the fold on both sizes.
- [ ] Keyboard pass: tab through landing, feed (filters, cards), report (requirements trace on focus, filter buttons),
      tracker (stage select moves a card and is announced). Focus halo visible everywhere.
- [ ] Contrast spot-check with the values in DESIGN.md (axe in Lighthouse covers most).
- [ ] `prefers-reduced-motion: reduce` (DevTools rendering emulation): no animation, final states shown.
- [ ] 200% zoom on the feed and report: no horizontal scroll except the subnav.
- [ ] Brand files exist with exact sizes: `deploy/brand/logo-400.png` 400x400, `linkedin-banner-1128x191.png`,
      `ph-thumb-240.png` 240x240, three `ph-gallery-*.png` 1270x760 from real screens, `og.png` 1200x630 (also at
      `joblens/web/static/og.png`); check with `python3 -c "import struct;b=open(f,'rb').read(24);print(struct.unpack('>II',b[16:24]))"`.
- [ ] README screenshots refreshed; BUILD_LOG entry lists what changed and the evidence above.
- [ ] Run `~/.hermes/skills/impeccable/scripts/impeccable detect --json` over the changed templates' rendered HTML and
      app.css once; fix mechanical findings (the prototype's remaining ones are full-bleed `.wrap` false positives).

## Order and size

| Step | Files | Size |
|---|---|---|
| 1-3 | fonts, app.css `:root`, favicon, macros | small |
| 4 | base.html, demo_banner | small |
| 5 | landing.html | medium |
| 7-8 | _macros, feed + 7 partials | large (most test hooks) |
| 9-10 | job.html + JD Fit partials, check.html | large; coordinate |
| 6, 11, 13 | start/profile, saved/tracker, connect/legal/error | medium |
| 12 | app.js | medium |
| 14-15 | clean-up, verification, brand exports | medium |

Do steps 1 to 5 and 7 to 8 first: that is the launch-critical path (landing + demo feed are what Product Hunt
visitors see). Ship them behind one deploy, verify, then continue.
