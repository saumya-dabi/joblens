# JobLens redesign, direction 2: "Cited"

Step 1 of the end-to-end redesign (branch `redesign`). This file records why the new visual world was chosen, the
decisions it carries with their evidence, the two tests run in this step (logo colourway and type), and what was
rejected. The spec is [DESIGN.md](../../DESIGN.md) v2; the build plan is [REDESIGN_PLAN-2.md](REDESIGN_PLAN-2.md); the
static preview is [prototype-2/](prototype-2/) (`landing.html`, `feed.html`, `report.html`, one `styles.css`,
renders in `prototype-2/shots/`). The research behind it is [RESEARCH-2.md](RESEARCH-2.md) (71 sources).

## 1. Why this world

The product's one claim nobody else makes is that **a score is a set of claims you can check**: every credited
requirement cites a specific resume line, a requirement with no line earns nothing, and a missing must-have caps the
score (69 with one gap, 49 with more). Direction A, "Cited" (RESEARCH-2 §5b), draws that claim instead of dressing it
up:

- **The citation token is the brand.** `[L4]`, in mono and lens blue, sits at the end of every credited line on
  every surface; hover or focus shows the line; on the report it is the end of the wire. No competitor shows line
  citations (RESEARCH-2 §2), and a citation can carry a brand (Perplexity, RESEARCH-2 [8]).
- **The report is a fit receipt** (taken from direction B): requirement, verdict, line, points; the cap is its own
  line; the total is ruled off. A receipt is the most familiar way to show "these points came from these items".
- **Calm, white, exact, type-led** suits the real scene: an active switcher triaging 5 to 30 roles a week on a laptop
  at lunch or a phone on a commute (PRODUCT.md). The v1 eye-test costume scored 1/4 on minimalism and efficiency
  (RESEARCH-2 §1.4) and its red/green verdict pair was 13.4 CIEDE2000 apart under deuteranopia.
- **Refinement preserves; redesign replaces.** The old world is evidence and anti-reference, not a base to polish.
  Kept (because they are product truth): legibility first, verdict by shape + word + colour, one colour per meaning,
  the cap on the same mark as the score, "Which is clearer, 1 or 2?", the 100-point split table, live counts with
  sync time, the privacy promises, honest copy, no invented numbers. Dropped (costume): Optician Sans, duochrome
  red/green, the magnifier and loupe illustrations, acuity notation and "Rx", the dark exam-room hero, the 11-tick
  gauge on every card. A dark close band stays.

## 2. Decisions carried into DESIGN.md v2

