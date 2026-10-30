---
name: JobLens
description: Every job board, one lens. An eye-test world for an evidence-backed job search.
colors:
  room: "#101820"
  room-raised: "#18232e"
  room-active: "#223040"
  room-rule: "#2b3a49"
  room-ink: "#f4f6f7"
  room-ink-muted: "#a9b4bf"
  chart: "#f2f4f5"
  paper: "#ffffff"
  ink: "#0f1419"
  ink-secondary: "#39424d"
  ink-muted: "#59636e"
  rule: "#d3d9de"
  rule-strong: "#a7b0b8"
  strong: "#17784a"
  strong-ink: "#11603a"
  strong-tint: "#ddf1e5"
  duochrome-green: "#46b873"
  partial: "#b07800"
  partial-ink: "#8a5a00"
  partial-tint: "#f8ebcc"
  gap: "#c42b2b"
  gap-ink: "#9e1f1f"
  gap-tint: "#fbe4e2"
  duochrome-red: "#f05a4f"
  lamp: "#ffd23f"
  lamp-tint: "#fff4c2"
typography:
  display-chart:
    fontFamily: "Optician Sans, Atkinson Hyperlegible, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(2.6rem, 1rem + 6.2vw, 6rem)"
    fontWeight: 400
    lineHeight: 1.02
    letterSpacing: "0em"
  display-page:
    fontFamily: "Optician Sans, Atkinson Hyperlegible, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(1.6rem, 1.1rem + 1.6vw, 2.35rem)"
    fontWeight: 400
    lineHeight: 1.08
    letterSpacing: "0em"
  display-section:
    fontFamily: "Optician Sans, Atkinson Hyperlegible, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(1.35rem, 1rem + 1.1vw, 1.85rem)"
    fontWeight: 400
    lineHeight: 1.1
    letterSpacing: "0em"
  score-numeral:
    fontFamily: "Optician Sans, Atkinson Hyperlegible, ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.9rem"
    fontWeight: 400
    lineHeight: 1
    letterSpacing: "0em"
  title:
    fontFamily: "Atkinson Hyperlegible, ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "0em"
  body:
    fontFamily: "Atkinson Hyperlegible, ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 400
    lineHeight: 1.55
    letterSpacing: "0em"
  small:
    fontFamily: "Atkinson Hyperlegible, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
  caption:
    fontFamily: "Atkinson Hyperlegible, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "0em"
rounded:
  sm: "6px"
  md: "10px"
  lg: "14px"
  pill: "999px"
spacing:
  s1: "4px"
  s2: "8px"
  s3: "12px"
  s4: "16px"
  s5: "24px"
  s6: "32px"
  s7: "48px"
  s8: "64px"
  s9: "96px"
components:
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.sm}"
    padding: "0 20px"
    height: "44px"
  button-primary-on-room:
    backgroundColor: "{colors.room-ink}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "0 20px"
    height: "44px"
  button-secondary:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "0 20px"
    height: "44px"
  button-quiet:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "0 14px"
    height: "38px"
  chip-filter:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.pill}"
    padding: "0 11px"
    height: "34px"
  chip-filter-selected:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.pill}"
    padding: "0 11px"
    height: "34px"
  tag-fresh:
    backgroundColor: "{colors.lamp}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "1px 8px"
  job-card:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "24px"
  chart-panel:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "32px 64px"
  topbar:
    backgroundColor: "{colors.room}"
    textColor: "{colors.room-ink}"
    height: "64px"
  cap-note:
    backgroundColor: "{colors.gap-tint}"
    textColor: "{colors.gap-ink}"
    rounded: "{rounded.sm}"
    padding: "12px 16px"
---

# Design System: JobLens

