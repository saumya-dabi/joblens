# JobLens redesign: direction contract and decision record

Development-only. Do not copy this file's text into templates, CSS comments, HTML comments, data attributes or any
browser-delivered file. (Impeccable keeps this in a surface brief under `.impeccable/`; this run's write boundary
was `docs/design/`, so it lives here.)

## How the direction was chosen

- Flow: `impeccable context` (no PRODUCT.md) -> `init` (PRODUCT.md, inferred from repo docs and labelled, because
  this was a delegated subagent run with no way to ask the owner) -> `new-work` "Create or replace the visual world"
  -> `impeccable concept-seed --scope direction --mode persuade`.
- **Substitution disclosed:** the decision page and the owner's choice could not run inside a subagent. The assigned
  direction was built; the pick card, the challengers and the canon are recorded below so the owner can flip the
  decision before the build run. Build path: code-led (no paid image generation at $0).
- Seed reference: `seed:fc85b8d517617b45`. Assigned index: 7.

### Mechanism, scene, rut
- Mechanism: every point of the score cites a line the user wrote; a missing must-have caps the score.
- Scene: a professional at a laptop in the evening, or on a phone on a commute, triaging dozens of postings and
  wanting to read the fine print fast and trust it.
- Rut this category always ships: a SaaS gradient dashboard with a percentage ring and keyword chips (Jobright,
  Teal). Its predictable opposite: cream paper, a big grotesque or serif and one orange accent, which is the current
  JobLens look and one of the AI-default clusters. Literal reading of the name: a magnifying glass (one candidate
  allowed).

### Grounded candidates, ordered by resonance
1. **Highlighted printout.** The JD and the resume printed side by side, three fluorescent highlighters and pen
   lines joining them: the interview-prep ritual. White bond paper, laser-black type, yellow/green/pink highlight.
2. **Metro line diagram.** Requirements and resume lines as stations, evidence as coloured lines (Beck, Vignelli).
   White ground, primary line colours, a neutral grotesque.
3. **Exam mark scheme.** An answer booklet marked against a scheme: ticks in the margin, marks capped when a
   compulsory question is missing. Ruled booklet blue, examiner red and green ink.
4. **Pathology lab report.** Results against reference ranges, flags, a signed summary. Clinical white, tabular type,
   a single flag colour.
5. **Split-flap departures board.** Freshness as departures: "boarding", "last call". Black board, white and amber
   flaps.
6. **Detective evidence board.** Pinned cards and string linking claims to proof. Cork, paper, red string.
7. **The optician's chart (literal lens).** A backlit Snellen chart in a dim exam room, the trial lens, the red/green
   duochrome test, the prescription slip and the TABO axis protractor. Lightbox white, Snellen black, duochrome red
   and green, one lamp yellow.

Families: stationery/paper (1, 3), information design (2), medical documents and instruments (4, 7), transit
signage (5), crime-drama ephemera (6).

### Challengers dealt and verdicts (fused, weighed on audience identification and product clarity)
| Challenger (catalog id) | Verdict | Discipline kept as a raise |
|---|---|---|
| Akari light workshop (`paper-folds-pleats-deployable-akari-light-sculpture`) | Declined | "The bulb is the state": one light state means one thing everywhere. Raise: a role under 48 h is **lit** (lamp yellow) on every surface; nothing else uses lamp yellow. |
| Blacksmith forging (`metal-forging-patina-blacksmith-scale-shower`) | Declined | One blow per full-width row, measured: every requirement is one full-width row with its verdict and cited line ID at fixed positions, tabular numerals throughout. |
| Cyworld minihompy room (`cyworld-minihompy-room`) | Declined | Counters as small honest chrome: live index counts and "synced 12 min ago" set small and true, never hero-sized and never hardcoded. |
| Oscilloscope bench (`scientific-notation-oscilloscope-signal-bench`) | Declined (tool costume on Persuade) | Everything measured on one graticule: every score on every surface sits on the same 0 to 100 axis with the cap marks at 49 and 69 drawn in the same place. |
| Fansite shrine page (`digital-design-canon-fansite-shrine-page`) | Declined | Visited links change colour: an opened job title turns ink-3 in the feed, so the user sees where they've been. |
| Rubber-hose cel (`pop-culture-shelf-rubber-hose-cel`) | Declined | One uniform ink weight: icons, rules, wires and gauge ticks all at 1.75 px in ink or a verdict colour. |

### Alternates for the owner
- **Impeccable's pick (my top-ranked): Highlighted printout.** Risk: familiar (the old JobLens already used highlighter
  yellow for evidence), and paper-white plus highlighter sits close to the editorial default.
- **Canon (standing exit):** the category standard played straight: a light SaaS app (Linear/Jobright craft level),
  Inter-like UI sans, one blue accent, band chips and sub-score bars. Choose it by saying so; it would replace the
  tokens in DESIGN.md but keep every layout, state and copy rule.

## Direction contract (built)

THESIS: JobLens is the eye test for a job search: big claims at the top of the chart, the fine print (the lines that
earn each point) read through a lens at the bottom. It refuses the percentage ring on a gradient dashboard.

OWN-WORLD: a backlit chart-white panel on a dim exam-room blue-black; Snellen-black ink; duochrome red and green as
the only verdict colours (gap and strong), ochre for partial, lamp yellow only for "fresh". Display set in Optician
Sans (an eye-chart face), everything readable set in Atkinson Hyperlegible (built for low-vision readers). Marks: the
duochrome trial lens, the TABO-style semicircular gauge, 1.75 px ink lines.

STORY: the visitor reads a chart that narrows from "every job board" to one quoted resume line, understands that
every point is evidence, believes it because a gap and a cap are shown as plainly as a strength, and uploads (or
tries the sample) without signing up.

FIRST VIEWPORT: the dim room fills the screen; a lightbox chart panel, centred, carries the headline as chart rows
that shrink line by line (acuity notation in the margin), ending in three evidence rows for a fictional job (strong,
partial, gap). A trial lens overlaps the chart's right edge and magnifies the strong row's quoted resume line. The
upload button and "Try with a sample resume" sit inside the chart's foot, above the fold at 1440 x 900 and 375 x 812.

FORM: the optician's chart (candidate 7 of 7). seed:fc85b8d517617b45

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
