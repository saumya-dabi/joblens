# JobLens redesign and new logo: research 2

Research for the end-to-end redesign and the new logo Saumya asked for on 31 Oct 2026. It extends and challenges
[RESEARCH.md](RESEARCH.md) and [DIRECTION.md](DIRECTION.md) (30 Oct). Evidence lives in
[research2/](research2/): live-site screenshots (`site/`), competitor and craft captures (`competitors/`, `craft/`),
logo tests (`logo/`), measured data (`raw/*.json`) and the scripts that produced them (`tools/`, all re-runnable).

Method, in one paragraph: I captured every public JobLens page at 1440 and 390 px with headless Chromium as a guest
(`tools/capture.py`, DOM metrics in `raw/metrics-*.json`) and read each screenshot. I loaded 22 competitor and craft
home pages in the same browser and pulled their fonts, colours, headline styles and buttons from computed styles
(`tools/capture_refs.py`, `raw/refs.json`). I simulated colour-vision deficiency on the current mark and on every
candidate palette with the Machado 2009 model and measured CIEDE2000 distances (`tools/cvd.py`, `tools/palettes.py`)[28].
I downloaded each candidate font from google/fonts and checked licence directory, the rupee glyph, the zero glyph and
the real woff2 size of a Latin subset (`tools/fonts.py`, `raw/fonts.json`). I rendered four logo sketches at 64, 32 and
16 px on light, grey and dark tab grounds, then re-rendered them as a deuteranope sees them (`tools/logo_sketches.py`).

Limits, stated plainly: Welcome to the Jungle answered the headless browser with a CloudFront 403[65]; Indeed,
Glassdoor and Perplexity answered with a Cloudflare check[66][67][68]. For those four I used text sources only. Read.cv now
serves "Deployment paused"[69]. I did not log in anywhere. I did not run a deep check on the live site, because the VM
shares one guest quota of 3 AI checks a day with the builder's screenshots; the deep-checked card and report were read
from the committed Product Hunt gallery images (`deploy/brand/ph-gallery-2-feed.png`, `ph-gallery-3-report.png`).
Anything I infer rather than measure or cite is marked **[inferred]**.

---

## 0. Summary

**Recommendation: direction A, "Cited".** Turn the product's one uncopyable claim, every point cites a line, into
the whole visual system: one citation token (`[L4]`) that appears on cards, the report, the landing and the share
image, and a new mark built from the same brackets around a lens dot, `[•]`. Drop the optician costume (Optician Sans
caps, the red/green duochrome, the magnifier, the loupe, acuity notation) and keep its discipline (legibility first,
one colour one meaning, verdicts carried by shape and word as well as colour). Type becomes Atkinson Hyperlegible
Next plus Atkinson Hyperlegible Mono (both OFL 1.1), which keeps the legibility story, adds the ₹ glyph and seven
weights, and cuts font weight from 65.9 KB to about 47.6 KB. Verdict colours move to a pair a deuteranope can tell
apart: CIEDE2000 between "strong" and "gap" goes from 13.4 to 42.9 under simulated deuteranopia.

The five changes that matter most before the 7 Nov launch: the new mark; red/green out of the brand and a CVD-safe
verdict pair; one primary action per feed card instead of three outlined buttons; delete the sentence repeated on
all 20 cards; make the first feed (demo and PH gallery) show cited lines, because today it shows none.

---

## 1. The live site today

### 1.1 Measured facts (31 Oct 2026, guest session, `raw/metrics-1440.json`, `raw/metrics-390.json`)[64]

