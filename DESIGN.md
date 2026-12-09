---
name: JobLens
description: Every job board, one lens. "Cited" - a calm, white, exact, type-led world where every point of a score cites the resume line that earned it.
colors:
  paper: "#ffffff"
  ground: "#f6f7f9"
  ink: "#14171c"
  ink-secondary: "#3f4652"
  ink-muted: "#5b6370"
  rule: "#e3e6ea"
  rule-strong: "#848d98"
  lens: "#2348c9"
  lens-deep: "#1a3699"
  lens-tint: "#eaeffc"
  lens-tint-hover: "#dde5fb"
  strong: "#005766"
  strong-tint: "#e0f0f2"
  partial: "#4a5260"
  partial-tint: "#eef0f3"
  gap: "#bd400d"
  gap-ink: "#8f300a"
  gap-tint: "#fdeee7"
  brand-ink: "#0f1419"
  brand-amber: "#ffb000"
  on-ink: "#f4f6f8"
  on-ink-muted: "#b9c0ca"
typography:
  display-hero:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "clamp(2.5rem, 1.35rem + 3.6vw, 4.5rem)"
    fontWeight: 700
    lineHeight: 1.02
    letterSpacing: "-0.03em"
  display-section:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "clamp(1.75rem, 1.2rem + 1.8vw, 2.75rem)"
    fontWeight: 700
    lineHeight: 1.08
    letterSpacing: "-0.025em"
  display-page:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "clamp(1.625rem, 1.3rem + 1vw, 2rem)"
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: "-0.02em"
  display-job:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "clamp(1.625rem, 1.2rem + 1.4vw, 2.25rem)"
    fontWeight: 700
    lineHeight: 1.12
    letterSpacing: "-0.022em"
  heading-panel:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.015em"
  title-card:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.01em"
  score-card:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.75rem"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "-0.025em"
  score-report:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "4.75rem"
    fontWeight: 700
    lineHeight: 0.9
    letterSpacing: "-0.04em"
  lede:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
  body:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.55
    letterSpacing: "0em"
  small:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
  meta:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "0em"
  caption:
    fontFamily: "Public Sans, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "0em"
  data-id:
    fontFamily: "Atkinson Hyperlegible Mono, ui-monospace, SFMono-Regular, Menlo, monospace"
    fontSize: "0.8125rem"
    fontWeight: 600
    lineHeight: 1.35
    letterSpacing: "0em"
rounded:
  token: "4px"
  sm: "6px"
  control: "8px"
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
  topbar:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    height: "64px"
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.control}"
    padding: "0 18px"
    height: "44px"
  button-primary-large:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.control}"
    padding: "0 24px"
    height: "52px"
  button-secondary:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 18px"
    height: "44px"
  button-quiet:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "36px"
  button-on-ink:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 24px"
    height: "52px"
  icon-button:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    height: "40px"
  chip-filter:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.pill}"
    padding: "0 12px"
    height: "32px"
  chip-filter-selected:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.pill}"
    padding: "0 12px"
    height: "32px"
  tag-yours:
    backgroundColor: "{colors.lens-tint}"
    textColor: "{colors.lens-deep}"
    rounded: "{rounded.token}"
    padding: "2px 8px"
  citation-token:
    backgroundColor: "{colors.lens-tint}"
    textColor: "{colors.lens}"
    rounded: "{rounded.token}"
    padding: "1px 5px"
  popover:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "12px 14px"
  job-card:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    padding: "20px 22px"
  panel:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "28px 30px"
  deep-check-bar:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "14px 18px"
  cap-note:
    backgroundColor: "{colors.gap-tint}"
    textColor: "{colors.gap-ink}"
    rounded: "{rounded.sm}"
    padding: "12px 16px"
  close-band:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    padding: "96px 0"
  footer:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink-muted}"
    padding: "32px 0 40px"
---

> **2026-12-09, DR-042: the look is now "Loupe"** (`docs/design/prototype-3/c-loupe.html`). It replaces the "Cited"
> colours and type below (DR-023, DR-024): a deep indigo field (`#1e1a5c`) for the top bar, landing hero and footer;
> white rounded cards on a cool ground (`#f1f2fa`); lens violet (`#4c3fe0`) for actions, links and focus; sky
> (`#c9e3ff`) for the fit-check bar and the account mark; verdicts teal `#0b6b61` / slate `#5c6278` / brick `#b0391a`,
> still shape + word + colour. Type: Atkinson Hyperlegible Next (text, 800 for titles) and Atkinson Hyperlegible Mono
> (line ids only). Buttons and nav items are pills. A checked score sits in a **lens ring** filled to the score
> (brick when capped); an estimate keeps its word and hatched bar. Phones get a bottom tab bar with the four places
> (DR-043). Layout, components and copy rules below still hold; where a colour or font below disagrees, the tokens
> at the end of `joblens/web/static/app.css` win.


# Design System: JobLens

Version 2, direction A "Cited" (replaces the eye-test world of v1). Companion files:
[docs/design/RESEARCH-2.md](docs/design/RESEARCH-2.md) (evidence, 71 sources),
[docs/design/DIRECTION-2.md](docs/design/DIRECTION-2.md) (why this world, the colourway and type tests, alternates),
[docs/design/REDESIGN_PLAN-2.md](docs/design/REDESIGN_PLAN-2.md) (file-by-file build in four waves),
[docs/design/design.json](docs/design/design.json) (sidecar: motion, shadows, breakpoints, component snippets),
prototype in [docs/design/prototype-2/](docs/design/prototype-2/) (`landing.html`, `feed.html`, `report.html`,
`styles.css`) with renders in `docs/design/prototype-2/shots/` and the test pages in `prototype-2/evidence/`.
The v1 files (DIRECTION.md, REDESIGN_PLAN.md, prototype/, shots/) stay as history; they are not the spec.

