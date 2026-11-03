# JobLens v3 redesign + sign-in popup — design

Date: 2026-11-03. Owner: Saumya Dabi. Operator: the TUI session (this doc's author). Branch `v3`, worktree
`/home/opc/projects/joblens-wt/v3`, from main 58bf8a2 + branch `jdcheck` (64f0f91, the paused /check form work).

## Intent

JobLens launches on Product Hunt **today** (moved up from 7 Nov). Saumya wants "the best redesign possible" for the
launch, done end to end, as fast as possible with parallel agents, plus one concrete change: **sign-in becomes a popup
with all the sign-in options**, instead of sending people to the long `/connect` page.

## Decisions Saumya made (verbatim choices)

1. **Scope: keep the brand, rebuild the experience.** Same J-loupe logo, same DESIGN.md v2 "Cited" colours, Public
   Sans + Atkinson Mono, `[L4]` citation tokens. New layouts, stronger hierarchy and cards, a landing that shows the
   real product in action, and a desktop feed with job details beside the list.
2. **Timing: everything concluded today**, launch today; Product Hunt launch moves to today and its gallery screenshots
   are refreshed from the redesign.
3. **Approval:** "send me mockups if you are not sure, else go ahead end to end properly". The operator is sure of the
   direction (it is DESIGN.md v2, rebuilt); no mockup round. A Telegram preview goes out when renders exist, as
   information, not a gate.
4. **Popup triggers:** opens from every Sign in link and button, plus the moments that already ask (deep-check limit
   reached, guest saves). **Never on its own when a page loads.**

## Constraints (binding; from PRODUCT.md, DESIGN.md, the repo)

- Server-rendered Jinja + HTMX 2.0.4, one `app.css`, one `fit.css`, one `app.js`. No framework, no build step.
- CSP: `script-src 'self'` (no inline scripts, no `on*` handlers), `style-src 'self' 'unsafe-inline'`,
  `img-src 'self' data:`, `font-src 'self'`. No external CDNs, fonts or images.
- Every page works without JavaScript (forms post normally). JS is progressive enhancement.
- DESIGN.md v2 tokens are law: paper `#ffffff`, ground `#f6f7f9`, ink `#14171c`, ink-2 `#3f4652`, ink-3 `#5b6370`
  (floor for text), rule `#e3e6ea`, rule-strong `#848d98`, lens `#2348c9` (the ONLY accent), strong `#005766`,
  partial `#4a5260`, gap `#bd400d` (verdicts only), amber `#ffb000` only in the logo. Sentence case, no all caps, no
  eyebrows/kickers, tabular figures, verdict = shape + word + colour.
- Touch targets ≥ 44 px on touch viewports, ≥ 24 px on pointer viewports (the V1 sign-off sweep enforces this).
  No horizontal overflow at 1440/768/390/375. WCAG 2.1 AA contrast.
- Lighthouse mobile ≥ 90 Performance, ≥ 95 Accessibility / Best Practices / SEO on public pages.
- Honest copy: no fabricated testimonials, user counts, press, logos. Live index numbers only from the stats.
  Never name Saumya; never link the repo or call JobLens open source.
- `make check` green (ruff check + ruff format --check + pytest, ~1900 tests). Tests that pin old markup are
  updated deliberately; tests that pin behaviour/security (CSRF Origin check, SSRF guard, quota, AI opt-out,
  noindex on private pages, `?p=` on tokens, one score per job, feed order = shown score) are kept.
- Production: AWS EC2 behind CloudFront + Vercel rewrite (cutover in progress today by the Telegram session).
  The redesign ships with `make deploy REF=<sha>` after the cutover; the operator never deploys mid-cutover.

## Non-goals / anti-goals

- No new palette, fonts, logo or dark theme (Saumya chose "keep the brand").
- No new backend features beyond what a page needs to render (no new ranking logic, no schema migration).
- No auto-opening popup, no modal on page load, no dark patterns ("sign in to continue" walls). Value before account.
- Not touching the ingest, matching, Supabase, AWS or deploy code.

## Approaches considered (for the popup)

1. **Native `<dialog>` + `showModal()`, server-rendered once in `base.html`, with a no-JS fallback page `/signin`.**
   Every Sign in link is a real link to `/signin?next=<current path>`; app.js intercepts the click and opens the
   dialog instead. Focus trap, Esc and backdrop come from the platform. Works with HTMX swaps (event delegation).
   **Chosen**: smallest code, best accessibility, CSP-safe, degrades to a real page.
2. A `:target` CSS-only overlay (`/#signin`): no JS, but no focus trap, breaks the back button, conflicts with the
   existing `/connect#signin` anchors. Rejected.
3. A JS-built modal fetched over HTMX: an extra request per open and a flash of empty dialog. Rejected.

## The sign-in popup (spec)

- **Markup:** `partials/signin_dialog.html` (the body) wrapped once in `base.html` for guests only (`not signed_in`).
  `<dialog id="signin-dialog" class="signin-dialog" aria-labelledby="signin-h">`. Contents:
  - J-loupe brand mark (decorative) + heading `Sign in to JobLens` (id `signin-h`).
  - One line: `Keep your feed, saves and tracker, and get unlimited deep checks. Free.`
  - Provider buttons, full width, one per provider in PROVIDERS order (Google, GitHub, LinkedIn), each
    `<a class="btn btn-provider btn-{id}" href="/auth/login/{id}?next={next}">{provider_mark} Continue with {Name}</a>`.
    Google's button follows Google's sign-in branding (white, 1 px border `#747775`, the four-colour G, label
    "Continue with Google"). A provider without keys shows the disabled "Coming soon" form already used on /connect.
  - Reassurance list (3 short lines, icons from the `icon()` macro): `What you did as a guest moves into your account.`
    / `We get your name and email. Never a password, never your inbox.` / `One click deletes everything.`
  - Fine print: `Gmail job-alert sync is separate and optional: turn it on later in Connect.` (link to `/connect#signin`)
    and links to `/privacy` and `/terms`.
  - A close button (`icon-btn`, aria-label `Close`) top right, plus Esc and backdrop click.
- **next:** the dialog's links carry the page the user is on (`request.url.path` + query), passed through
  `safe_next` server-side already; when a trigger has `data-next`, app.js rewrites the provider hrefs to it before
  opening (e.g. the deep-check limit wants `/p/{id}/feed`).
- **Triggers** (all are plain links that work without JS; a click is the only way the dialog opens): every element
  with `data-signin` opens the dialog. That covers: the top-bar `Sign in` (all pages), returning-user notes (`Sign in to keep it`, invitation `Sign in`),
  `/saved` "Signing in keeps them", the deep-check limit bar, the `/check` and `/jobs/{id}/fit` spent-quota block,
  the fit report's sign-in offer, the job page meter box ("Sign in free for unlimited"), the landing close band
  fine print, and the first-save invitation (it already appears as an inline note; its button opens the popup).
  The existing per-provider buttons in those spots are replaced by ONE `Sign in` button that opens the popup
  (fewer, clearer buttons; the popup lists the providers).
- **No-JS / direct URL:** new route `GET /signin` renders `signin.html` (the same partial body as a page, Persuade
  mode, centred card). Signed-in users hitting `/signin` are redirected to `/account`. Every former
  `/connect#signin` link becomes `/signin?next=...` (the `/account` redirect for guests too). `/signin` is noindex.
- **Open/close behaviour (app.js):** delegate `click` on `[data-signin]` (and `a[href^="/signin"]`) → if
  `HTMLDialogElement` is supported: preventDefault, set provider hrefs' `next`, `dialog.showModal()`, focus the first
  provider button, remember the opener; on close return focus to the opener. Esc closes (native). Click on the
  backdrop (the dialog element itself, outside the inner panel) closes. Body scroll locks while open
  (`html:has(dialog[open])` overflow hidden). Without dialog support, follow the link to `/signin`.
- **Motion:** a 180 ms fade + 8 px rise of the panel, backdrop fade, `ease-out`; none under
  `prefers-reduced-motion`.
- **Layout:** 440 px wide panel, `--r-lg` radius, `--shadow-pop`, paper, padding 28-32 px; on ≤ 600 px it is a
  bottom sheet (full width, top radius only, safe-area padding), still a modal dialog.
- **/connect:** keeps its Gmail card, but the card's title becomes `Gmail job alerts` and its body shows: signed out →
  one `Sign in` button (opens the popup) plus "Gmail alert sync needs a Google sign-in"; signed in → the Gmail
  connect/sync controls as today. The four "sign-in" paragraphs shrink to the Gmail facts.

## The redesign (spec, page by page)

Direction: DESIGN.md v2 "Cited", rebuilt for hierarchy and density. The craft-floor rules apply; the existing
tokens are reused, not replaced. Every lane renders its pages at 1440 and 390 and fixes what one look shows.

### Shell (base.html, app.css shell rules)
- Top bar: unchanged structure; `Sign in` becomes a secondary button with a visible border (it read as easy to miss),
  `data-signin`. Guest meter stays. Footer: add `Sign in` (guests) and `Sample job feed`, keep 44 px rows on touch.

### Landing (landing.html) — Persuade
- Hero: one column of headline + lede + actions on the left (actions directly under the headline, no dead zone),
  a **live product window** on the right: a browser-framed mini feed showing 3 real-looking result rows (one checked
  with a cited line + `[L4]`, one capped with its gap, one estimate) drawn with the real card components, fictional
  data (Alex Rivera persona), labelled "Example". On ≤ 860 px it stacks under the actions.
- The AI-step row stays BEFORE the upload button in DOM, tab and visual order (RD-D11-2: picking a file submits at
  once, so the opt-out must be seen and set first; `tests/test_redesign_d11.py` pins it with Chromium), but shrinks to
  one compact line: the switch + "Use the AI step" + a one-line help ("Your resume text goes to a free AI provider
  for the deep check. Off: nothing leaves JobLens.").
- "Which is clearer, 1 or 2?": equal-height cards; option 2 is the real card.
- "How the 100 points split": one stacked 100-point bar (7 segments, labelled) above the table; the deep-check note
  becomes a 3-step mini diagram (requirement → cited line → points / cap).
- Sources: the live counts row (unchanged numbers source) + the source names as a wrapped list of plain chips.
- Privacy promises: keep the six, two columns, tighter.
- Close band unchanged in copy; its fine print `sign in free` becomes a `data-signin` link.

### Feed (feed.html, job_card.html, fit_badge.html, feed_results.html, deep_check.html) — Operate
- **Desktop ≥ 1061 px: list + detail split view.** Filters move into a compact top filter bar (chips row with
  "Filters" disclosure for the rest) so the page is two columns: the ranked list (~480 px) and a sticky detail pane
  (rest, `top: bar-h + 16px`, own scroll) that shows the selected job: title, company, meta, the score + state, the
  evidence rows (cited lines with tokens / cap line / gaps) or the estimate breakdown, and actions (Apply on the
  original site, Save, Full fit report, Open job page). Clicking a card title on desktop loads the pane via HTMX
  (`hx-get="/jobs/{id}/pane?p={pid}" hx-target="#job-pane"`, `hx-push-url` NOT used); the link's `href` stays the
  job page so middle-click/no-JS work. The first job is shown in the pane on load. Keyboard: j/k move the selection,
  Enter opens the job page (only when focus is in the list; never inside inputs).
- **Below 1061 px:** no pane; cards link to the job page as today; filters stay a disclosure.
- **Cards:** compact (desktop ≤ ~130 px, phone ≤ 240 px), one primary action (title link) + the save icon toggle.
  Hide null meta: never print "Applicants not shared" or "Pay not stated"; show pay first when present. De-duplicate
  "Remote · Remote". The estimate's "Closest overlap: …" line goes (it repeats on every card); an estimate card shows
  its top 2 matched skills as small chips only if they differ from the previous card's, else nothing.
- **Results head:** one line count + a `How scores work` popover/disclosure replacing the always-on paragraph.
- **Deep-check bar:** one row: status sentence, the tally as words ("1 strong fit, 2 good, 7 weak · 6 capped"), the
  meter, the action. Limit state: one `Sign in` button (popup) instead of three provider buttons.
- Feed order and the one-score rules (DR-022, RA-3/RA-4) are unchanged.

### Job page (job.html) + new pane partial (partials/job_pane.html)
- The pane partial is the job page's head + summary + evidence, reused by job.html's main column (one source).
- Route `GET /jobs/{job_id}/pane` (HTMX only; non-HTMX → 303 to `/jobs/{id}`), same access rules as `job_page`
  (`can_view_job`, `?p=` only for an owned profile), noindex, registered before `/jobs/{job_id}`.

### Other pages (polish to the same system)
- /start, /check (merge the jdcheck branch work, finish it), /saved, /tracker, /connect, /account, /privacy, /terms,
  /delete, error pages, /jobs/sample (same card + split view as the feed, public, indexable), /fit report.
- Each gets: page head per DESIGN.md, consistent panel rhythm, no null meta, 44 px targets, and the popup triggers.

## Verification (each lane, then the operator)

- Per lane: TDD markup tests in `tests/test_v3_*.py`; `make check` green; renders 1440/390 of the lane's pages with
  vision review; `scripts/v1_signoff.py` sweep on a scratch server: 0 FAIL on the lane's pages.
- Operator after merge: full `make check`; v1_signoff E2E + sweep 0 FAIL; Lighthouse mobile on /, /jobs/sample, a
  job page; Playwright check of the popup (opens from top bar and from the limit bar, Esc closes, focus returns,
  links carry `next`, `/signin` works with JS off); independent Opus review of the whole branch; impeccable
  finish-reviewer pass; then deploy to EC2 after the cutover, curl every public page, render production.
- Product Hunt: reschedule/launch today per Saumya, gallery images recaptured from production (1270×760).

## Rulings made while planning (operator's calls, Saumya can overrule)

- R1 Provider buttons say **"Continue with Google / GitHub / LinkedIn"** (one button covers sign-in and first-time
  sign-up; all three wordings are allowed by Google's branding rules). /connect and /account keep their own labels.
- R2 **The popup never opens by itself** (Saumya chose option 1; option 2, "plus once automatically after a few
  actions", was the one he turned down). It opens only when the user clicks a Sign in link or button. "The moments
  that already ask" keep their inline prompts, and the Sign in button inside each prompt opens the popup: the
  deep-check limit bar, the /check and /jobs/{id}/fit spent-quota block, the fit report's offer, the first-save
  invitation note (the D13 OOB note), the returning-user notes, /saved's note, the job page meter box. No
  `HX-Trigger`, no timer, no scroll trigger, no `open` attribute in server HTML, and `showModal()` is called only from
  a click handler.
- R3 **Split view only on the private feed** `/p/{id}/feed` (which includes the /demo feed that launch visitors see).
  `/jobs/sample` keeps a single list with the new cards (its evidence comes from the demo persona; a public pane
  would contradict it). The pane loads lazily (app.js, only when `min-width: 1061px` matches), so phones and the
  Lighthouse mobile runs never pay for it.
- R4 The pane partial reuses the existing partials (`evidence_map.html`, `fit_capnote.html`, the `score()` macro);
  job.html may keep its own markup (no risky refactor today).
- R5 The feed page may use a wider container (`max-width: 1360px`) at ≥ 1061 px for list + pane; every other page
  keeps 1200 px.
- R6 Cards drop the two absence facts ("Applicants not shared", "Pay not stated"); the job page keeps them as facts.
  The estimate line "Closest overlap: …" stays (DESIGN.md) but is not printed when it is identical to the previous
  card's line. DESIGN.md is updated by the operator at integration to match (v3 notes), not by the lanes.
- R7 The scorecard S7 walkthrough (`scripts/scorecard_cdp.py`) follows the new real path at desktop width: title
  click → pane → the pane's "Open the job page" link; at phone width the title still navigates. Same user flow, no
  weakened judge.

## Left to the builders

Exact CSS values inside the tokens, the pane's internal layout, copy polish within the voice rules, test names.
