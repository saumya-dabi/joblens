# Lane D audit (before), 2026-11-03

Scratch server :8784 (sliced live DB, stubbed LLM), one Playwright context: /demo → deep check once → job pages
(checked + estimate) → /jobs/{id}/fit → report → saved 2 jobs, one moved to Applied. Shots: `shots/before-*.png`
(full page + `-fold`, 1440x900 and 390x844), tiles in `tiles/`. Vision-reviewed: job checked 1440/390, job estimate
1440 fold, /fit report 1440 (blocked state and real report), /check 1440 fold + 390, saved + tracker 1440/390,
start + delete 1440/390, 404 + privacy 1440. Sign-off sweep baseline: `.cache/v3pages-signoff-before` 220/221
(the only FAIL: `sweep/404/1440x900/not_blank`, a 54 KB PNG). Metrics: `before-state.json`.

Severity order: P0 overflow/targets/contrast/system violations, P1 hierarchy, P2 rhythm/polish.

| # | Page | Defect (before) | Sev |
|---|---|---|---|
| J1 | Job page | Two ink-filled buttons in the header: "Apply on the original site" and "Saved · Applied" (`.btn-saved` is ink fill), plus "Full fit report" as a third button; Apply is not the one primary (DESIGN: Apply primary + Save secondary) | P1 |
| J2 | Job page | "Full fit report" (header) and "Make the full fit report" (its own panel) are one action under two names; the estimate state adds a second primary ("Check this job") on the same screen | P1 |
| J3 | Job page | Meta row: items with no separators wrap into two unaligned rows; the title breaks before the spaced hyphen ("- Clinician Workflow") | P1 |
| J4 | Job page | Panel rhythm double-counts: grid gap 20 + `.panel + .panel` 24 = 44 px in main, 40 px in the rail; 32 px panel padding on phones leaves a ~290 px measure | P2 |
| J5 | Job page | Rail estimate: "Estimate 72 no AI" reads as fragments (`.fit-rules-tag`, `.swatch` have no CSS: swatches render 0 px); on an unchecked job the only score sits in the rail (after the 10k px posting on phones) | P1 |
| J6 | Job page | Targets: "Open the tracker" link is 16 px tall on desktop (< 24); crumbs/rail links/quiet buttons are 24-36 px at ≤ 600 px without a coarse pointer | P0 |
| F1 | Fit report | Header differs from the job page: icon-only Save (ink fill when on), meta repeats the workplace ("Remote" twice) and "via Himalayas" drops to 13 px; Save hidden when the job has no apply link | P1 |
| F2 | Fit report | Rail estimate (`.side-dl`, `.fit-lead`, `.fit-skills`) unstyled: label and value stack on separate lines; the progress skeleton (`.skel-map/.skel-col/.skel-w*`) has no layout | P1 |
| F3 | Fit report | Receipt "Points" head does not sit over the earned numbers (the fixed "of N" suffix is not offset); same double panel gap as J4 | P2 |
| C1 | /check | Sticky action bar reads as an accident: no elevation, cuts through the title/company inputs, 2-line cost text makes it ~135 px | P1 |
| C2 | /check | "Paste text / Use a link" reads as a pill toggle floating 12 px above the box, not as tabs attached to the field; the bar appears only after app.js (layout shift: the "or" + link pane collapse) | P1 |
| C3 | /check | With the demo strip the CTA is only on screen because of the sticky bar; in flow it is below the fold at 1440x900 (form ~700 px tall) | P1 |
| S1 | /start | Aside heading (1rem) is smaller than its list numerals (1.45rem); the numbered list outranks its heading | P2 |
| S2 | /start | Upload panel padding (clamp to 32 px) differs from the other app panels; long AI-help line runs the full panel width | P2 |
| S3 | /start | ≤ 600 px without a coarse pointer, "Or try a sample resume" and footer-adjacent links sit at 32-36 px | P0 |
| V1 | /saved | Cards print the absence fact "Pay not stated" (R6: cards drop absence facts) | P1 |
| V2 | /saved | Lede and count line both say "newest activity first"; stage pills 32 px and "Board view" 36 px at ≤ 600 px | P2/P0 |
| V3 | /saved | Remove/Note/stage row targets 36 px at ≤ 600 px without coarse pointer | P0 |
| T1 | /tracker | Column counts set at 1.375rem bold, as loud as the labels, zeros as loud as real counts | P1 |
| T2 | /tracker | Card titles lens blue (saved cards: ink); a one-line title is a 21 px target (< 24); stage select and Remove on separate rows | P0/P1 |
| T3 | /tracker | Empty columns are bare grey sentences: the board looks broken, not empty | P2 |
| R1 | /privacy, /terms | h2 (up to 1.75rem) nearly as big as the h1 (2rem): flat scale | P1 |
| R2 | /privacy | Promise icons in strong teal: a verdict colour used as decoration (DESIGN: verdict colours only for verdicts) | P0 |
| R3 | /delete | Read column fine; destructive = ink primary per DESIGN (vision asked for red: refused by the verdict rule) | n/a |
| E1 | 404 | 1440 render is a 54 KB PNG: the sign-off sweep FAILs it as blank; three bare links with no context | P0 |
| E2 | 404 | The state card is a short box with ~230 px of dead ground under it | P2 |
| P1 | /profile | Chip remove buttons 28x28 at ≤ 600 px without a coarse pointer | P0 |
| A1 | /account | Signed-in only; checked by TestClient render (panel rhythm shared with the read column) | P2 |

Notes: "stub" under evidence rows is the scratch server's stubbed LLM reason text, not UI. Top-bar Sign in /
Menu / demo-strip / footer link sizes belong to the shell (lane A) and are not listed. Vision suggestions that
contradict DESIGN.md or the rulings were refused: a red delete button, the AI switch below the upload (RD-D11-2),
dropping "Applicants not shared"/"Pay not stated" from the job page (R6 keeps them there).