## Overview

**Cited.** The score is a set of claims you can check, so the interface looks like a well-edited document: white,
calm, exact, led by type, with one signature mark: the **citation token** `[L4]`, set in mono and lens blue, that
ties a credited requirement to line 4 of the user's resume. The JD Fit report is a **fit receipt**: one line per
requirement, its verdict, its citation and its points, the cap as its own line, and the total.

Why this world (evidence in RESEARCH-2.md §5 and DIRECTION-2.md):
- It is the positioning, drawn. No competitor shows line-to-requirement evidence or caps its own score; a citation
  token on every credited requirement makes the claim visible on every surface.
- It suits the real scene: an active switcher triaging 5 to 30 roles a week, at lunch or on a commute, wants calm,
  dense, legible screens that are quick to trust, not a costume.
- It keeps what was true in v1: legibility first, verdicts by shape + word + colour, the cap on the same mark as the
  score, "Which is clearer, 1 or 2?", the 100-point split, live counts with sync time, the privacy promises and the
  honest voice. It drops the costume: Optician Sans, the duochrome red/green, the loupe and magnifier pictures, acuity
  notation and "Rx", the dark exam-room hero and the 11-tick gauge on every card.

Two modes, one world:
- **Persuade** (landing, the top of connect/sign-in, close bands): paper ground, one big sentence-case headline, the
  product itself as the hero (a real-looking result annotated in the margin), and an ink close band. Ambition shows
  as scale and exactness, not decoration.
- **Operate** (feed, job page, JD Fit report, Check a JD, saved, tracker, connect forms, account, privacy, errors):
  ground `#f6f7f9` behind paper panels, compact rows, one primary action per card, numbers in tabular figures, IDs in
  mono. Brand lives in precise details: the token, the cap tick, the focus ring, the fresh dot.

## Colors

Strategy: **Restrained.** Neutrals carry the page; lens blue is the only accent (links, focus, the citation token, the
fresh dot); three verdict colours carry meaning and nothing else; amber lives only in the logo.

### Neutrals and grounds
- **Paper** `#ffffff`: cards, panels, the landing page, the top bar.
- **Ground** `#f6f7f9`: the working ground behind app panels. Never on the landing (two grounds there: paper and ink).
- **Ink** `#14171c`: text, primary buttons, the score fill, the close band and the landing footer.
- **Ink secondary** `#3f4652`: secondary text, company lines, explanations.
- **Ink muted** `#5b6370`: the lowest text tone (meta rows, captions, column heads). Floor for any text.
- **Rule** `#e3e6ea`: hairlines and card borders (decorative, not a boundary that must be seen).
- **Rule strong** `#848d98`: boundaries that must be seen: input and checkbox borders, secondary button border,
  the used meter dot (3.36:1 on paper, 3.14:1 on ground).
- **On ink** `#f4f6f8` and **on ink muted** `#b9c0ca`: text on the close band and landing footer.

### Accent: lens blue
- **Lens** `#2348c9`: links, focus rings, the citation token text, footnote markers on the landing, the fresh dot.
- **Lens deep** `#1a3699`: link hover, token hover text, the "Your job" tag text.
- **Lens tint** `#eaeffc` (hover `#dde5fb`): the token's ground, the "Your job" tag, text selection.