Companion files: [docs/design/RESEARCH.md](docs/design/RESEARCH.md) (evidence),
[docs/design/DIRECTION.md](docs/design/DIRECTION.md) (how this world was chosen, alternates),
[docs/design/REDESIGN_PLAN.md](docs/design/REDESIGN_PLAN.md) (file-by-file implementation),
[docs/design/design.json](docs/design/design.json) (sidecar: motion, shadows, breakpoints, component snippets),
prototype in [docs/design/prototype/](docs/design/prototype/) with screenshots in
[docs/design/shots/](docs/design/shots/).

## Overview

**The eye test for a job search.** JobLens reads the fine print for you: big claims at the top of the chart, and at
the bottom the lines that earn each point. The world is an optician's exam room: a dim blue-black room, a backlit
chart-white panel, Snellen-black type, the red/green duochrome test, the trial lens and the prescription slip.

Why this world (evidence in RESEARCH.md):
- The product's one claim nobody else can copy is that every point cites a line. An eye chart is the one object
  everybody knows whose whole job is proving you can read the small print.
- The name already is a lens; the world turns the name into a system instead of a magnifier icon.
- The duochrome test gives the verdict colours a real origin (red = gap, green = strong), so colour always means
  something (research principle 12).
- Atkinson Hyperlegible was designed by the Braille Institute for low-vision readers: legibility is literally the
  world's subject, and it already ships in the repo.
- It leaves both category ruts: the gradient SaaS dashboard with a percentage ring, and the cream-paper editorial
  look the current site uses.

Two modes, one world:
- **Persuade** (landing, connect/sign-in hero, close bands): the room owns the page. Dark room ground, the lit chart
  as the hero object, duochrome fields allowed at full bleed. Display type at chart scale.
- **Operate** (feed, job detail, JD Fit report, Check any JD, saved, tracker, profile, connect forms, privacy and
  terms): the room shrinks to the top bar; work happens on chart white. The world lends only type (Optician Sans for
  page titles and score numerals), palette (verdict colours and lamp), density, and one signature move: **the cap
  gauge** (a semicircular 0 to 100 scale with the must-have cap marked on it, drawn the same everywhere).

## Colors