| Decision | Status | Evidence / where |
|---|---|---|
| Direction A "Cited", receipt from B | pinned by the brief | RESEARCH-2 §5b, §5c |
| Logo form: J-loupe (owner's pick, live since b178a69) | pinned | `logo-2/svg/j-loupe-*.svg`; the bracket-lens `[•]` from RESEARCH-2 is not used |
| J-loupe colourway | **tested here: keep (a)** | §3 below, `prototype-2/evidence/colourway*.png` |
| One score per job + state word ("estimate" / "checked"), cap on the same bar ("cap 69") | pinned (operator records the DR) | feed + report prototype |
| Verdicts: strong `#005766`/`#E0F0F2`, partial `#4A5260`/`#EEF0F3` (half ring), gap `#BD400D`/`#FDEEE7`; shape + word always | pinned, unchanged | DESIGN.md Colors; CVD numbers RESEARCH-2 §5b |
| Accent: lens blue `#2348C9` (links, focus, token); no lamp-yellow fills; fresh = text + small dot | pinned, unchanged | `styles.css` `--lens`, `.fresh` |
| Type | **tested here: changed** (text face) | §4 below, `prototype-2/evidence/type-strip.png` |
| Sentence case, no all-caps display | pinned | no `text-transform` anywhere in `styles.css` |
| Two landing grounds (paper, ink) | from RESEARCH-2 P0 #7 | landing bands are paper with hairlines |
| Delete the repeated "not deep-checked" sentence | from RESEARCH-2 P0 #4 | feed: state word on the card, one explanation in the results header |
| One primary action per card (Save icon toggle); title is the link | RESEARCH-2 P0 #3 | feed prototype |
| Mobile density: three or more compact cards per 844 px | RESEARCH-2 P1 #11 | feed-390: cards 195 to 240 px (about 3.9 per 844 px) |

## 3. Colourway test (J-loupe)

**Setup** (`prototype-2/evidence/colourway.html`, rendered at device scale 1 to `colourway.png`, zoom in
`colourway-16px-zoom.png`): each colourway as a 16 px favicon in a light and a dark Chrome-style tab strip, as a 32 px
favicon, and in the Cited top bar, beside hand-drawn approximations (placement only) of the tabs a job seeker has
open: LinkedIn (blue square "in"), Indeed (blue on white), Naukri (blue "n"), Glassdoor (green), Wellfound (black).

| Colourway | What the render shows | Verdict |
|---|---|---|
| (a) ink tile, white J, amber `#ffb000` dot (current, owner-approved) | The only warm point in the strip; the dot survives at 16 px on light and dark strips; the J reads | **keep** |
| (b) lens-blue tile, white J and dot | Three of five neighbours are blue squares (LinkedIn, Indeed, Naukri); at 16 px it reads as one more blue tab and the white dot merges into the J | reject |
| (c) ink tile, white J, lens-blue dot | At 16 px the dark-blue dot on near-black disappears; the mark becomes a plain J | reject |

**Decision: keep (a).** The brief says keep (a) unless the evidence clearly favours another; it favours (a). It also
means no favicon, PWA icon, og.png or deploy/brand regeneration. Rule added to DESIGN.md: amber lives only in the
logo, so the logo's dot is the one warm note on every screen and never competes with a UI meaning.

## 4. Type test

**Known issue (re-measured, fontTools on the google/fonts `ofl/` files):** Atkinson Hyperlegible Next has only a
slashed zero: glyphs `zero` and `zero.tf`, no plain alternate, no `zero` feature to switch (a 3-contour zero).
Atkinson Hyperlegible Mono has no ₹ (U+20B9). Next does have ₹.

**Strip** (`prototype-2/evidence/type-strip.html` → `type-strip.png`): the same strings, "₹10–15 LPA · 10 yrs · 2025 ·
100 points · Posted 10 h ago" plus a card meta line with ₹, USD and €, at display (34 px / 700), body (17 px / 400) and
card meta (14 px), and a glyph line "0 O o 8 B Il1 |", in four rows: Next (brief default), IBM Plex Sans, Public Sans
(my third candidate), and Atkinson Hyperlegible Mono. A Courier fallback makes a failed font load visible; all four
loaded (the Next row shows its slashed zero).

What the strip shows:
- **Next:** "₹1Ø–15 LPA", "1Ø yrs", "2Ø25", "1ØØ points": in prose and pay the slash reads as a glitch or a code,
  and pay is the line a job seeker reads most closely. This is the brief's known issue, confirmed.
- **IBM Plex Sans:** plain zero, ₹, good small sizes. But its licence reserves the name "Plex" (a subset is a modified
  version, so a shipped subset needs a rename and care), its identity is IBM's (RESEARCH-2 direction B risks), and
  its distinctive cuts pull the page toward a developer-tool feel.
- **Public Sans** (USWDS, google/fonts `ofl/publicsans`): plain zero, ₹ present, a tailed `l` and distinct `I`/`l`/`1`
  (the legibility property that made Atkinson attractive), neutral and calm at 72 px and at 14 px, OFL 1.1 with no
  Reserved Font Name. Subset 27.0 KB (variable 100 to 900).
- **Atkinson Hyperlegible Mono:** right for identifiers (`[L4]`, `L10`): a slashed zero is a feature in an ID. Wrong
  for money (no ₹) and noisy for scores and ages ("1ØØ", "1Ø h").

**Decision (owner-visible change):** text and display in **Public Sans**; **Atkinson Hyperlegible Mono** for
identifiers only (tokens, line IDs, footnote markers); scores, counts, ages and pay in Public Sans tabular figures.
Two families (the brief's maximum), 46.6 KB total, both OFL 1.1, self-hosted. Next is not referenced by the prototype;
its subset sits in `prototype-2/evidence/fonts/` only for the test page. Other plain-zero candidates from the first
attempt's notes (Schibsted Grotesk, Source Sans 3) were not rendered: Schibsted's grotesque character belongs to
direction C, and Source Sans 3 is a common UI default with no advantage over Public Sans here. Inter and Geist were
excluded up front (category sameness, RESEARCH-2 §2.1).

If the owner prefers to keep Atkinson Next everywhere, the cost is the "1Ø" reading in pay and ages; the swap is
two tokens in DESIGN.md (`--font-text`) and one woff2.

## 5. What the prototype shows (and how it was checked)

- **Landing** (Persuade): headline "Every job board, ranked by the lines in your resume.", intro and both actions
  side by side; the hero object is a real-looking result (score 69 checked, cap bar "cap 69", one cited line with
  `[L4]`, one gap) annotated in the margin with four numbered notes; "Which is clearer, 1 or 2?" (a labelled typical
  87% match score vs the same job in JobLens); "How the 100 points split"; sources and live counts with sync time
  (marked as prototype sample numbers); six privacy promises; ink close band and footer.
- **Feed** (Operate): results header with the one explanation of estimate vs checked; deep-check bar with the meter
  and the cost before the action; six compact cards: checked (81), checked + capped (69, gap line), estimate (74),
  private "Your job" from a Gmail alert with a long German company name and € pay (71), fresh "2 h ago" in Seoul
  (68), closed and saved in São Paulo with BRL pay (77); one icon action each.
- **JD Fit report** (Operate): 69 checked · capped with the 12 px bar, the cap tick, the hatched unreachable zone
  and a dotted mark at the uncapped 73; the fit receipt (must-haves count double, "x of N" points on one edge, the cap
  line, the ruled total) with one token's popover open; the evidence map; tailored bullets with the fabrication
  guard (one fails on "12%"); gap talking points; the side rail (track, deep checks, where it was seen).
- All data is fictional: Alex Rivera, product manager, and invented companies and jobs.
- Each screen was rendered at 1440 and 390 px with the local headless Chromium and looked at; three critique passes
  fixed: the repeated "not deep-checked" sentence; mobile cards squeezed to 280 to 300 px by a score column plus the
  save button (now a score strip on top, 195 to 240 px); filters forced open on phones by an inline style; verdict
  words riding above the text baseline; a "73 before the cap" label colliding with "cap 69"; doubled tally words
  ("Strong 5 strong"); receipt points not sharing a right edge; a points-table header running into its help text;
  a hero with a dead zone under the headline; a popover clipped at 390 px; tinted landing bands (now two grounds).

## 6. Alternates rejected

- **Direction B "Ledger"** (dark, dense, Plex): dark-first hurts long reading; feels like a fintech or developer
  tool; its best idea, the receipt, now lives in A's report.
- **Direction C "Focus"** (ultramarine, Schibsted Grotesk, blur-to-focus motion): its colour sits next to Stripe,
  Mercury, Huntr and Cutshort; its aperture mark collides with Google Lens; its signature is motion, not evidence.
- **The bracket-lens `[•]` logo** from RESEARCH-2: superseded by the owner's J-loupe pick (31 Oct).
- **Brand-blue J-loupe** and **blue-dot J-loupe**: see §3.
- **Atkinson Hyperlegible Next as the text face** and **IBM Plex Sans**: see §4.
- **Keeping the 11-tick gauge or a ring:** a bar with a cap tick shows the same thing in a sixth of the space and
  works in a table row; the gauge was the costume's signature, not the product's.
- **A "not deep-checked yet" line per card:** replaced by one state word per card and one explanation per page.

## 7. Open for the owner

1. The type change (Public Sans for text; Atkinson Mono kept for IDs). Approve, or keep Atkinson Next and accept "1Ø".
2. One score per job: the operator records it as a DR; the feed and report copy assume it.
3. The deep-check meter counts **batches** ("Deep check top 10" uses 1 of 3); confirm that is how the quota should
   read, or switch the copy to per-job checks.