| Fact | 1440 px | 390 px |
|---|---|---|
| Landing height | 3,979 px | 5,958 px |
| Demo feed height (20 cards) | 5,979 px | 10,524 px |
| Job page height | 5,463 px | 8,827 px |
| "Not deep-checked yet. The match score uses title, skills, level, place, freshness, pay and competition." | 20 times on the demo feed, 20 times on /jobs/sample | same |
| Buttons on each feed card | 3 outlined (Deep check, Save, Apply) | 3 (Deep check full width, then Save, Apply) |
| Interactive elements on the demo feed | 103 | 103, of which 12 are under 24 px tall |
| Top of first job card | 478 px | 662 px |
| Font families in use | Atkinson Hyperlegible, Optician Sans | same |
| Horizontal overflow | none on any page | none on any page |
| Landing grounds | 5 colours (room #101820, chart #f2f4f5, duochrome red, duochrome green, white), 5 changes of ground | same |

### 1.2 Screen by screen

Screenshots: `research2/site/<page>-<width>.webp` (full page) and `<page>-<width>-fold.webp` (first viewport).

**Landing `/`** (`landing-1440.webp`, `landing-390.webp`). What works: both actions sit in the first viewport at both
widths; the example result is labelled fictional; the live counts strip ("716,067 open jobs, last 45 days, 199,302 in
the last 7 days, 13 live sources, 234 countries", "Synced just now") is honest and specific; the "Which is clearer, 1
or 2?" comparison is the best idea on the page; the four steps and the 100-point split table explain the score better
than any competitor page I read. What does not:
- The headline is cut across three type sizes ("EVERY JOB" / "BOARD. ONE LENS." / "RANKED BY LINES YOU WROTE"), so
  "job board" breaks across a size change and the eye reads three slogans, not one sentence.
- Acuity notation (6/60, 6/36 … 6/6) in the left margin means nothing to a job seeker and competes with the evidence
  rows it sits beside. The evidence rows, which are the product, are set at body size inside a headline-sized panel.
- The loupe magnifies a quote that is already on screen, hangs off the panel onto the dark ground, and puts a second
  magnifier next to the magnifier logo.
- The full-bleed "GAP | STRONG" band is the loudest thing on the page and the least informative: saturated red and
  green halves side by side read as a traffic light or Christmas, and its copy repeats "Which is clearer" above it.
- Two rendering defects in "Which is clearer": the "87% match" card is deliberately blurred but reads as a broken
  image; in card 2 the quoted resume lines wrap underneath the boxed requirement chip ("model used by 4 regional
  teams." starts under "Must: SQL").
- Grounds change five times in 3,979 px (dark, grey, red/green, white, grey, dark). Each change restarts the
  reader's sense of where they are.
- Atkinson's slashed zero shows up in running prose and in controls: "Your top 1Ø", "splits 1ØØ points", filter chips
  "5Ø+ 6Ø+", "3Ø days". It is a legibility feature for IDs; in prose and prices it reads as a glitch **[inferred]**.

**Feed (`/demo` → `/p/{id}/feed`, `/jobs/sample`)** (`demo-feed-1440.webp`, `sample-1440.webp`, `demo-feed-390.webp`).
- Every card repeats the same 15-word note (20 of 20 cards), so the one line per card that should carry evidence
  carries boilerplate instead.
- Every card has three outlined buttons of equal weight: 60 competing buttons per page of 20. Nothing tells the eye
  which action matters (DESIGN.md itself says "one primary per view").
- The gauge (80 px semicircle, 11 ticks) draws 94, 94, 91, 91, 91, 91, 91 in the same grey: seven near-identical
  drawings that add no information over the numeral. "Match / first pass" repeats under each one.
- The only evidence on an unchecked card is "In the posting: Agile, SQL, OKRs, Jira +6 more", outlined pills that look
  exactly like the filter pills in the left column (affordance clash) and that recreate the keyword-chip pattern the
  positioning rejects (Teal, Jobscan; RESEARCH.md §1).
- The Product Hunt gallery image of the feed (`deploy/brand/ph-gallery-2-feed.png`) shows this unchecked state too: the
  launch gallery's feed shot contains no citation.
- Lamp-yellow freshness chips ("11 h ago") are the most saturated element on most cards; freshness is information,
  not an alarm.
- The free-check meter draws "3 of 3 left" as three empty circles; empty usually reads as "used up" **[inferred]**.
- Mobile: top bar, subnav and demo banner take about 190 px (read off the screenshot); a card is about 470 px tall
  (page height over 20 cards), so fewer than two cards fit in an 844 px viewport; 12 controls are under 24 px tall.

**Job page `/jobs/{id}`** (`job-1440.webp`, `job-390.webp`). The job title is set in Optician Sans caps across three
lines with a hyphen break ("VALUE- / BASED CARE PLATFORMS"), which breaks DESIGN.md's own rule that the display face
never sets anything a user must read closely. The posting loses its structure: "Key Responsibilities" and
"Requirements & Workflow Analysis" render as plain paragraphs, with no headings or bullets. Three equal header actions
(Apply, Full fit report with the logo as its icon, Save). On a phone the side rail (Track this job, Free deep checks)
comes before the posting.

**JD Fit report** (`deploy/brand/ph-gallery-3-report.png`). The strongest screen in the product: requirement tiles,
"Cites: L3", the resume line with its ID, and a wire between them. Problems: two scores on one page (the side rail's
"Match score 92, no AI" beside the report's fit score, with a sentence to explain which wins: "The fit report is the
deep check, and it wins over this first pass"); non-focused rows fade
to about 45% opacity, which drops text to roughly 3:1 **[inferred from DESIGN.md's 45% fade]**; "Cites: L3" is the
smallest text in the tile although it is the claim the product is built on.

**Check a JD `/check`** (`check-1440.webp`). Clear form. The submit button carries a red/green dot (the logo again as
an icon), and the cost line says "free AI check" while the top bar says "free deep checks": two names for one quota.

**Saved, Tracker** (`saved-1440.webp`, `tracker-1440.webp`, captured empty in a fresh guest session). Good empty states:
each names the next step and has one button. Fine as they are.

**Connect `/connect`** (`connect-1440.webp`). Dark hero band then white sections: another ground change. An unstyled
native "Choose File / No file chosen" control. "Sign in with Google" is a plain outlined button with no Google mark;
Google requires its branding guidelines to be followed for app verification, including the Google logo on custom
buttons[70].

**Privacy** (`privacy-1440.webp`). Readable, honest, well structured; keep.

**404** (`404-1440.webp`). "404 / THIS PAGE / ISN'T ON THE CHART / NOTHING HERE": two headings for one message, and an
eye-chart joke that only works inside the costume. The recovery links are good.

### 1.3 The lead's observations, checked

| Observation | Verdict | Evidence |
|---|---|---|
| Red/green lens halves are indistinguishable for deuteranopes | **Confirmed, with numbers.** | The halves (#f05a4f, #46b873) have a luminance contrast of only 1.33:1. CIEDE2000 between them is 66.6 for normal vision, 8.6 under simulated deuteranopia and 17.1 under protanopia (`raw/cvd-pairs.json`). In `logo/current-mark-cvd.png` both halves turn khaki. Red-green CVD affects about 1 in 12 men and 1 in 200 women of Northern European descent, and about 4 to 5% of men of Asian descent[16]. |
| Full-bleed red GAP / green STRONG band reads as Christmas or traffic light | **Confirmed.** | `landing-1440.webp` y 1710 to 2150. It is also the same red/green pair as the logo, so the same 1 in 12 men see two khaki fields. |
| Wide all-caps Optician Sans feels heavy and shouty | **Confirmed, and it breaks the system's own rule.** | Job titles on the job page are set in it. Every competitor and craft reference I measured sets display type in mixed case, weight 300 to 700, mostly with negative tracking (§2.1, §3). Optician Sans also has no ₹ or $ glyph (DESIGN.md). |
| The "Not deep-checked yet…" sentence repeats on every card | **Confirmed.** | 20 of 20 cards on both feeds (`raw/metrics-1440.json`). |
| Every card has two outlined buttons on the right | **Worse: three.** | Deep check, Save, Apply on every card, all outlined, all the same weight. |
| The magnifier loupe in the hero | **Confirmed as a problem.** | Duplicates on-screen text, overlaps the panel edge, doubles the magnifier motif (§1.2). |
| Inconsistent section grounds | **Confirmed.** | 5 ground colours, 5 changes on the landing; connect adds a dark band; every operate page has a dark top bar plus a dark demo banner. |

One more the lead did not list: **the logo is used as a UI icon** on "Deep check" (feed), "Full fit report" (job page)
and "Check the fit" (red/green dot). A brand mark that doubles as a button glyph stops meaning either thing.

### 1.4 Heuristic read (Nielsen, 0 to 4)

| # | Heuristic | Score | Key issue |
|---|---|---|---|
| 1 | Visibility of system status | 3 | Meter, demo banner and deep-check bar are good; the empty-dot meter is ambiguous. |
| 2 | Match with the real world | 2 | Optometry vocabulary (6/60, Rx, "isn't on the chart") on a job site; "first pass" vs "deep check" vs "AI check". |
| 3 | User control and freedom | 3 | Edit preferences, delete my data, guest without account. |
| 4 | Consistency and standards | 2 | Four names for related things (deep check, AI check, fit report, evidence map); logo as button icon; caps rule broken on job titles. |
| 5 | Error prevention | 3 | The cost of a check is stated before it runs. |
| 6 | Recognition rather than recall | 3 | Filters visible, chips show state. |
| 7 | Flexibility and efficiency | 1 | No keyboard triage, no bulk actions, three buttons per card. |
| 8 | Aesthetic and minimalist design | 1 | 20 repeated sentences, 60 equal buttons, seven identical gauges in one viewport. |
| 9 | Error recovery | 3 | Good 404 links, honest fallback copy. |
| 10 | Help and documentation | 3 | "How fit works", the 100-point table. |
| | **Total** | **24/40** | Solid content and honesty under a costume that costs legibility and speed. |

### 1.5 What already works (keep)

Honest live counts with a sync time; the action in the first viewport; "Which is clearer, 1 or 2?"; the 100-point
split table; verdicts carried by shape and word as well as colour (DESIGN.md "Never colour alone"); the requirement to
line wire map; empty states with one next step; privacy promises in plain words; no horizontal overflow at 390 px;
visited job titles turning muted; a keyboard-operable tracker.

---

## 2. Competitors in 2025 and 2026

### 2.1 How they look (measured from computed styles on 31 Oct 2026, `raw/refs.json`; contact sheet `research2/competitors/contact-sheet.webp`)

| Product | Body / display face | Hero headline style | Accent(s) | Hero content |
|---|---|---|---|---|
| Jobright[48] | Inter / Titillium Web | "No More Solo Job Hunting / Do it with AI", 38 px, 600 | black pill buttons, mint #ECFFE0 grounds | a wall of job cards, counters "3,000,000 trusted users", "3x interviews landed", "8,000,000+ total jobs", "400,000+ today's new jobs", a "just now / 1 minute ago" ticker |
| Teal[49] | Roobert | "Build Your Resume. Land 6X more Interviews.", 64 px, 600, -2 px | yellow #F5B501 CTA, blue #5A6FEC | product UI |
| Simplify[50] | CircularXX / DM Serif Display | "Get hired 3x faster…", 84 px serif | deep teal #093B47, #0B5868 | resume UI |
| Huntr[51] | Lato | "Less Hassle, More Interviews", 50 px, 700 | purple #6A4FEB, mint #3DFFB3 | video + kanban |
| Careerflow[52] | Inter / Onest | "Land your dream job. Without the stress.", 64 px, 700 | blue #1570EF | avatars, logos |
| Wellfound[53] | Graphik / Aeonik Fono | "Where great companies meet great people.", 88 px, 500, -3.52 px | near-black #051316, pink tint | two product cards |
| LinkedIn jobs (public)[54] | system UI | "5,000+ Product Manager Jobs in India", 16 px | blue #0A66C2 | job list behind a sign-in modal |
| Naukri[55] | Satoshi | "Find your dream job now", 40 px, 900 | blue #275DF5, orange-red #DE370D "Register" | search box, category chips |
| Instahyre[56] | Gilroy | (no h1) | teal / green | people illustration, company logos |
| Cutshort[57] | Inter | "Job search for the ChatGPT era", 40 px, 700 | purple #5851D3 | illustration |
| JobLens (current)[64] | Atkinson / Optician Sans | eye-chart caps on a dark room | duochrome red + green, lamp yellow | example result + loupe |

Pattern: every competitor is a light ground with one saturated accent and a mixed-case headline at 500 to 900, and
the AI-tool group leads with a quantified outcome claim (Jobright "3x" and "3,000,000 users", Teal "6X", Simplify
"3x"). Inter alone is the body face of Jobright, Careerflow
and Cutshort (and of Linear and Raycast in §3). Purple (Huntr, Cutshort), azure blue (LinkedIn, Careerflow, Naukri,
Teal's secondary), mint/green (Jobright) and yellow (Teal) are taken. JobLens is the only dark, all-caps hero in the
set: distinctive, but it reads as a costume rather than a product.

### 2.2 Product by product: feed, score, evidence, what users say

**Jobright.** Feed of cards with a percentage and band label, freshness and applicant counts (RESEARCH.md §1). Its
homepage now claims 3,000,000 trusted users, "3x interviews landed" and "No.1 Choice for 80% of job seekers after
their first use"[48]. Reviewers, including competing vendors, concede that matching is its strength[30]. A 2026 review
of about 2,200 Trustpilot reviews notes the 4.8 score was built mostly after Jobright claimed its profile on a paid
plan, and that the "Orion agent" is closer to assisted autofill than the marketing suggests[29]. The dominant
complaint is billing: one analysis found about 72% of one-star reviews cite charges after cancellation or auto-renewal
without warning[30]; another lists recurring complaints about expired listings and billing[47]. A Reddit user worries
that postings "do not match the official career page", and a paying user reports removed jobs reappearing and that
"50-70% match usually means it didn't actually do a good job"[31]. Lesson for JobLens: matching quality wins
reviewers; inflated counters, stale listings and billing tricks lose trust. JobLens's live counts and free product are
a real contrast worth showing.

**Teal.** Tracker, Chrome extension and a live per-job match score are called "the best workflow in this category";
the main complaint is that useful AI features need Teal+, and its match score rated a plain resume 9/100 in one
test[32]. Lesson: a score with no explanation reads as arbitrary.

**Simplify.** Autofill-first. A laid-off user testing four tools called it "more of an autofill assistant than a real
applier", and a commenter preferred tools that "only helped with forms and left the actual choices to me" because fast
apply "turned job hunting into a numbers game i could not trust"[33]. Lesson: the trust gap in auto-apply is JobLens's
opening; a calm, deliberate tool fits that user.

**Huntr.** The kanban tracker, refined since 2017, is "still genuinely loved"; the 2024 pivot to AI tailoring brought a
$40/month plan and a free tier capped at 2 AI-tailored resumes in total[34]. Lesson: the tracker is table stakes and
should stay simple and keyboard-friendly (JobLens's already is).

**Careerflow.** Its free LinkedIn profile optimiser is the praised tool; the rest of the free tier is "a demo (1 resume,
10 tracked jobs)", with reports of surprise renewals and stuck ATS scores[35].

**Welcome to the Jungle (ex-Otta).** Blocked to the headless browser[65]. App Store reviewers praise that it "finds
jobs that are a good match for ME instead of having to endlessly scroll"[36]. On Trustpilot the UK profile (otta.com)
shows 4.4 from about 1K reviews, next to LinkedIn at 1.2 (3K) and Indeed at 3 (12K)[37]. Lesson from RESEARCH.md
still holds: one reason per card, one committed colour.

**Wellfound.** The calmest competitor visually (near-black and white, Graphik at weight 500, one tint)[53]. Pay and
equity upfront (RESEARCH.md §1).

**LinkedIn Jobs.** Job match insights summarise how profile and resume meet required and preferred qualifications;
Premium adds a match level against other applicants and a "Top Applicant" rating; hirers do not see either[38]. The
public jobs page sits behind a sign-in modal for most actions[54]. Lesson: required vs preferred is the vocabulary
users know; the competitive read is a paid feature JobLens can give free.

**Indeed.** Blocked to the headless browser[66]. In September 2025 Indeed launched Career Scout, an AI career coach
inside its app that recommends jobs, customises resumes and pre-fills applications; its Harris Poll found 79% of job
seekers wish they had better insight into which jobs align with their skills[39]. That 79% is the clearest outside
statement of the JobLens job to be done.

**Naukri.** Trustpilot 1.5 from 159 reviews, with reviewers describing paid services as a scam, fake recruiters and
auto-pay enabled by default[40]. On r/developersIndia it is still named the platform that works ("I have tried
everything but only Naukri has ever worked for me"), while another user calls its resume ranking "very fishy" and
reports spam postings and fake recruiters[41]. Lesson for the India market: ranking transparency and "no paid boost,
no fake recruiters" are trust differentiators JobLens can state, because they are true.

**Instahyre.** Reviewers praise relevant ML suggestions and a clean interface; cons are recruiters going quiet and a
"repeated push to upgrade"[42]. r/developersIndia names it "better for software development jobs"[41].

**Cutshort.** G2 4.6 from 44 reviews, mostly employer-side ("organized dashboard")[43]. Hero: "Job search for the
ChatGPT era"[57].

**Glassdoor.** Blocked[67]. A Glassdoor product designer describes contextual AI tools inside job descriptions, salary
and review pages "without pulling users out of their flow", framed as "How might we make AI feel like an upgrade, not
a replacement"[44]. Lesson: put the evidence inside the job page, not in a separate tool.

**Product Hunt, 2025 and 2026.** OpenJobs AI was #1 Product of the Day on 16 Mar 2025 with 635 upvotes and 161
comments[45]. Jobmate AI launched on 28 Oct 2026 as an "end-to-end humanized AI copilot" for applications, tailoring
and interview tracking[46]. The pattern in the category is the agent that applies for you. JobLens is the opposite
pitch (read the fine print, apply early to roles you can win), so its gallery must show the evidence, not a dashboard.

### 2.3 What the category teaches

1. Matching quality is what users praise even in hostile reviews; trust is what they lose (counters, stale listings,
   billing)[29][30][31].
2. Light ground plus one saturated accent plus a mixed-case grotesque is the category default (§2.1). JobLens should
   differ through what it shows (the cited line), not through a costume.
3. The AI tools lead with an outcome multiplier (Jobright, Teal, Simplify); JobLens cannot honestly, so it must lead
   with a visible proof.
4. Users distrust automation that takes choices away[33]; a tool that makes their own choices faster is the gap.
5. In India, ranking transparency is itself a trust feature[41].

---

## 3. Craft references: what makes data-dense products feel premium

Measured on 31 Oct 2026 (`raw/refs.json`, contact sheet `research2/craft/contact-sheet.webp`) plus the teams' own
write-ups. Each rule is written so JobLens can apply it.

1. **Don't compete for attention you haven't earned.** Linear's 2026 refresh made the sidebar "a few notches dimmer"
   so the work area takes precedence, made tabs compact and cut icon use[2]. *JobLens:* the dark top bar and dark
   demo banner are the highest-contrast chrome on every operate page; the job list should be the brightest thing.
2. **Structure should be felt, not seen.** Linear rounded and softened borders that "had quietly proliferated"[2].
   *JobLens:* cards inside panels with 1.5 px outlines on every button; replace most outlines with spacing and one
   rule weight.
3. **Generate the theme from a few inputs in a perceptual space.** Linear moved to LCH and replaced 98 theme variables
   with three: base, accent, contrast[1]; Stripe rebuilt its palette in CIELAB so hues at the same level have the same
   perceived lightness and contrast[5]. *JobLens:* define tokens in OKLCH so verdict colours sit at deliberate,
   measured lightness steps (§5b).
4. **Give each step of a colour scale one job.** Geist's ten scales use steps 1 to 3 for component backgrounds, 4 to 6
   for borders, 7 to 8 for high-contrast backgrounds and 9 to 10 for text and icons; Background 2 is "used sparingly"[3].
   *JobLens:* one ground for work, one raised surface, no saturated full-bleed fields on operate pages.
5. **Name type tokens by role and size.** Geist's `text-copy-14` is "the most commonly used text style" and
   `text-label-12-mono` exists for data[4]. Linear uses a display cut for headings and the text cut for everything else[1].
   *JobLens:* one family with a display weight for headings and a mono for IDs, scores and counts.
6. **Display type is mixed case, medium weight, tight.** Measured: Linear 64 px at weight 510 with -1.4 px tracking[58];
   Stripe 48 px at weight 300[59]; Mercury 49 px at 480[61]; Geist 40 px at 600 with -2.4 px[63]; Superhuman 64 px at
   540[62]. None of them sets display in caps.
7. **A mono companion for data.** Linear pairs Inter with Berkeley Mono; Raycast and Vercel pair with Geist Mono
   (measured)[58][60][63]. *JobLens:* line IDs (L4), scores, counts, ages and pay in mono make the evidence look like
   evidence.
8. **One accent, or none.** Linear and Raycast heroes are monochrome (measured)[58][60]. Stripe uses one purple
   (#533AFD) and Mercury one indigo (#5266EB) for actions (measured)[59][61].
9. **Speed is a design property.** Superhuman applies the 100 ms rule: every interaction under 100 ms "so it feels
   instantaneous"[7]. Raycast's three principles are fast, simple and delightful, with icons drawn to one stroke width
   and corner-radius rule[6]. *JobLens:* keyboard triage (j/k, s, o) and HTMX swaps that show their result at once.
10. **Let the content be the brand.** Perplexity's mark combines a computer cursor and an asterisk for citations with
    an open book[8]. A citation-first product already has a precedent for putting the
    citation in the logo.
11. **Products end; craft lessons survive.** Read.cv was acquired by Perplexity in January 2025 and wound down[9][71];
    Arc is sunsetting on 22 December 2026[10]. Treat them as references for craft, not as live benchmarks.

---

## 4. Logo research

### 4.1 Why the current mark fails

- **It is the search icon.** People recognise a magnifying glass as search even without a label, because so many
  products use it that way[12]. In a browser tab or a home-screen grid, the JobLens mark reads as "search", not as a
  brand (`logo/concepts.png`, top row).
- **Its colour idea disappears for 1 in 12 men.** Measured in §1.3: CIEDE2000 66.6 → 8.6 under deuteranopia, and
  the two halves are only 1.33:1 apart in luminance (`logo/current-mark-cvd.png`).
- **At 16 px the halves turn to mud.** The rim and handle survive; the split fill becomes a two-tone smudge. Favicon
  guidance: below 2 px strokes disappear, soft detail blurs, use at most two colours, test on light, dark and coloured
  tab grounds[15].
- **It is used as a button icon**, so the brand mark also means "start a check".

### 4.2 Lens and optics marks in tech, and how they avoid the cliché

- Google Lens has redesigned its logo four times in six years; its recurring elements are viewfinder corners and a
  second dot, never a magnifier[19]. That family (corners plus dot) is now Google's territory, so JobLens should not use
  four corners.
- Perplexity encodes its promise (sources, citations) in the mark: cursor plus asterisk plus book[8].
- The move both make: show what the lens *does* (frame, focus, cite), not what a lens *is*. **[inferred]** from the two
  cases above.

### 4.3 What survives 16 px (rules for the new mark)

From the favicon guidance[15] and the sketch tests (`logo/concepts.png`):
1. Two or three solid shapes, strokes of at least 2 px at 16 px (3 units in a 32-unit grid).
2. One colour on one tile; no gradients, no split fills.
3. No letters except one bold letter; "JobLens" as a wordmark only.
4. Test on white, grey and dark tabs, and next to ten other tabs[15].
5. Avoid shapes that are already UI glyphs: magnifier (search), three bars (menu), arcs (loading), circle in a circle
   (record) (`logo/concepts.png`).

### 4.4 Colour-blind-safe brand colour

- Red-green deficiency is the common case (deuteranomaly alone is the majority)[16]. For deuteranopia, green, yellow,
  orange and light red look alike, while blue and purple stay distinguishable; use blue as the primary distinguishing
  colour and vary lightness[17].
- Okabe and Ito devised a colour-blind-friendly palette[18]; its blue and vermilion make a natural "good" vs "bad"
  pair **[inferred]**.
- Brand rule for JobLens: the brand colour is one blue; verdicts use a blue-leaning teal for "backed" and a vermilion
  for "gap", at different lightness, always with a shape and a word.

### 4.5 2025 and 2026 logo trends: use or avoid

- LogoLounge 2025: tiny screens push "higher contrast, bolder color, and razor-sharp icons that read instantly";
  ultra-chroma hues on one side, earthy tones on the other; a "mini wave of stark sans-serif wordmarks"; and with AI,
  "the problem of too many ideas", so editing is the skill[13].
- LogoLounge 2026: marks that are "more fluid, dimensional, reactive, and system driven", with trends such as Slant
  Break, Echo Arcs, Open Axis and Colorforms, and the reminder that "Logo trends are not instructions. They are
  signals."[14]
- **Use:** a system-driven mark (the logo's brackets are the same brackets as the UI's citation token), a stark
  mixed-case wordmark, high contrast at small sizes.
- **Avoid:** gradients and split fills (fail 16 px and CVD), mascots (off-voice for a trust product), arcs and spinners
  (read as loading), anything that looks AI-generated.

### 4.6 Sketch test results (`logo/concepts.png`, `logo/concepts-deutan.png`)

| Sketch | 16 px read | Deuteranopia | Verdict |
|---|---|---|---|
| Current duochrome magnifier | "search" | halves become khaki | replace |
| **A1 bracket lens `[•]` on lens-blue tile** | crisp `[•]`, unique among job tools | unchanged (blue stays blue) | **recommended** |
| A2 bracket lens on ink tile, blue dot | crisp on light tabs; tile edge vanishes on dark tabs | fine | keep as the dark-mode or monochrome variant |
| B "the line that counts" (three bars) | reads as a menu icon | fine | reject |
| C aperture arcs + focal dot | reads as a loading spinner | fine | reject |

These are direction sketches, not final artwork. The finished mark needs optical correction of the bracket weights,
a 512 px app icon, and a monochrome version.

---

## 5. Synthesis

### 5a. Keep and drop from the eye-test world

| Keep | Why |
|---|---|
| Legibility as the brand's craft value (Atkinson, Braille Institute) | It is true to the product and to readers on phones; Atkinson Hyperlegible Next now ships 7 weights and a mono[20]. |
| Verdicts by shape + word + colour | Already in DESIGN.md; it is what keeps CVD users safe while the colours change. |
| "One colour, one meaning" rules | Linear and Geist both get calm from role-bound colour[2][3]. |
| The cap shown on the same mark as the score | The cap is the product's honesty in one picture. Draw it as a short ruler or bar with a cap tick, not an 11-tick gauge. |
| "Which is clearer, 1 or 2?" | The best persuasion device on the landing; the question also keeps a quiet nod to the lens. |
| The 100-point split table, live counts with sync time, privacy promises, honest copy | Specific and verifiable; no competitor shows this. |

| Drop | Why |
|---|---|
| Optician Sans and all-caps display | Heavy at size, unreadable for long titles, no ₹ or $, breaks its own rule on job titles (§1.2). |
| Duochrome red/green (logo, landing band, favicon) | Fails 1 in 12 men (§1.3); reads as a traffic light. |
| The magnifier mark and the loupe | Search-icon cliché[12]; duplicates content. |
| Acuity notation, "Rx", "isn't on the chart" | Jargon from someone else's profession. |
| The dark exam-room hero as a costume | Five ground changes; competes with the evidence. A dark close band can stay. |
| Lamp-yellow fills on every fresh card | Freshness becomes text with a small dot; yellow is too loud for a fact. |
| The 11-tick semicircle on every card | Seven identical drawings per viewport (§1.2); the numeral plus a cap bar says more. |

### 5b. Three candidate directions

All contrast ratios are WCAG 2.x, computed by `tools/palettes.py` (`raw/palettes.json`). CVD numbers are CIEDE2000
between the "strong" and "gap" colours under normal vision / deuteranopia / protanopia / tritanopia, Machado 2009 at
full severity[28]. For comparison, the current DESIGN.md pair (#17784a vs #c42b2b) scores **62.1 / 13.4 / 10.2 /
59.6** with a luminance ratio of 1.03:1 between them.

#### Direction A: "Cited" (recommended)

**Concept.** JobLens reads like a well-edited document: every claim carries its citation. The resume and the posting
are the two sources; JobLens is the editor that annotates one against the other. The interface is calm, white and
exact, built from type, rules and one citation token. Nothing decorates; the brackets, line IDs and quoted lines are
the ornament. It turns "every point cites a line" from a sentence on the landing into something the eye sees in every
card.

**Palette.**

| Token | Hex | Text pairs (contrast) |
|---|---|---|
| Paper | #FFFFFF | |
| Ground | #F6F7F9 | |
| Ink | #14171C | on paper 17.96, on ground 16.76 |
| Ink 2 | #3F4652 | on paper 9.51, on ground 8.87 |
| Ink 3 (floor for any text) | #5B6370 | on paper 6.06, on ground 5.66 |
| Rule / rule strong | #E3E6EA / #8A939E | rule strong 3.11 on paper (borders only) |
| Lens blue (brand, links, focus, citation token, logo tile) | #2348C9 | on paper 7.39, on ground 6.89, on tint #EAEFFC 6.42, white on lens 7.39 |
| Strong (backed) | #005766, tint #E0F0F2 | on paper 8.22, on tint 7.01 |
| Partial (neutral, half ring) | #4A5260, tint #EEF0F3 | on paper 7.87, on tint 6.90 |
| Gap | #BD400D, tint #FDEEE7 | on paper 5.38, on tint 4.76 |

Strong vs gap: **45.2 / 42.9 / 34.2 / 53.9**, luminance ratio 1.53:1 (a lightness cue on top of hue, shape and word).
Partial is deliberately neutral: a half-filled ink ring and the word "Partial", so no third hue has to be told apart.

**Type.** Atkinson Hyperlegible Next for everything readable and for display (variable, weights 200 to 800; SIL Open
Font License 1.1[21]; ₹ U+20B9 present; Latin subset as one variable woff2 = 31.5 KB) plus Atkinson Hyperlegible Mono
for line IDs, scores, counts, ages and pay columns (variable 200 to 800; google/fonts `ofl/` = OFL 1.1[22]; no ₹, so
never set money in mono; 16.1 KB subset). Measured in `raw/fonts.json`; total about 47.6 KB against today's 65.9 KB
across four files (roman only; add Next Italic, a separate file, only if italics earn their bytes). Display: Next at
650 to 700, sentence case, -0.01 em to -0.02 em tracking, no caps. Known trade-off: both Atkinson cuts draw a slashed zero by default and Next has no `zero` feature to switch it off (3-contour zero,
measured), so "10" always reads "1Ø"; test it with five users before the build, and if it reads as a glitch swap the
text face for IBM Plex Sans (plain zero, slashed alternate) and keep the mono.

Not Inter and not Geist: Inter is the measured body face of Jobright, Careerflow, Cutshort, Linear and Raycast
(§2.1, §3), and Geist is Vercel's own typeface, built around Vercel's design principles[11] (it is OFL 1.1[27], so
licensing is not the issue; sameness is).

**Signature component: the citation token.** `[L4]` in mono, lens blue, on every credited requirement. On a card it
sits at the end of the one evidence line ("Built the weekly SQL revenue model… [L4]"); on hover or focus it shows the
full resume line in a popover; on the report it is the wire's end. The report's score breakdown becomes a **fit
receipt** borrowed from B: one row per requirement with verdict, citation and points, and the cap as its own line
("Cap: Tableau has no line in your resume → 69").

**Sketch.** `research2/mock/cited-feed.html`, rendered as `mock/cited-feed-1440.webp` and `mock/cited-feed-390.webp`:
the same three kinds of card (checked, checked and capped, estimate) with one icon action each, a mono score with a
state word and a cap tick, one evidence line with its `[L4]` token, and a filled-dot meter. At 390 px a card takes
about 200 px (today about 470 px), so the first card starts near 300 px and two and a half fit in the first 844 px.
It is a research sketch with fictional data, not the build.

**Logo.** The bracket lens `[•]` (sketch A1): two square brackets as the lens rim, one dot as the focus and the cited
line, white on a lens-blue tile; wordmark "JobLens" in Atkinson Hyperlegible Next 700, mixed case. The brackets are the
same brackets as the citation token, so the logo is the product's own UI element (system-driven, §4.5). Passes the
16 px and deuteranopia tests.

**Risks.** Brackets can read as "code" to some people **[inferred]**; mitigate with square, heavy terminals and the dot.
Google Lens owns corners plus dot[19]; brackets are two sides, not four corners, but check it side by side. A white,
type-led UI looks plain if spacing and type scale are not exact: this direction has nowhere to hide sloppiness.

#### Direction B: "Ledger"

**Concept.** Your fit as a statement of account. Each requirement is a line item; each credited point has a
reference; the cap is a line, not a footnote. A dense, tabular, dark-capable operate UI in the Linear and Mercury
register: graphite surfaces, mono numbers, keyboard first.

**Palette (dark).** Bg #0E1014; surface #161A20; raised #1E242C; rule #2B323C; text #ECEFF3 (16.51 on bg, 15.14 on
surface); text 2 #AEB6C1 (8.53); text 3 #8D97A4 (5.90 on surface, 5.28 on raised); signal #8FA8FF (7.66 on surface; bg
text on signal 8.35); strong #6CCFE0 (9.68); partial #AEB6C1 (8.53, neutral); gap #FF9466 (8.05). Strong vs gap:
**45.2 / 39.7 / 33.9 / 60.2**.

**Type.** IBM Plex Sans (variable width and weight; google/fonts `ofl/` = OFL 1.1[23]; ₹ present; 54.5 KB variable
subset or 18.2 KB per static weight) plus IBM Plex Mono (OFL 1.1[24]; ₹ present, so INR columns can be mono; 12.9 KB
per weight). Plex has a plain zero with a slashed alternate (measured), which solves the "1Ø" issue.

**Signature component.** The fit receipt as the main view of a job: requirement | verdict | cited line ID | points,
subtotal, cap line, total.

**Logo.** The "line that counts" sketch failed (reads as a menu icon), so B needs a monogram, for example a J whose
stem ends in a tick **[inferred]**, untested.

**Risks.** Dark UI for reading long job descriptions; feels like a fintech or developer tool; Plex carries IBM's
identity; a "receipt" can suggest payment on a free product.

#### Direction C: "Focus"

**Concept.** Keep the lens, lose the costume: optics as clarity. One committed brand colour (ultramarine) used the way
Otta used yellow, mixed-case grotesque display, and one authored motion: the cited line pulls from blur into focus
when its requirement is selected (static under reduced motion).

**Palette (light).** Paper #FFFFFF; ground #F4F5F7; ink #0F1115 (18.90); ink 2 #424955 (8.31 on ground); ink 3 #5D6572
(5.39 on ground); focus #2F2BD9 (8.51 on paper; white on focus 8.51); focus deep #1D1A8F (white 13.15); focus tint
#ECEBFD (focus on tint 7.24); strong #005F6B (7.37); partial #4D5562 (7.52, neutral); gap #C4440E (5.02). Strong vs gap:
**46.3 / 42.3 / 33.3 / 55.2**.

**Type.** Schibsted Grotesk for display and UI (google/fonts `ofl/` = OFL 1.1[25]; weights 400 to 900; ₹, `tnum` and
`zero` present; 40.6 KB variable subset) plus Source Serif 4 italic for quoted resume lines, like quotations in a paper
(OFL 1.1[26]; ₹ present; the variable file is heavy at 114 KB, so ship one static italic instance, about 17 KB).

**Signature component.** Focus brackets and the focus pull on the evidence row.

**Logo.** Aperture arcs plus a focal dot; the sketch read as a loading spinner at 16 px, and corners plus dot is Google
Lens territory[19].

**Risks.** Ultramarine sits close to Stripe's #533AFD and Mercury's #5266EB and next to Huntr and Cutshort purple
(measured, §2.1, §3); motion adds performance and accessibility cost; the least tied to "cites a line".

### 5c. Recommendation: A, "Cited", with B's receipt inside the report

1. **It is the positioning, drawn.** PRODUCT.md's claim is that the score is a set of checkable claims. A shows the
   check, the citation token, on every surface; the logo is the same token. No competitor shows line citations
   (PRODUCT.md, §2), and Perplexity shows a citation can carry a brand[8].
2. **It fixes the owner's complaint at the root.** The new mark is one colour, survives 16 px and survives
   deuteranopia (§4.6); the verdict pair goes from 13.4 to 42.9 CIEDE2000 under deuteranopia.
3. **It suits the main user's scene.** Active switchers triage 5 to 30 roles a week on a laptop or a phone (PRODUCT.md).
   Craft references show calm, dense, mixed-case, one-accent interfaces are what "premium operate" looks like (§3);
   the eye-test costume scores 1/4 on minimalism and efficiency (§1.4).
4. **It keeps what is true.** Atkinson's legibility story, the honest voice, the cap, "Which is clearer, 1 or 2?".
5. **It is cheaper to run.** About 47.6 KB of fonts instead of 65.9 KB, the same two-family budget, and a real ₹
   glyph instead of the system fallback.
6. **It stands out on Product Hunt without a costume.** The category is light ground, one loud accent and, for the AI
   tools, an outcome multiplier (§2.1); JobLens shows a quoted line with a citation and a capped score.

Why not B: dark-first hurts long reading and the receipt metaphor suggests payment; its best idea (the receipt) moves
into A's report. Why not C: its colour sits in a crowded part of the spectrum, its mark collides with Google Lens, and
its signature is motion rather than evidence.

### 5d. Top 15 improvements, in priority order

P0 = before the 7 Nov launch; P1 = launch week; P2 = after.

1. **P0. New mark and wordmark.** Bracket lens `[•]` on lens blue, "JobLens" in mixed case; regenerate favicon, PWA
   icons, OG image, PH thumbnail. Remove the mark from buttons. *Evidence:* §1.3 CVD numbers, search-icon
   recognition[12], 16 px rules[15], `logo/concepts.png`.
2. **P0. Red/green out of the brand; CVD-safe verdicts.** Strong #005766, partial neutral #4A5260, gap #BD400D, each
   with its mark and word. *Evidence:* 13.4 → 42.9 CIEDE2000 under deuteranopia (§5b); 1 in 12 men[16]; blue as the
   distinguishing colour[17].
3. **P0. One primary action per feed card.** Title is the link to the job; Save becomes an icon toggle with a label
   for screen readers; Apply moves to the job page (it is an external link and should be a deliberate step); Deep
   check moves to the batch bar ("Deep check top 10") and to the job page. *Evidence:* 60 equal outlined buttons per 20
   cards (§1.1); "don't compete for attention you haven't earned"[2].
4. **P0. Delete the repeated sentence.** Explain first pass vs deep check once, in the results header; on the card,
   show the state as one word next to the score ("estimate" or "checked"). *Evidence:* 20 of 20 cards (§1.1).
5. **P0. The first feed a visitor sees must show citations.** Pre-compute and cache the deep check for the fictional
   demo persona's top 10, so `/demo` and `/jobs/sample` open with cited lines, then recapture PH gallery image 2.
   *Evidence:* the demo feed and the PH gallery feed shot both show zero cited lines today (§1.2); PH visitors decide
   from the first frame (RESEARCH.md §1, "Product Hunt launches").
6. **P0. Landing hero: the product, not the chart.** One sentence-case headline, one real-looking card (score with
   cap bar, title, one cited line with `[L4]`, one gap), both actions, the fine print. Remove acuity notation and the
   loupe. *Evidence:* §1.2; every competitor hero shows product UI or a single plain claim (§2.1).
7. **P0. Landing middle: remove the GAP/STRONG band, fix "Which is clearer".** Fold its two lines into option 2; replace
   the blurred 87% card with a crisp, clearly labelled "typical score"; fix the quote wrapping under the requirement
   chip; use two grounds only (paper for the page, ink for the close band). *Evidence:* §1.2, §1.3.
8. **P1. Type swap.** Atkinson Hyperlegible Next for display and text, Atkinson Hyperlegible Mono for IDs and numbers;
   no caps display anywhere; job titles in Next 700 at 1.25 rem on cards. *Evidence:* §2.1 and §3 measurements; Next's
   7 weights and language support[20]; ₹ present, fonts 65.9 → 47.6 KB (`raw/fonts.json`).
9. **P1. One number per job.** Merge first-pass match and deep-check fit into one score whose status changes from
   "estimate" to "checked", with the cap drawn on the same bar. *Evidence:* the report page shows "Match score 92, no AI"
   beside the fit score (§1.2); PRODUCT.md lists this as open; RESEARCH.md principle 3 on Simplify's two
   scores.
10. **P1. Each card leads with one line of evidence.** Checked: the strongest cited requirement and its `[L4]`, plus
    the cap line if capped. Unchecked: the single best overlap in words ("Your SQL revenue model ↔ 'owns weekly
    forecasting'"), not four keyword pills. Skill pills, if kept, must not look like filter pills. *Evidence:* §1.2
    affordance clash; keyword lists are the pattern the positioning rejects (PRODUCT.md).
11. **P1. Mobile density: three cards per 844 px.** Compact card (score, title, company and place, one evidence line,
    one icon action); chrome under 120 px by merging the demo banner into a one-line strip and keeping the subnav
    sticky; all targets at least 24 px. *Evidence:* card ≈ 470 px, chrome ≈ 190 px, 12 small targets (§1.1, §1.2); the direction A sketch fits a card in
    about 200 px (`mock/cited-feed-390.webp`).
12. **P1. Job page: requirements before the posting, posting with its structure.** Keep the source's headings and
    bullets; put "What they ask / what you have" (or its upload prompt) above the posting; on phones the side rail
    goes after the content. *Evidence:* flattened posting and rail order (§1.2); Glassdoor's in-context AI[44].
13. **P1. One name and one picture for the quota.** "Deep checks" everywhere (top bar, cost lines, limit panel);
    filled dots for checks left ("●●○ 2 left today"). *Evidence:* "free deep checks" vs "free AI check" (§1.2);
    heuristic 4 (§1.4).
14. **P1. Connect: proper sign-in buttons and file input.** Follow Google's Sign in with Google branding (required
    for app verification[70]) using an inline SVG mark (CSP allows inline SVG and `data:` images); style the file input
    like the upload button. *Evidence:* `connect-1440.webp`.
15. **P2. Keyboard triage and instant feel.** j/k between cards, s save, o open, d deep check, ? shortcut sheet; every
    swap shows its result within 100 ms (optimistic state for Save). *Evidence:* the 100 ms rule[7]; Raycast's fast and
    simple principles[6]; users triage 5 to 30 roles a week (PRODUCT.md).

Smaller items: freshness as text plus a small lens-blue dot instead of a yellow fill; 404 with one heading ("This page
isn't here") and the existing links; replace "Rx" with "How the 100 points split"; keep faded wire-map rows at 4.5:1 or
better (dim the borders, not the text); show the source's posting date and "synced" time on every card in mono.

---

## 6. Questions for Saumya

1. Does the bracket lens `[•]` feel like JobLens to you, or like a developer tool? (A1 vs A2 in `logo/concepts.png`.)
2. Is losing green-means-good acceptable? "Backed" becomes a deep teal-blue, which colour-blind users can separate from
   "gap"; a greener teal would read more "positive" but separates less (CIEDE2000 21 vs 43 under deuteranopia).
3. Can the demo persona's top 10 be deep-checked once and cached, so the first feed shows citations without spending
   the visitor's free checks?
4. One score or two? The recommendation is one score with an "estimate / checked" status.

---

## Files

- `research2/site/`: 38 WebP captures of 10 pages at 1440 and 390 px (full page and first viewport), each under 300 KB.
- `research2/competitors/`, `research2/craft/`: first viewports at 1440 px plus contact sheets.
- `research2/logo/`: `current-mark-cvd.png`, `concepts.png`, `concepts-deutan.png`.
- `research2/mock/`: `cited-feed.html` (direction A sketch; loads the OFL fonts from the scratch dir only to render)
  and its 1440 and 390 px renders.
- `research2/raw/`: `metrics-1440.json`, `metrics-390.json`, `refs.json`, `cvd-pairs.json`, `palettes.json`, `fonts.json`.
- `research2/tools/`: `capture.py`, `capture_refs.py`, `compress.py`, `cvd.py`, `palettes.py`, `fonts.py` (needs a
  venv with fonttools and brotli), `logo_sketches.py`, `grep_page.py`.

## Sources

[1] https://linear.app/now/how-we-redesigned-the-linear-ui — Linear: How we redesigned the Linear UI (2024)
[2] https://linear.app/now/behind-the-latest-design-refresh — Linear: A calmer interface for a product in motion (2026)
[3] https://vercel.com/geist/colors — Vercel Geist: Colors
[4] https://vercel.com/geist/typography — Vercel Geist: Typography
[5] https://stripe.com/blog/accessible-color-systems — Stripe: Designing accessible color systems
[6] https://www.raycast.com/blog/a-fresh-look-and-feel — Raycast: A fresh look and feel
[7] https://blog.superhuman.com/superhuman-is-built-for-speed — Superhuman: built for speed, the 100ms rule
[8] https://bpando.org/logos/perplexity — BP&O: New logo for Perplexity by Smith & Diction
[9] https://techcrunch.com/2025/01/17/perplexity-acquires-read-cv-a-social-media-platform-for-professionals — TechCrunch: Perplexity acquires Read.cv
[10] https://arc.net — Arc: A farewell to Arc (captured 31 Oct 2026)
[11] https://vercel.com/font — Vercel: Geist font
[12] https://www.nngroup.com/articles/magnifying-glass-icon — NN/g: The magnifying-glass icon in search design
[13] https://www.logolounge.com/trend/2025-logo-trend-report — LogoLounge 2025 Logo Trend Report
[14] https://justcreative.com/logo-design-trends-2026 — JustCreative: 2026 LogoLounge trends
[15] https://logoquill.com/blog/favicon-design-guide — LogoQuill: Favicon design guide 2026
[16] https://colorvisionlabs.com/color-blindness-statistics — Color Vision Labs: colour blindness statistics
[17] https://designsystemproblems.com/accessibility-compliance/deuteranopia-color-palette — Design System Problems: deuteranopia palette
[18] https://siegal.bio.nyu.edu/color-palette — Siegal lab: Okabe-Ito colour-blind-safe palette
[19] https://9to5google.com/2023/04/25/google-lens-logo-change — 9to5Google: Google Lens logo changes
[20] https://www.brailleinstitute.org/about-us/news/braille-institute-launches-enhanced-atkinson-hyperlegible-font-to-make-reading-easier — Braille Institute: Atkinson Hyperlegible Next launch
[21] https://github.com/googlefonts/atkinson-hyperlegible-next/blob/main/README.md — Atkinson Hyperlegible Next README (OFL 1.1)
[22] https://github.com/google/fonts/tree/main/ofl/atkinsonhyperlegiblemono — google/fonts: Atkinson Hyperlegible Mono (ofl/)
[23] https://github.com/google/fonts/tree/main/ofl/ibmplexsans — google/fonts: IBM Plex Sans (ofl/)
[24] https://github.com/google/fonts/tree/main/ofl/ibmplexmono — google/fonts: IBM Plex Mono (ofl/)
[25] https://github.com/google/fonts/tree/main/ofl/schibstedgrotesk — google/fonts: Schibsted Grotesk (ofl/)
[26] https://github.com/google/fonts/tree/main/ofl/sourceserif4 — google/fonts: Source Serif 4 (ofl/)
[27] http://github.com/vercel/geist-font — vercel/geist-font (SIL OFL 1.1)
[28] https://www.inf.ufrgs.br/~oliveira/pubs_files/CVD_Simulation/CVD_Simulation.html — Machado, Oliveira, Fernandes 2009: CVD simulation
[29] https://www.wobo.ai/blog/jobright-review — Wobo: Jobright review 2026 (competitor)
[30] https://www.resumly.ai/answers/jobright-review — Resumly: Jobright review 2026 (competitor)
[31] https://www.reddit.com/r/cscareeradvice/comments/1ponvy7/how_legit_is_jobright — Reddit r/cscareeradvice: How legit is JobRight?
[32] https://hiredradar.com/teal-hq-review — HiredRadar: Teal HQ review 2026
[33] https://www.reddit.com/r/jobs/comments/1twglx9/i_tried_4_job_automation_tools_over_3_months — Reddit r/jobs: 4 job automation tools
[34] https://www.wobo.ai/blog/huntr-review — Wobo: Huntr review 2026 (competitor)
[35] https://www.wobo.ai/blog/careerflow-review — Wobo: Careerflow review 2026 (competitor)
[36] https://apps.apple.com/us/app/welcome-to-the-jungle-otta/id1640509194?see-all=reviews — App Store: Welcome to the Jungle (Otta) reviews
[37] https://www.trustpilot.com/review/www.welcometothejungle.com — Trustpilot: Welcome to the Jungle France
[38] https://www.linkedin.com/help/linkedin/answer/a7120158/find-how-you-match-up-with-jobs-on-linkedin — LinkedIn Help: how you match up with jobs
[39] https://www.indeed.com/news/releases/indeed-introduces-new-suite-of-hiring-products-career-scout-talent-scout-premium-sponsored-jobs-and-indeed-connect — Indeed: Career Scout launch (Sep 2025)
[40] https://www.trustpilot.com/review/www.naukri.com — Trustpilot: Naukri
[41] https://www.reddit.com/r/developersIndia/comments/1kg25hd/which_platform_is_most_useful_for_job — Reddit r/developersIndia: most useful job platform
[42] https://www.revwala.com/company/instahyre/reviews — RevWala: Instahyre reviews
[43] https://www.g2.com/products/cutshort/reviews — G2: Cutshort reviews
[44] https://www.piyush.design/transforming-glassdoor — Piyush: Building job seeking for the AI age (Glassdoor)
[45] https://www.hunted.space/dashboard/openjobs-ai/launches/openjobs-ai — hunted.space: OpenJobs AI PH launch
[46] https://aitoolly.com/ai-news/article/2026-10-28-jobmate-ai-launches-on-product-hunt-as-an-end-to-end-humanized-ai-copilot-for-streamlining-job-appli — AIToolly: Jobmate AI PH launch
[47] https://jobhire.ai/blog/jobright-ai-review-and-decision-guide-2026 — jobhire.ai: Jobright review 2026 (competitor)
[48] https://jobright.ai — Jobright homepage (captured 31 Oct 2026)
[49] https://www.tealhq.com — Teal homepage (captured)
[50] https://simplify.jobs — Simplify homepage (captured)
[51] https://huntr.co — Huntr homepage (captured)
[52] https://www.careerflow.ai — Careerflow homepage (captured)
[53] https://wellfound.com — Wellfound homepage (captured)
[54] https://www.linkedin.com/jobs/search?keywords=Product%20Manager&location=India — LinkedIn public job search (captured)
[55] https://www.naukri.com — Naukri homepage (captured)
[56] https://www.instahyre.com — Instahyre homepage (captured)
[57] https://cutshort.io — Cutshort homepage (captured)
[58] https://linear.app — Linear homepage (captured)
[59] https://stripe.com — Stripe homepage (captured)
[60] https://www.raycast.com — Raycast homepage (captured)
[61] https://mercury.com — Mercury homepage (captured)
[62] https://superhuman.com — Superhuman homepage (captured)
[63] https://vercel.com/geist/introduction — Vercel Geist introduction (captured)
[64] https://getjoblens.vercel.app — JobLens live site (captured 31 Oct 2026)
[65] https://www.welcometothejungle.com/en — Welcome to the Jungle (blocked: CloudFront 403)
[66] https://www.indeed.com — Indeed (blocked: Cloudflare)
[67] https://www.glassdoor.com/index.htm — Glassdoor (blocked: Cloudflare)
[68] https://www.perplexity.ai — Perplexity (blocked: Cloudflare)
[69] https://read.cv — Read.cv (deployment paused, captured)
[70] https://developers.google.com/identity/branding-guidelines — Google Identity: Sign in with Google branding guidelines
[71] https://read.cv/a-new-chapter — Read.cv: A new chapter (winding down, joining Perplexity)