Strategy: **Restrained on Operate** (neutrals plus verdict colours that carry meaning) and **Committed on Persuade**
(the room's blue-black owns 60%+ of the landing; duochrome red and green each own a full-bleed half in one band).

### Primary
- **Room** `#101820`: exam-room blue-black. Top bar on every page, landing hero and close band, footer.
- **Ink** `#0f1419`: Snellen black. Body text, primary buttons on light ground, gauge ticks, wires' neutral parts.
- **Paper** `#ffffff` and **Chart** `#f2f4f5`: paper is the lit panel (cards, chart, panels); chart is the working
  ground behind them.

### Verdict colours (the duochrome)
- **Strong** `#17784a` (ink `#11603a`, tint `#ddf1e5`): a requirement backed by a cited line. Filled check mark.
- **Partial** `#b07800` (ink `#8a5a00`, tint `#f8ebcc`): backed in part. Half-filled ring; dashed wire.
- **Gap** `#c42b2b` (ink `#9e1f1f`, tint `#fbe4e2`): no line supports it. Empty ring with a cross; no wire; the cap.
- **Duochrome red** `#f05a4f` and **duochrome green** `#46b873`: only as large fields (the landing band, the logo
  halves, the favicon). Ink text on them (5.5:1 and 7.4:1).

### Lamp
- **Lamp** `#ffd23f` (tint `#fff4c2`): "lit" means fresh. The posted-under-48-hours chip, and the focus halo. Nothing
  else may be yellow.

### Neutral
- Ink secondary `#39424d` (9.2:1 on chart), ink muted `#59636e` (5.5:1 on chart, 6.1:1 on paper; the floor for any
  text), rule `#d3d9de`, rule strong `#a7b0b8` (borders only, never text).
- On room: room ink `#f4f6f7` (16.5:1), room ink muted `#a9b4bf` (8.5:1), raised `#18232e`, active `#223040`,
  rule `#2b3a49`.

### Named Rules
- **The verdict rule.** Green, ochre and red mean strong, partial and gap, and nothing else. Never use them for
  buttons, links, brand accents or charts that are not verdicts. Success toasts use ink, not green.
- **The lamp rule.** Yellow means fresh (posted under 48 h) or keyboard focus. Not "new feature", not highlights.
- **Never colour alone.** Every verdict also carries a shape (filled check, half ring, empty ring with cross) and a
  word (Strong, Partial, Gap). The duochrome pair is the worst pair for red-green colour blindness; shape and word
  carry the meaning, colour is the third channel.
- **One name per number.** "Fit" (deep check) uses the verdict colour of its band on its gauge; "match" (first pass)
  uses ink-secondary on its gauge and the label "first pass". They never appear as two equal numbers on one card.

## Typography

Two families, both OFL, self-hosted woff2, no hosted font CSS:
- **Optician Sans** (display): an eye-chart face by Fábio Duarte Martins and Pedro Leal, drawn from historical
  optician charts. Caps only by design (lowercase maps to caps), wide proportions, 12.9 KB woff2, covers Latin plus
  numerals; it has no ₹ or $ glyphs, so prices are always set in Atkinson. Source:
  https://github.com/anewtypeofinterference/Optician-Sans (OFL 1.1). Prototype copy:
  `docs/design/prototype/fonts/optician-sans.woff2`.
- **Atkinson Hyperlegible** 400, 400 italic, 700 (text): already in `joblens/web/static/fonts/`. Distinct letterforms
  and slashed zero make figures and IDs (L4, 20, 60) unambiguous.

Subsetting (build step in REDESIGN_PLAN.md): Optician Sans to Basic Latin + Latin-1 punctuation; Atkinson to Latin,
Latin-1 Supplement, General Punctuation and ₹ (U+20B9) once a ₹-capable subset is generated (Atkinson has no ₹; the
system fallback renders it, which is acceptable).

### Hierarchy
| Role | Face | Size | Use |
|---|---|---|---|
| display-chart | Optician Sans | clamp(2.6rem to 6rem); row 2 3.6rem; row 3 1.7rem | Landing chart rows only. Max 6rem. |
| display-page | Optician Sans | clamp(1.6rem to 2.35rem) | One per page: page titles ("Your ranked jobs", job title on detail). |
| display-section | Optician Sans | clamp(1.35rem to 1.85rem) | Section and panel headings, state headings. |
| score-numeral | Optician Sans | 1.9rem card, 3.6rem report, 1.45rem mobile | Scores and tallies; tabular. |
| title | Atkinson 700 | 1.25rem (1.125rem mobile) | Job titles in lists; requirement text. |
| body | Atkinson 400 | 1.0625rem / 1.55 (1rem mobile) | All reading text; max 65ch. |
| small | Atkinson 400/700 | 0.9375rem | Meta rows, evidence quotes on cards, filters. |
| caption | Atkinson 400 | 0.8125rem | Captions, acuity notation, "via source". Never below 13px. |

### Named Rules
- **Chart caps are display only.** Optician Sans never sets a sentence longer than about eight words, a label under
  16px, or anything a user must read closely (quotes, requirements, prices). It is never letter-spaced.
- **No eyebrows.** No small tracked caps above headings. The heading carries itself.
- **Tabular numerals** for scores, counts, points, prices and dates (`font-variant-numeric: tabular-nums`).
- `text-wrap: balance` on headings, `pretty` on short body text.

## Layout

- Container 1200px max, gutter `clamp(1rem, 4vw, 2.5rem)`. Spacing scale s1 to s9 (4 to 96px). More space above a
  heading than below it.
- Breakpoints: 1061px+ desktop (lens shown, two-column report); 861 to 1060px (lens hidden, report single column with
  side panels in a row); 601 to 860px (top nav moves to the compact subnav row, filters above results, wire map
  stacks); up to 600px phone (375px is the design width).
- **Feed:** filter column 248px + results. Filters are a `<details>` that is open at 861px+ (opened by app.js; closed
  and usable without JS) and closed on phones with a summary "Filters, 3 active".
- **Report:** main column + 300px sticky side rail (track, match breakdown, free-check meter).
- **Phones:** cards switch to a two-column grid (gauge | title + company) with meta, evidence and must-have line
  full width below; actions in a two-button row. The first job card's title must be visible in the first 812px.

## Elevation & Depth

Flat by default; depth only where something is lit or lifted.
- `--shadow-card`: `0 1px 2px rgb(15 20 25 / .06), 0 6px 18px -10px rgb(15 20 25 / .22)` on cards.
- `--shadow-lift`: hover on job cards.
- `--glow`: the lit chart panel on the dark room: `0 0 0 1px rgb(255 255 255 / .06), 0 40px 90px -40px rgb(0 0 0 / .75)`.
- The trial lens: an ink rim ring + a metal ring as stacked spread shadows, plus a soft drop shadow.
No coloured halos, no glass, no gradients except the lens handle's metal.

## Shapes

- Radii: 6px (buttons, chart panel, tags, requirement and line cards), 10px (job cards, panels), 999px (filter chips,
  meter dots). Nested surfaces follow outer = inner + padding where they touch.
- Line weight: **1.75px** for every icon stroke, wire and rule-like mark (gauge ticks 1.25 to 1.5px). One weight,
  one ink.
- Circles mean "lens": the logo, verdict marks, meter dots, the trial lens. Do not use circles as decoration.

## Components

### Buttons
- Primary: ink on light ground, room-ink on the room. 44px min height (54px large), 6px radius, Atkinson 700.
  Hover darkens; active `translateY(1px) scale(.985)`; transitions name their properties (no `transition: all`).
- Secondary: paper with a 1.5px ink border. Quiet: transparent with a rule-strong border.
- One primary per view. On the landing, "Upload your resume" is primary and "Try with a sample resume" secondary.
- Button text names the action: "Upload your resume", "Deep check this job", "Apply on the original site", "Sign in
  with Google". Never "Submit" or "Get started".

### Chips and tags
- Filter chips: radio/checkbox inputs styled as pills; selected is ink-filled. Visible focus halo on the pill.
- Tag (workplace): 24px, 1px rule-strong border, ink-secondary text: Remote, Hybrid, On-site.
- Fresh tag: lamp background, ink text, clock icon: "19 h ago". Older ages: muted text, same icon, no fill.

### Cards / Containers
- **Job card** (feed): gauge column | main | actions. Main, in order: title (link to the job), company + place +
  workplace tag, meta row (age, competition, pay, "via source"), one evidence line, one must-have line.
  - Evidence line: verdict mark + requirement (bold) + "←" + the quoted resume line. When there is no deep check yet:
    "In the posting:" + up to 4 skill chips.
  - Must-have line: green "All 4 must-haves backed by your resume" | red "Capped at 69: PCI DSS compliance has no line
    in your resume" | muted "Not deep-checked yet…".
  - Competition: "About 20 applicants" / "Over 100 applicants" only when a source shares a count; otherwise
    "Applicants not shared". Pay: the stated range, or "Pay not stated".
  - Visited title turns ink-muted (`:visited`).
- **Panel**: paper, 1px rule, 10px radius, 32px padding (16 to 24px on phones).
- No nested cards: inside a panel, rows are separated by rules, not more boxes (requirement and resume-line tiles
  in the wire map are the one exception, because they are the wire endpoints).

### Inputs / Fields
- 40px+ height, 1px rule-strong border, 6px radius, paper ground, ink caret, label above, hint below in ink-muted.
- File upload: a real `<input type=file>` layered over the primary button (keyboard-focusable; the halo shows on the
  button via `:focus-within`).
- Errors: gap-ink text under the field naming the problem and the fix ("This PDF has no text layer. Export it again
  as text, or upload DOCX or TXT.").

### Navigation
- Top bar: room ground, 64px (56px phone): logo lockup left, main nav (Feed, Check a JD, Saved, Tracker, Connect),
  right side the free-check meter and Sign in (or the account menu). Current page: room-active pill.
- Below 861px the main nav moves to a horizontally scrolling subnav row under the top bar (44px targets, lamp
  underline for the current page).
- Landing nav: How the score works, Check a JD, Privacy, Sign in. No second CTA in the bar.

### Signature: the cap gauge
- Semicircle 0 to 100 (`viewBox 0 -12 120 76`, arc r=50, stroke 8 on cards and 14 on the report), 11 ticks at every
  10 points, filled to the score in the band colour (fit) or ink-secondary (match).
- When capped: the zone from the cap to 100 is tinted gap at 16 to 18% opacity and a gap-coloured cap line crosses
  the arc at 69 (one missing must-have) or 49 (two or more); the report labels it "cap 69".
- Below the arc: the numeral (Optician Sans), the band word ("Medium fit"), and on cards the kind ("deep check" or
  "first pass").
- Accessible name on the container: "Fit score 69 out of 100, medium fit, capped at 69 because one must-have is
  missing". The SVG is `aria-hidden`.

### Signature: the wire map (JD Fit report)
- Three columns: "What the job asks" (requirements, grouped Must-haves then Nice to have, in the posting's order
  within each group so users can cross-read the JD; do not re-sort by verdict) | 120px gutter |
  "What your resume says" (cited lines with IDs L2, L5…, then up to 3 unused lines faded).
- Each requirement tile has an end node on its right edge (filled green = strong, ochre ring = partial, dashed red
  ring = gap). Wires are cubic curves from the tile's right edge to the line's left node: solid green for strong,
  dashed ochre for partial. Gaps draw no wire.
- Hover or keyboard focus on a requirement fades everything else to 45% and thickens its wires; filters: All,
  Must-haves, Gaps (`aria-pressed`).
- Without JS, or below 861px, wires and the right column are hidden and each requirement shows its cited line inline
  under it ("L5 Led the checkout redesign…" or "No line in your resume supports this."). The inline citation is the
  source of truth; the wires are an enhancement.

### Verdict mark
- 20px circle. Strong: green fill + white check. Partial: ochre ring, left half filled. Gap: red ring + red cross on
  paper. Always followed by the word.

### Free-check meter
- Top bar: three 9px dots (filled = used) + "2 of 3 free deep checks left today". Side rail on the report: a
  three-segment bar + "1 of 3 left. Resets at midnight UTC. Sign in free for unlimited." Signed-in users see
  "Unlimited deep checks" and no dots.

## Do's and Don'ts

### Do:
- Quote the resume line, word for word, wherever a score is credited.
- Show the cap on the same mark as the score.
- State absences as facts: "Pay not stated", "Applicants not shared", "No line in your resume supports this."
- Label every sample as fictional, next to the sample.
- Keep live counts live and show "Synced 12 min ago".
- Keep everything usable by keyboard and at 200% zoom.

### Don't:
- Don't show a percentage ring or a bare number without its evidence.
- Don't use green, ochre or red for anything that is not a verdict; don't use yellow for anything but fresh or focus.
- Don't set sentences, quotes or prices in Optician Sans; don't letter-space it.
- Don't add eyebrows, numbered section markers (except real sequences like the four steps), gradient text, glass,
  hard offset shadows or coloured side borders.
- Don't hide the action: the upload and the sample are always in the landing's first viewport.
- Don't auto-scroll tickers or carousels.
- Don't invent testimonials, user counts, logos or outcome claims.

---

## Brand

- **Mark: the duochrome lens.** A trial lens seen face-on: a circle split vertically, duochrome red on the left and
  duochrome green on the right, an ink (or room-ink on dark) rim at 2.6/32 of the size, and a short handle at 45° to
  the lower right. It reads as a lens and a magnifier at 16px, and the halves are the product's verdicts.
  SVG sources: `docs/design/prototype/brand/mark.svg` (light ground), `docs/design/prototype/brand/favicon.svg`
  (room square, for favicon and app icons).
- **Wordmark:** "JobLens" set in Optician Sans (renders JOBLENS), 1.2rem in the top bar, mark at 30px, 10px gap.
  Minimum size: mark 16px, lockup 96px wide. Clear space: half the mark's width on every side.
- **On dark:** rim and handle in room-ink `#f4f6f7`. **On light:** ink `#0f1419`. Never on duochrome fields.
- **Tagline:** "Every job board. One lens." Product Hunt tagline must match the hero: "Every job board, one lens:
  jobs ranked by the lines in your resume."

## Motion

- One authored moment per surface; everything is visible by default.
- Landing: on load the chart comes into focus (`filter: blur(3px)` to 0, 900ms, `cubic-bezier(.16,1,.3,1)`) while the
  lens settles 18px into place. Off under `prefers-reduced-motion`.
- Report: the gauge fill draws from 0 to the score once (700ms, same ease) and the numeral counts up; the cap line
  appears after the fill passes it. Off under reduced motion (final state shown).
- Wire map: wires fade in 200ms after layout; hover/focus transitions 150ms on opacity and stroke width.
- Interaction: buttons 150ms on background/border/transform; cards 200ms on shadow. HTMX swaps: new content fades
  from opacity .4 to 1 in 150ms. No bouncing, no parallax, no scroll-triggered entrances on every section.

## Accessibility

- WCAG 2.1 AA: every text pair above is at least 4.5:1 (large display 3:1); measured values in Colors. Borders that
  carry meaning (verdict rings) are at least 3:1 against paper.
- Focus: 2px ink outline, 2px offset, plus a 5px lamp halo; on the room, the outline is room-ink. Never removed.
- Targets: 44px minimum for buttons and nav; filter pills 34px tall inside a 6px gap (meets 24px target spacing).
- Verdicts use shape + word + colour. Gauges have text equivalents. The wire map has an inline, no-JS citation list.
- Landing chart rows are `aria-hidden` decorations of a single real `<h1>` ("Every job board, one lens. Jobs ranked
  by the lines you wrote."); the lens magnifier is `aria-hidden` (it repeats a visible row).
- Tracker: every card has a stage `<select>`; drag and drop is an optional enhancement.
- Reduced motion respected globally. Text resizes to 200% without loss (no fixed heights on text containers).
- Language: plain English, sentence case, numbers as digits, no idioms that don't translate.

## Copy voice

Plain, specific, honest about limits, never hype. Sentence case. Name the thing and the number: "Capped at 69: PCI
DSS compliance has no line in your resume." Errors name the problem and the recovery. Limits never blame the user.
Key strings:
- Limit reached: "You've used today's 3 free AI checks. Your ranked feed, match scores, saved jobs and tracker all
  keep working. Sign in with Google or GitHub (free) for unlimited deep checks, or come back after midnight UTC,
  about 6 hours from now."
- Last free check: "This uses your last free deep check today."
- Fallback: "The free AI step was busy, so this job's band comes from the match score and there are no resume
  citations yet. We'll retry on your next visit, and it won't use one of your free checks."

## Surfaces

Mode per surface, layout, hierarchy, copy and states. Prototype files are named where they exist.

### Landing `/` (Persuade) — prototype `index.html`
- **First viewport (1440 x 900 and 375 x 812):** room ground; top bar; the lit chart panel centred (max 1060px,
  right margin reserved for the lens at 1061px+). Chart rows top to bottom with acuity notation (6/60 … 6/6) in the
  left margin: "Every job" (6rem) / "board. One lens." (3.6rem) / "Ranked by lines you wrote" (1.7rem) / a rule /
  the example job line ("81, high fit for Senior Data Analyst at Northwind Freight, Pune, posted 19 h ago") / three
  evidence rows (strong, partial, gap) / the action foot: Upload your resume (primary, real file input) + Try with a
  sample resume (secondary) + fine print (no account, formats, 24 h, 3 free checks). Caption "Example result.
  Fictional resume, fictional job." at the panel's top-left. The trial lens overlaps the right edge and magnifies the
  strong row's quote.
- Then: live index ledger on the room (counts + "Synced 12 min ago", from stats; "Index counts are unavailable right
  now. The feed still works." when missing) / "Which is clearer, 1 or 2?" (a blurred generic 87% card vs the JobLens
  capped 69 card) / the duochrome band (Gap | Strong, full bleed) / the steps + "Rx" slip of how the match score
  splits 100 points (from `view.COMPONENTS`) / privacy promises / close band on the room with both actions / footer.
- Mobile: lens hidden, acuity notation hidden, rows at 2.35 / 1.55 / 0.98rem, buttons full width; the upload button
  sits above 700px.

### Upload / start `/start` (Operate)
- Page title "Upload your resume". One panel: a large drop target (the whole panel is the label for the file input;
  "Drop a PDF, DOCX or TXT here, or choose a file", 5 MB), the AI step toggle with its one-line privacy note, and the
  primary "Rank my jobs". Right/below: "Or try a sample resume" quiet link.
- States: uploading ("Reading your resume… usually under 2 seconds"), parse error (scanned PDF: "This PDF has no text
  layer…"), too large ("This file is 7.2 MB. The limit is 5 MB."), success redirects to the profile/preferences
  editor, then the feed.

### Feed `/p/{id}/feed` (Operate) — prototype `feed.html`
- Top bar + (demo) banner on room-raised: "Demo with a fictional resume: Alex Rivera, product manager. It expires in
  24 hours." + "Upload yours".
- Page head: "Your ranked jobs" + one-line lede + "Edit profile and preferences". Filters (posted within, fit band,
  workplace, level, sources, hide capped) as a details panel. Results head: count in Optician Sans + "jobs match,
  best fit first" + sort note. Deep-check bar: lens mark + status + tallies (high, medium, low, capped) + "How fit
  works". Then the "Your jobs" strip (private jobs) when present, then cards.
- Deep-check bar states: running ("Reading your top 10 against your resume… 4 of 10 done", polled by HTMX, live
  region announces completion), done, partial fallback ("7 of 10 read; 3 used the match score because the free AI
  step was busy"), limit reached (the limit panel replaces the bar's action).
- Empty: no matches at all ("No open jobs match this profile yet. Widen your titles or places.") with "Edit
  preferences"; empty after filters names the filter and offers to relax it (prototype `states.html`).

### Job detail `/jobs/{id}` (Operate)
- Header: job title (display-page), company, place, workplace tag; meta row (age, competition, pay, type, level);
  "Seen on" source badges; primary "Apply on the original site", secondary "Save". Closed/hidden banners in
  gap-tint/ink-muted panels ("This posting has closed. It stays here so your tracker still makes sense.").
- Body: the JD Fit report (below) when a deep check exists; otherwise a panel "No deep check for this job yet" with
  "Deep check this job" (uses 1 free check; the button says so) or, for guests at the limit, the limit panel. Then
  "The posting" (description text, 65ch).
- Side rail: track (stage select + note), match score breakdown table, free-check meter.

### JD Fit report (Operate) — prototype `report.html`
- Summary panel: big cap gauge (260px) with numeral and "Medium fit, capped"; "JD Fit report" heading; "8
  requirements found in the posting, 5 of them must-haves"; tallies with verdict marks; the cap note in gap-tint
  ("Capped at 69. One must-have, … has no line in your resume. Without the cap this would read 78.").
- Wire map panel (signature, above). Tailored bullets panel: five rows, left the source line with its ID in muted
  text, right the rewrite; under each, a guard result: green "No new numbers or skills" or ochre "“12%” isn't in your
  line. Removed from the copy unless you add it to your resume." Header shows "4 of 5 pass the guard". A "Copy all
  passing bullets" quiet button.
- Gap talking points: one block per gap: the requirement with its gap mark, a quoted script built only from cited
  lines, and a red "Don't claim…" line. Nice-to-have gaps say they rarely end an application.
- States: generating (skeleton rows in rule colour, "Reading 8 requirements…", no spinner), fallback (no citations,
  band from match), error ("The deep check failed for this job. It didn't use a free check. Try again.").

### Check any JD `/check` (Operate) — prototype `check.html`
- Title "Check any job description"; lede; one panel: textarea (label "Job description", placeholder "Paste the full
  posting, including requirements", hint about pasting a Greenhouse/Lever/Ashby/Workable/Workday link instead),
  resume in use ("Using Alex Rivera (sample). Upload a different resume"), primary "Check my fit" + the cost line
  ("Uses 1 of your 2 remaining free deep checks today."). Result renders the JD Fit report below the form (HTMX).
- States: too short ("This looks like a title, not a description. Paste the requirements too."), no resume yet
  (upload inline), limit reached (limit panel; the textarea keeps its text).

### Saved `/saved` (Operate)
- Title "Saved jobs" + count. Rows (not cards): gauge mini (40px) + title/company + age + stage select + remove.
  Sorted by fit, then age; closed postings sink with a "Closed" tag.
- Empty (prototype `states.html`): "Nothing saved yet" + the strongest unsaved match + "Open my ranked jobs".
  Guest note: "Saved jobs are kept for 24 hours. Sign in to keep them."

### Tracker `/tracker` (Operate)
- Kanban with five columns: Saved, Applied, Interview, Offer, Rejected; column header = stage name + count in
  Optician Sans. Cards: title, company, mini gauge, "Applied 3 days ago", note preview, stage `<select>` (the
  keyboard path; changing it moves the card via HTMX and announces "Moved to Interview"). Drag is an enhancement.
- Mobile: columns become a segmented control (stage tabs) above a single list.
- Empty column: one muted line ("Nothing in Interview yet."). Empty board: "Save a job from your feed to start
  tracking it."

### Connect and sign-in `/connect` (Persuade top, Operate below)
- Top band on the room: "Bring in your own jobs" + the three paths as rows (not cards): Paste a job link (inline
  form), Gmail alert sync (read-only, what it reads, "JobLens never asks for a platform password"), Browser
  extension (pairing token). Sign-in panel: "Sign in with Google", "Sign in with GitHub", LinkedIn "coming soon"
  (disabled with a reason). Each provider's privacy line sits under its button.

### Privacy `/privacy`, Terms `/terms`, Delete `/delete` (Read)
- Chart-white page, 65ch column, display-page title, Atkinson body at 1.0625rem/1.6, section headings in
  display-section. The four privacy promises repeat at the top as a list. Delete: one panel with what will be
  deleted (list) and a single destructive button in gap colour, "Delete everything now", with a typed confirmation
  only for signed-in users.

### Error / 404 (Operate) — prototype `states.html`
- 404: a mini chart ("404 / This page / isn't on the chart") + "The link may be old, or the job may have closed and
  left the index." + "My ranked jobs" and "Home". 500: "Something broke on our side. Your data is safe. Try again in
  a minute." + status link.

### Empty and limit states — prototype `states.html`
- Limit reached (guest): lens mark + "You've used today's 3 free AI checks" + what still works + Sign in with
  Google / GitHub + Back to my jobs + reset time + "We never ask for a job-board password."
- Before the limit: the meter is always visible; the last check's button says "Deep check (your last free one
  today)".

### Mobile at 375px
- Top bar 56px (logo, meter dots "2 of 3", Sign in), subnav row (44px), page content at 16px gutters. Feed: title +
  Edit profile on one row, filters collapsed, compact deep-check bar, first card's title above 650px. Report: gauge
  centred, tallies wrap, wire map stacked with inline citations, tailored bullets one column. No horizontal scroll
  except the subnav.