### Verdict colours (CVD-safe)
- **Strong / backed** `#005766`, tint `#E0F0F2`: a requirement backed by a cited line. Filled disc with a check.
- **Partial** `#4A5260`, tint `#EEF0F3`: backed in part. A neutral half-filled ring; no third hue to tell apart.
- **Gap** `#BD400D`, tint `#FDEEE7`, text on tint `#8f300a`: no line supports it. An empty ring with a cross; the cap.
- Under deuteranopia the strong/gap pair stays 42.9 CIEDE2000 apart (v1's red/green pair: 13.4), with a 1.53:1
  lightness step on top of hue, shape and word (RESEARCH-2 §5b). There is no red/green pair anywhere.

### Brand-only
- **Brand ink** `#0f1419` and **brand amber** `#ffb000`: the J-loupe tile and its focal dot. Amber never appears in
  the UI (not for fresh, not for warnings, not for highlights).

### Contrast (WCAG 2.1, measured)
| Pair | Ratio | Use |
|---|---|---|
| ink on paper / ground | 17.96 / 16.76 | text |
| ink secondary on paper / ground | 9.51 / 8.87 | secondary text |
| ink muted on paper / ground | 6.06 / 5.66 | meta, captions (floor) |
| ink muted on lens tint | 5.27 | text inside a tinted row |
| lens on paper / ground | 7.39 / 6.89 | links |
| lens on lens tint | 6.42 | the citation token |
| lens deep on lens tint hover | 8.21 | token hover |
| paper on lens | 7.39 | text on a lens fill (not used in the v2 prototype) |
| strong on paper / tint / ground | 8.22 / 7.01 / 7.67 | Strong verdict word |
| partial on paper / tint | 7.87 / 6.90 | Partial verdict word |
| gap on paper / tint / ground | 5.38 / 4.76 / 5.02 | Gap verdict word, cap label |
| gap ink on gap tint | 7.15 | cap note body text |
| paper on ink | 17.96 | primary button, close band text |
| on ink / on ink muted on ink | 16.58 / 9.80 | close band, landing footer |
| rule strong on paper / ground | 3.36 / 3.14 | UI boundaries (3:1 non-text minimum) |
| ghost button border `#6b7380` on ink | 3.75 | secondary button on the close band |
| amber on brand ink | 10.10 | the logo dot (graphic) |

### Named Rules
- **The verdict rule.** Teal, slate and burnt orange mean strong, partial and gap, and nothing else: never buttons,
  links, brand accents, toasts or charts that are not verdicts. Success messages use ink.
- **Never colour alone.** Every verdict carries shape + word + colour: filled check disc "Strong", half ring
  "Partial", crossed ring "Gap". The word is always visible text, not only an aria-label.
- **One accent.** Lens blue is the only non-verdict colour in the UI. If something wants emphasis, it gets weight or
  size, not a new hue.
- **Fresh is text plus a dot.** "2 h ago" in ink 600 with a 7 px lens dot before it (posted under 48 h). No fills.
- **Hatching means "not reached".** Estimate bars are hatched slate (a first pass, not a reading); the zone above a
  cap is hatched gap tint (points the score cannot reach). Nothing else is hatched.

## Typography

Two families, both SIL OFL 1.1, self-hosted woff2, subset, no hosted font CSS (CSP `font-src 'self'`):
- **Public Sans** (variable, 100 to 900) for all text and display: headlines, titles, body, buttons, scores, counts,
  ages and pay. USWDS's neutral grotesque; plain zero, tailed `l`, distinct `I`/`l`/`1`, ₹ U+20B9 present, no
  Reserved Font Name. Subset (Latin, Latin-1, General Punctuation, ₹, €): **27.0 KB**.
  Source: github.com/google/fonts `ofl/publicsans`. Prototype: `prototype-2/fonts/public-sans.woff2` + OFL copy.
- **Atkinson Hyperlegible Mono** (variable, 200 to 800) for identifiers only: citation tokens `[L4]`, line IDs `L7`
  in the evidence map and bullets, landing footnote markers. Braille Institute; slashed zero by design, which is right
  for IDs. No ₹, so money is never set in mono. Subset: **19.6 KB**. Source: github.com/google/fonts `ofl/`.
- Total **46.6 KB** for two files (v1: 65.9 KB across four).

**Changed from the brief's default (owner-visible):** the brief's default text face, Atkinson Hyperlegible Next, ships
only a slashed zero (glyphs `zero` and `zero.tf`, no plain alternate, no `zero` feature; measured with fontTools), so
"₹10–15 LPA", "10 yrs", "2025", "100 points" and "Posted 10 h ago" read as "1Ø" in prose and pay. The comparison strip
(`prototype-2/evidence/type-strip.png`: Next, IBM Plex Sans, Public Sans, plus Mono) shows Plex and Public Sans both
fix it; Public Sans wins because Plex carries IBM's identity and a Reserved Font Name ("Plex") that complicates
shipping a subset. Full reasoning in DIRECTION-2.md. Atkinson stays where its legibility story matters most: the IDs
the whole product is about. Next's subset is kept in `prototype-2/evidence/fonts/` for the test page only.

Also changed: scores, counts and ages use **Public Sans with tabular figures**, not the mono, because the mono's
slashed zero would make "100" and "10 h" read as code and the mono has no ₹. Only identifiers are mono.

### Hierarchy
| Token | Face | Size (desktop / phone) | Use |
|---|---|---|---|
| display-hero | Public Sans 700 | clamp(2.5rem…4.5rem) / 2.375rem | Landing h1 only. Max 15ch measure, 3 lines at 1440. |
| display-section | Public Sans 700 | clamp(1.75rem…2.75rem) | Landing section h2s, close band h2 (to 3rem). |
| display-page | Public Sans 700 | clamp(1.625rem…2rem) | App page titles ("Your ranked jobs", "Saved"). |
| display-job | Public Sans 700 | clamp(1.625rem…2.25rem) | The job title on the job page and report. |
| heading-panel | Public Sans 700 | 1.375rem | Panel headings ("Fit receipt", "Evidence map"); rail 1rem. |
| title-card | Public Sans 700 | 1.125rem / 1.0625rem | Job titles in lists; landing specimen 1.3125rem. |
| score-card | Public Sans 700 tnum | 1.75rem / 1.375rem | The one score on a card. |
| score-report | Public Sans 700 tnum | 4.75rem / 3.5rem | The score on the report. |
| lede | Public Sans 400 | 1.125rem / 1.0625rem | Landing intro lines, section intros (max 60ch). |
| body | Public Sans 400 | 1rem / 1.55 | Reading text, quotes, bullets (65 to 75ch). |
| small | Public Sans 400/600 | 0.9375rem | Company lines, evidence lines, explanations. |
| meta | Public Sans 400 | 0.875rem | Meta rows (age, applicants, pay, source), footers. |
| caption | Public Sans 400/600 | 0.8125rem | Captions, column heads, state words. Never below 13 px. |
| data-id | Atkinson Mono 600 | 0.8125rem | `[L4]`, `L7`, footnote markers. |

Weights: 400 text, 600 labels and emphasis inside text, 700 headings, titles and scores. Tracking: -0.03em at hero
size easing to 0 at 1rem; never positive tracking; never all caps.

### Named Rules
- **Sentence case everywhere.** Headlines, buttons, nav, table heads. No `text-transform`.
- **No eyebrows or kickers.** No small label above a heading; the heading carries itself.
- **Tabular figures** on every number (`font-variant-numeric: tabular-nums` on body).
- **Quotes are curly and attributed.** Resume lines in “ ” with their token; JD phrases in “ ” in running text.
- `text-wrap: balance` on headings, `pretty` on paragraphs and table help text.

## Layout

- Container 1200 px max, gutter `clamp(16px, 4vw, 40px)`. Spacing scale s1 to s9 (4 to 96 px); more space above a
  heading than below it; tight groups (4 to 8 px) inside a card, 16 to 24 px between groups, 56 to 104 px between
  landing bands.
- **Breakpoints:** phone ≤ 600 px (design width 390), tablet 601 to 860, small desktop 861 to 1060, desktop ≥ 1061
  (design width 1440).
- **Landing grid:** 12 columns, 24 px gaps. Hero h1 spans 7, intro + actions span 5; the specimen card spans 7 with
  its margin notes in columns 9 to 12 (≥ 1061 px); the notes become a numbered list under the card below that.
- **Feed:** filter sidebar 236 px + results (gap 32 px) at ≥ 861 px; below that a closed "Filters · 2 active"
  disclosure above the results. Results: header (count + one explanation), deep-check bar, the list, "Show 20 more".
- **Job page and report:** main column + 288 px sticky rail (gap 40 px) at ≥ 1061 px; below, the rail follows the
  content (track, deep checks, where it was seen).
- **Density targets:** desktop card ≈ 120 to 200 px; phone compact card ≈ 195 to 240 px, at least three cards per
  844 px viewport (prototype: ~3.9).
- Long content: company names wrap (`overflow-wrap: anywhere`), titles wrap to two lines, pay strings never split
  inside a range (`white-space: nowrap` on each meta item), non-Latin place names use the system fallback.

## Elevation & Depth

Flat by default. Depth only where something floats or is the subject.
- `--shadow-specimen`: `0 1px 2px rgb(20 23 28 / .05), 0 24px 48px -28px rgb(20 23 28 / .30)`: the landing's example
  result card and option 2 in "Which is clearer".
- `--shadow-pop`: `0 2px 4px rgb(20 23 28 / .06), 0 12px 32px -12px rgb(20 23 28 / .28)`: popovers, menus.
- App panels and lists: 1 px rule border, no shadow. No coloured halos, no glass, no gradients, no offset shadows.

## Shapes

- Radii: 4 px (token, tags), 6 px (cap note, nav pills, small controls), 8 px (buttons, inputs, icon buttons),
  10 px (panels, lists, popovers), 14 px (the landing specimen and option cards), 999 px (filter chips, meter dots).
- Strokes: 1.75 px for icons; 2 px for the cap tick on cards, 3 px on the report; bars 6 px (cards, points table) and
  12 px (report).
- Circles mean a verdict or a count: verdict marks, meter dots, the fresh dot. Not decoration.

## Components

### Top bar
- Paper, 64 px (56 px phone), 1 px bottom rule, sticky. Left: the lockup (28 px tile + "JobLens" 700 at 1.1875rem).
- App nav: Feed, Check a JD, Saved, Tracker, Connect; 36 px pills, ink secondary 600; current page = ink text on
  ground with a 2 px ink underline (`aria-current="page"`). Landing nav: How the score works, Check a JD, Privacy.
- Right: the deep-check meter ("●●○ 2 left today"; "2 left" on phones), then "Sign in" (quiet button) or, signed
  in, an account button with the user's initial that opens a menu (Account, Sign out).
- ≤ 860 px: the nav collapses into a "Menu" icon button (a `<details>` disclosure, no script) opening a 210 px sheet
  of 44 px links; the meter and Sign in stay visible.
- Demo strip (demo and sample feeds only): one line under the top bar, "Demo with a fictional resume: Alex Rivera,
  product manager. It expires in 24 hours. Upload yours"; phones: "Demo · fictional resume, Alex Rivera  Upload yours".

### Buttons
- **Primary:** ink fill, white text, 44 px (52 px large), 8 px radius, Public Sans 600 0.9375rem (1rem large). Hover
  `#2a2f37`; active `translateY(1px)`; transitions list their properties (background-color, border-color, transform;
  150 ms). One primary per view.
- **Secondary:** paper, ink text, 1 px rule-strong border; hover border ink.
- **Quiet:** transparent, 1 px rule border, 36 px; for Sign in and low-stakes actions.
- **On ink:** white fill (primary) and a ghost with a `#6b7380` border (secondary) on the close band.
- **Icon button:** 40 × 40, 1 px rule border, 18 px icon at 1.75 px stroke; `aria-label` names the action and the
  object ("Save Senior Product Manager, Payments"); toggles use `aria-pressed` and fill the icon when on.
- Disabled: no faded 45% buttons; use ink muted text on ground with a rule border, `aria-disabled`, and the reason
  in text next to it ("0 left today").
- Destructive: an ink primary button labelled with the consequence ("Delete everything now"), on a confirmation page
  that names what goes. Never a verdict colour (gap means a missing requirement, not danger).
- Labels name the action: "Upload your resume", "Try with a sample resume", "Deep check top 10", "Apply on the
  original site", "Copy the 4 passing bullets".

### Chips and tags
- **Filter chip:** 32 px pill, paper, 1 px rule, ink secondary 500 0.875rem; selected = ink fill, white text,
  `aria-pressed="true"`. Chips are filters only; they never show skills on cards.
- **Tag:** 4 px radius, 0.8125rem 600: neutral (ground, rule border) for facts; **Your job** (lens tint, lens deep,
  lock icon, "Your job · only you see it") marks a private job the user brought in.
- No keyword pills on cards (the pattern the positioning rejects); the only place keyword pills appear is option 1
  of "Which is clearer", clearly labelled as the typical pattern.

### Score bar with cap (one score per job)
> **Amended 2026-12-08 (DR-037).** An estimate is shown as a band word (High 75+, Medium 60 to 74, Low under 60) with
> "estimate" and a hatched bar filled in three steps, never as a 0 to 100 number. Only a checked score is a number.
> Page 1 lists checked jobs first under "Checked against your resume", then "Not checked yet, ranked by estimate".
- One number per job with a **state word**: "estimate" (first pass: seven signals, 100 points) or "checked" (the
  deep check read the posting requirement by requirement). Capped scores add "capped" in gap colour.
- Bar: 6 px track (rule), ink fill to the score; estimates use a hatched slate fill (`ink-muted`/`#9aa2ad`, 3 px
  stripes at -45°). When capped, a 2 px gap-colour **cap tick** sits at the cap (69 or 49), the zone above it is
  hatched gap tint, and the label "cap 69" in gap 700 sits at the bar's end. On the report a dotted ink-muted mark
  shows the uncapped score ("Without the cap it would read 73, the dotted mark on the bar").
- Card layout: desktop = an 84 px column (number, state word, 64 px bar); phone = one strip (number, state word,
  72 px bar) beside the card's icon action. Report: 4.75rem number, 12 px bar, scale "0 · cap 69 · 100".
- Screen readers get one sentence: "Score 69 out of 100, checked, capped at 69." The bar is `aria-hidden`.

### Citation token and popover (signature)
- `[L4]`: Atkinson Mono 600 0.8125rem, lens on lens tint, 4 px radius, 1 px 5 px padding, glued to the quote it
  cites with a no-break space. It is a link (`href` to the evidence row on the report, `/jobs/{id}#L4`), so it works
  with no script.
- Popover on hover and focus (`:hover`, `:focus-within`): 340 px max (264 px on phones), paper, rule border, 10 px
  radius, `--shadow-pop`, 12 × 14 px padding; first line "Line 4 of your resume · Brightline Health, 2021–2025" in
  ink muted 0.8125rem, then the full line as a quote. `role="tooltip"`, linked by `aria-describedby`; popover IDs are
  unique per page (a line cited twice gets `pop-L4-2`).
- WCAG 1.4.13: the popover is hoverable (a transparent bridge covers the 10 px gap), dismissible with Esc (app.js)
  and persists until pointer or focus leaves. On phones it opens left-aligned and stays inside the viewport (app.js
  flips it below the token when there is no room above).
- Active state (shown open on the report shot): token hover colours plus a 2 px lens focus ring.

### Verdict mark
- 16 px SVG + word, 0.875rem 700, in the verdict colour, sharing the text baseline (inline, `vertical-align: -3px`).
  Strong = filled disc with a white check; Partial = ring with the left half filled; Gap = ring with a cross. The SVG
  is `aria-hidden`; the word is the accessible name.

### Job card (compact, feed)
- A row in a paper list with 1 px rules (not floating cards): score block, head (title link, company · place ·
  workplace, meta row), one icon action (Save), then **one evidence line**:
  - checked: verdict mark, requirement in 700, the quoted resume line and its token; plus a second line only if
    capped ("Gap Capped at 69: PCI DSS compliance has no line in your resume.") or "All 4 must-haves backed by your
    resume." in strong 600;
  - estimate: "Closest overlap: your activation funnels and their “own activation and retention metrics”." No
    repeated "not deep-checked" sentence: the state word carries it and the results header explains it once;
  - closed: title and company in ink muted, number muted, "Closed 2 days ago" as the age, and "This posting has
    closed. It stays here because you saved it; the tracker keeps your notes."
- Meta row (ink muted 0.875rem): age first (ink secondary; fresh = ink 600 + lens dot), applicants ("About 20
  applicants" / "Applicants not shared"), pay as posted (₹38–45 LPA, USD 150–175k, €75–85k, BRL 28–34k a month,
  "Pay not stated"), "via Lever" (hidden on phones), or "From your Gmail alert".
- Title is the only link to the job; Apply lives on the job page; Deep check lives in the batch bar and on the job
  page. Visited titles go ink muted.
- Phone: score strip + Save on row 1; title, company and meta full width; the evidence line keeps the verdict,
  requirement and token, and the quote opens from the token (it is in the popover and on the report).

### Job card (full): the job page header and the landing specimen
- Job page: breadcrumb ("Your ranked jobs / Kestrel Pay"), display-job title, company · city, region · workplace
  pattern, meta row ("Posted 3 days ago · Applicants not shared · ₹40–52 LPA · Full-time · Senior · Seen on
  Greenhouse and LinkedIn"), actions right-aligned: "Apply on the original site" (primary) and "Save" (secondary).
- Landing specimen: title + company + meta, score 2.5rem with state word, full-width cap bar with "cap 69", one cited
  line, one gap line ("Capped at 69. No line in your resume supports this must-have."). Labelled "Example result.
  Fictional resume (Alex Rivera, product manager), fictional job."

### Results header and deep-check bar
- Results header: "**607** jobs match, best fit first." then one explanation, once per page: "Each job has one
  score. An **estimate** adds up seven signals from the posting and your profile. **Checked** means the deep check
  read the posting requirement by requirement: every credited line is cited, like [L4], and a missing must-have caps
  the score on the same bar."
- Deep-check bar: paper, rule border, 10 px radius. Left: "**Deep check** 4 of your top 10 are checked." and the
  cost before the action, "Checking the other 6 uses 1 of the 2 left today. Signed-in checks are unlimited." Right:
  the meter and "Deep check top 10" (secondary). Phones: stacked; meter and button share the last row.
- Running: the button becomes "Checking 6 jobs…" with `aria-busy`, rows update as results arrive (HTMX polling), and
  the bar reads "3 of 6 checked" in a polite live region.

### Meter "●●○ 2 left today"
- Three 9 px dots, 3 px apart: filled ink secondary = a free check left; used = hollow ring in rule strong. Text
  "2 left today" (phones "2 left"). One accessible label: "2 of 3 free deep checks left today". Signed-in users see
  no meter (unlimited). At zero: three hollow dots, "0 left today", and the limit state below.

### Fit receipt (report)
- A real `<table>`: Requirement | Verdict | Line | Points, grouped "Must-haves (count double)" and "Nice to have"
  (group rows 700 with a 1 px ink rule). Rows: requirement 600; verdict mark; tokens (or "No line" in ink muted);
  points right-aligned as "15.4 of 15.4", "7.7 of 15.4", "0.0 of 15.4" so every earned number shares one right edge
  (the "of N" suffix has a fixed width). Gap rows colour the points gap.
- Footer lines: "Earned from 8 requirements 73.1 of 100", the **cap line** in gap colour ("Cap  PCI DSS compliance
  is a must-have with no line in your resume  69 at most"), then a 2 px ink rule and "Score, checked 69 of 100".
- Note under it: "A strong line earns full points, a partial line half, a gap none. One missing must-have caps the
  score at 69; two or more cap it at 49."
- Phones: each row becomes two lines: the requirement, then verdict + tokens + points on one line.

### Evidence map rows
- Three columns at ≥ 601 px: what the job asks (requirement 600 + "Must-have · verdict mark"), a 64 px wire (2 px
  line with end dots in the verdict colour; dashed for partial; none for a gap), and what the resume says (`L6` in
  mono lens + the quoted line). Gap rows say "No line in your resume supports this." in gap 600.
- Order follows the posting. Under the map: "Not used for this job: L8 support self-serve · L11 mentoring · L12 MBA".
- Phones: the wire hides; the resume line sits under the ask with a 1 px rule-strong left rule (1 px only).
- Faded or unused rows keep text at 4.5:1 or better; dim borders, never text.

### Tailored bullets and gap talking points
- Bullets: a list with the source line ID (`L7`, mono lens) in a 56 px column and the rewritten bullet; under each,
  the guard result: strong "No new numbers or skills" or gap "“12%” isn't in your line, so it is left out of the copy
  unless you add it to your resume." Header: "Tailored bullets · 4 of 5 pass the guard"; action "Copy the 4 passing
  bullets".
- Talking points: per gap, verdict mark + requirement + "must-have", a suggested answer quoted with a 1 px ink left
  rule and its token, a "Don't claim …" line in gap 600, and one line of why in ink muted.

### Forms
- Inputs and selects: 44 px, paper, 1 px rule-strong border, 8 px radius, Public Sans 500 0.9375rem; label above
  (0.875rem 600), help below (0.8125rem ink muted), linked with `aria-describedby`. Focus: 2 px lens ring.
- Select: native `<select>` with a drawn 16 px chevron; never a custom listbox.
- File upload: the native input is visually hidden inside a `<label class="btn btn-primary">` ("Upload your
  resume"); accepted types and size in the fine print ("PDF, DOCX or TXT up to 5 MB").
- Checkboxes: 18 px, 1.5 px rule-strong border, 4 px radius; checked = ink fill with a white tick; the whole label is
  the hit area (≥ 32 px tall).
- Errors: text in gap colour with the cross mark and the word, naming the problem and the recovery ("This file is
  over 5 MB. Upload a PDF, DOCX or TXT under 5 MB."); the field gets a gap border and `aria-invalid`.
- Sign-in buttons follow each provider's branding (Google's "Sign in with Google" mark as inline SVG). Google, GitHub
  and LinkedIn each show as a working button when their keys are configured, and "Coming soon" only when not. JobLens never asks for a job-board password.

### Empty, limit and error states
- One heading (display-page), one sentence that says what happened and what to do, at most two actions. No
  illustrations.
- **Empty feed (filters):** "No jobs match these filters." / "Try 30 days or turn off Checked only." / "Clear
  filters". **Empty saved:** "Nothing saved yet." / "Save a job with the bookmark on any card." / "Go to your feed".
  **Empty tracker:** "No applications tracked yet." / "Move a saved job to Applied when you apply."
- **Limit (0 left today):** in the deep-check bar and on the job page: "You've used today's 3 free deep checks. They
  reset at 00:00 UTC, in 5 h 12 min. Sign in free for unlimited checks." Actions: "Sign in with Google", "Sign in with
  GitHub". Estimates keep working.
- **AI unavailable:** "The deep check couldn't finish: the AI service is busy. Your estimate is unchanged and this
  check wasn't counted." Action: "Try again". Rules-fallback results say so on the card: "Checked by rules (AI
  unavailable): citations come from exact matches."
- **404:** "This page isn't here" + links (Your ranked jobs, Upload a resume, How the score works). **500:**
  "Something broke on our side" + "Try again" + "Your data is unchanged."

### Footer
- App pages: paper, 1 px top rule, the lockup at 22 px, links (How the score works, Privacy, Terms, Delete my data)
  in ink secondary, and on demo pages "Sample: every person, job and number here is fictional."
- Landing: the same on ink (on-ink text, `#2a2f37` top rule), continuing the close band.

## Do's and Don'ts

### Do:
- Quote the resume line, with its token, wherever a requirement earns points.
- Show the cap on the same bar as the score, and as its own line on the receipt.
- Say absences as facts ("Applicants not shared", "Pay not stated", "No line").
- Label every sample as fictional, next to the sample.
- Render live counts from the stats endpoint with their sync time; never hardcode them.
- Keep one primary action per card and per view.

### Don't:
- Bare percentages, rings, gauges or 11-tick dials; two numbers for one job.
- Verdict colours for anything that is not a verdict; red/green anywhere.
- All caps, eyebrows, section numbers that carry no information, gradient text, glass, offset shadows.
- Skill or keyword pills on cards; a "not deep-checked yet" sentence on every card.
- Amber, yellow fills or lamp highlights in the UI.
- Mono for prose, prices or headings.
- Invented numbers, testimonials, press, partner logos or user counts.

## Brand

- **Mark: J-loupe** (owner's pick, live on main since b178a69; sources `docs/design/logo-2/svg/j-loupe-*.svg`): a
  white J whose bowl is a loupe, with a focal dot, on a rounded tile.
- **Colourway (a), kept: ink tile `#0f1419`, white J, amber `#ffb000` focal dot.** Tested against (b) lens-blue tile
  and (c) ink tile with a lens-blue dot at 16 and 32 px beside LinkedIn, Indeed, Naukri, Glassdoor and Wellfound tabs
  and in the top bar (`prototype-2/evidence/colourway.png`): (b) blends into three blue neighbours, (c) loses its dot
  at 16 px; (a) is the only warm point in the strip. Reasoning in DIRECTION-2.md.
- **Lockup:** tile + "JobLens" in Public Sans 700, mixed case, tracking -0.015em; gap = 36% of the tile (10 px at
  28 px). Top bar 28 px tile (26 px phones); footer 22 px.
- **Clear space:** at least 25% of the tile size on every side (7 px at 28 px); nothing else inside it.
- **Minimum size:** tile 16 px (favicon; the dot stays ≥ 3 px); lockup 20 px tile. Below 20 px use the tile alone.
- **Don't:** recolour outside the three tested colourways, put the mark in buttons, outline it, add a shadow,
  stretch it, place it on lens blue, or use amber anywhere else.
- Favicon, apple-touch, PWA icons and og.png stay as shipped in b178a69 unless the owner picks another colourway.

## Motion

- One authored moment per surface; everything else is instant. Ease `cubic-bezier(.16, 1, .3, 1)` (exponential
  out) from an already-visible default.
- Report: the score bar fills from 0 to the score once on load (700 ms, 100 ms delay; `transform: scaleX`).
- Buttons: press `translateY(1px)`, 150 ms. Popovers: opacity 0 to 1 and a 4 px rise, 120 ms. HTMX swaps: opacity
  0.4 to 1, 150 ms; a card whose state changes to checked swaps without movement.
- Landing: no entrance animations; the specimen is static and readable in the first frame.
- `prefers-reduced-motion: reduce`: all animation and transition off; final states shown.

## Accessibility

- WCAG 2.1 AA: text ≥ 4.5:1 (all tokens above meet it), UI boundaries ≥ 3:1 (rule strong), focus visible on every
  control: 2 px lens outline, 2 px offset, 4 px radius; on ink the ring is white.
- Keyboard: skip link to main; tab order follows reading order; the popover opens on focus; Esc closes popovers and
  the menu; filters, save toggles, tracker stages and the deep-check bar work without a pointer. P2: j/k between
  cards, s save, o open, d deep check, ? shortcut sheet.
- Targets: primary controls 44 px; chips and checkboxes ≥ 32 px; nothing interactive under 24 px except inline links
  and tokens in running text.
- Semantics: the feed is an `<ol>` of `<li>` rows with `<h3>` titles; the receipt is a `<table>` with row groups; the
  verdict word is text; scores have one sentence for screen readers; the meter has one label; live regions for
  deep-check progress.
- Lighthouse mobile budgets: Performance ≥ 90, Accessibility / Best Practices / SEO ≥ 95. Fonts preloaded (two
  files), `font-display: swap`, system fallbacks (`ui-sans-serif, system-ui`).
- Text resizes to 200% without loss; layouts reflow at 320 px.

## Copy voice

- Plain, specific, honest about limits; sentence case; numbers exact ("19 h ago", "capped at 69", "2 left today").
- Terms: score, estimate, checked, capped, deep check, Strong / Partial / Gap, must-have, nice to have, Your jobs,
  the tracker stages (Saved, Applied, Interview, Offer, Rejected). Never "AI-powered", "magic", "perfect match".
- Say what the product does not do: "We read the text, then the upload is discarded." "JobLens never asks for a
  job-board password."

## Surfaces

### Persuade rules (landing `/`, connect top band, close bands)
1. Two grounds only: paper for every band, ink for the close band and footer. Bands are separated by 1 px rules.
2. Hero: one sentence-case headline ("Every job board, ranked by the lines in your resume."), a three-line intro,
   both actions side by side ("Upload your resume" primary, "Try with a sample resume" secondary) and the fine print
   ("No account needed. PDF, DOCX or TXT up to 5 MB. Guest data is deleted after 24 hours.").
3. The hero object is the product. DR-026: when the sample feed's cache holds 3 deep-checked rows, it is a live
   example (three real open jobs from the index, checked against the fictional sample resume, each with its cited
   line or cap line, labelled "Live"); otherwise the fictional specimen (score + cap bar, title, one cited line with
   `[L4]`, one gap). The landing request never ranks: it reads the cache only.
4. "Which is clearer, 1 or 2?": option 1 is a crisp, clearly labelled typical match score ("Illustration of the
   usual pattern, not a real product."); option 2 is the same job in JobLens with two cited lines and the cap.
5. "How the 100 points split": the seven-signal table with proportional bars, beside a note on what the deep check
   adds. Then sources and live counts with sync time, the six privacy promises, the close band.
6. No testimonials, logos, user counts or badges until they are real.

### Operate rules (every app page)
1. Ground behind paper panels; one primary action per card and per view; the title is the link.
2. One score per job with its state word; the cap on the same bar; verdicts by shape + word + colour.
3. Every credited requirement shows its token; explanations appear once per page, not per card.
4. Numbers in tabular figures; IDs in mono; money as posted, never converted silently.
5. Compact density on phones (three or more cards per 844 px); the rail goes after the content.

### Landing `/` (Persuade): prototype `landing.html`
Hero + specimen, "Which is clearer, 1 or 2?", "How the 100 points split", "Where the jobs come from" (sources,
live counts, sync time), "Your resume stays yours" (six promises), close band, ink footer.

### Upload / start `/start` (Operate)
One panel: file upload (label-wrapped input), paste text as the alternative, the editable profile from the rules
parser (target titles, years, cities, remote, pay floor) as plain fields, "See my ranked jobs". Progress copy says
what is happening ("Reading 2 pages…", "Ranking 607 jobs…").

### Feed `/p/{id}/feed`, `/demo`, `/jobs/sample` (Operate): prototype `feed.html`
Page head ("Your ranked jobs" + "Edit profile and preferences"), filters, results header, deep-check bar, compact
cards (checked, checked + capped, estimate, closed, Your job, fresh), "Show 20 more". The demo opens with its top
10 already checked so the first frame shows citations.

### Job page `/jobs/{id}` (Operate)
Job header (full card), then "What they ask / what you have" (the evidence map or its upload prompt) above the
posting; the posting keeps its own headings and bullets; rail: track, deep checks, where it was seen.

### JD Fit report (Operate): prototype `report.html`
Summary panel (score-report + state, bar with cap and dotted uncapped mark, tallies "5 strong · 2 partial · 1 gap, a
must-have", cap note), fit receipt, evidence map, tailored bullets, gap talking points; rail as on the job page.

### Check a JD `/check` (Operate)
Paste box (or link) + "Check this posting"; the result renders the same summary, receipt and map; guests see the
meter.

### Saved `/saved` and tracker `/tracker` (Operate)
Saved: the compact card list with stage selects. Tracker: five columns (Saved, Applied, Interview, Offer,
Rejected) at ≥ 1061 px, a stage-grouped list below; moving a job is a select or buttons, never drag-only.

### Connect and sign-in `/connect` (Persuade top, Operate forms)
Top band: "Bring every alert into one ranked list." Then Gmail read-only sync, the extension, paste-a-link, and
sign-in (Google, GitHub, LinkedIn: each a working button when its keys are configured, "Coming soon" only when
not), each with what is stored.

### Account `/account` (Operate, signed in; new)
Email; sign-in methods with add/remove (at least one must remain); what is stored and where (resume text, profile,
saved jobs, tracker, Gmail token if connected) with retention; "Sign out"; "Delete my account and data" (a
confirmation page that names what goes).

### Privacy `/privacy`, Terms `/terms`, Delete `/delete` (Read)
One column at 68ch, display-page title, h2 per section, the promises restated plainly, last updated date.

### Errors, empty, limit
As specified under Components. Same top bar and footer; no dead ends.

### Phones (390 px)
Top bar 56 px with the menu disclosure; demo strip one line; filters closed; compact cards; report rows two lines;
popovers clamp inside the viewport; the rail after the content; nothing scrolls sideways.

## v3 notes (2026-11-03): sign-in popup, feed detail pane, card meta

These amend the sections above; where they differ, these win. Source: the v3 spec
(`docs/superpowers/specs/2026-11-03-joblens-v3-redesign-design.md`, rulings R1-R7).

### Sign-in popup (component)
- One native `<dialog id="signin-dialog">` per guest page (base.html), opened with `showModal()` **only** from a
  click on a Sign in link or button (`[data-signin]`). Never on load, on a timer, on scroll or from an HTMX response
  (no `HX-Trigger`, no `open` attribute in server HTML). Signed-in pages carry no dialog.
- Every opener is a real link to `/signin?next=<this page>`, so without JavaScript (or without `<dialog>` support)
  it opens the `/signin` page, which renders the same body as a centred card (noindex; signed-in users go to
  `/account`). `data-next` overrides where sign-in returns to; `data-signin-reason` (save, limit, keep) adds one
  context line above the providers.
- Panel: paper, 440 px wide, `--r-lg` radius, `--shadow-pop`, padding 28 to 32 px, backdrop
  `rgb(15 20 25 / .55)`; at ≤ 600 px a bottom sheet (full width, top radius only, safe-area padding). Motion: 180 ms
  fade + 8 px rise, ease-out; none under `prefers-reduced-motion`. Esc, the close button and a backdrop click close
  it; focus goes to the first provider on open and back to the opener on close; the page behind does not scroll.
- Body: the J-loupe mark, "Sign in to JobLens", one line on what an account keeps, the providers as full-width
  buttons "Continue with Google / GitHub / LinkedIn" in that order (Google per its branding: white, 1 px `#747775`
  border, the four-colour G), "Coming soon" only for a provider without keys, three reassurance lines, and the fine
  print (Gmail alert sync is separate and optional; Privacy, Terms).
- Supersedes "Limit (0 left today)" actions above: every moment that asks (deep-check limit, spent-quota blocks, the
  fit report's offer, the first-save note, returning-user notes, /saved, the job page meter) shows ONE "Sign in"
  button that opens the popup, not one button per provider.

### Feed detail pane (≥ 1061 px, private feeds and /demo only)
- The feed becomes list + pane: a compact filter bar above the list, the ranked list (~480 px) on the left and a
  sticky detail pane on the right (`top: bar-h + 16px`, own scroll) showing the selected job: header, score and
  state, the evidence (cited lines, cap line, gaps) or the estimate, and the actions (Apply on the original site,
  Save, Full fit report, Open the job page). The page container widens to 1360 px for this view only.
- A title click loads the pane over HTMX; the title's `href` stays the job page, so middle-click, no-JS and phones
  navigate. The pane loads only when `(min-width: 1061px)` matches; j/k move the selection when focus is not in a
  field and no dialog is open. `/jobs/sample` keeps a single list (no pane). The pane route keeps the job page's
  access rules (`can_view_job`, owned `?p=` only) and is noindex.

### Card meta (R6)
- Feed and saved cards drop the absence facts ("Applicants not shared", "Pay not stated"); pay prints first when it
  is posted; a place equal to the workplace prints once ("Remote", not "Remote · Remote"). The job page keeps the
  absence facts as facts (Do's above still apply there).
- The estimate line "Closest overlap: …" prints only when it differs from the previous card's line.
- The results header's long explanation moves into a "How scores work" disclosure; the count line stays visible.
