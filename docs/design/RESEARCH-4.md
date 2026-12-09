# RESEARCH-4: journey audit for the revamp (2026-12-09)

**Finding: JobLens's matching and evidence are ahead of the market, but its structure isn't.**
- Six nav items, two of them over the same rows.
- Five names for the one AI feature.
- No way to replace a resume.
- No reason to come back.
- A first screen on phones with no job on it.

The revamp fixes structure first (DR-043), then the look (DR-042, owner pick), then the journeys (DR-044 to DR-047).

## Method

| | |
|---|---|
| Live walks | joblens.club, 2026-12-09. Headless Chromium (Playwright) on the office PC, at 1440 x 900 and 390 x 844. A new fictional resume ("Jordan Vale", data analyst, 4 years; every company fictional). Three runs, guest only. Guest data deleted by `/delete` after each run: 1 profile and 1 session each time. |
| Code | `main` at `a501fb8` (PR 16), web layer and docs |
| Desk scan | 12 job-search products, free tier only, vendor pages first, accessed 2026-12-09 (sources below) |
| Not measured | Signed-in journeys on production (no test account was made), the PostHog funnel (no read key), real phones |

## Timings (live, one guest each, warm unless stated)

| Step | 1440 | 390 |
|---|---|---|
| Landing, cold first hit (curl, 2026-12-09) | 9.3 s | n/a |
| Landing, warm, to DOMContentLoaded | 0.24 s | 0.13 s |
| Upload to feed URL | 4.7 to 7.3 s | 5.7 to 5.9 s |
| Fit check of 10 finished (first run, uncached) | 40 s | n/a |
| Fit check of 10 finished (repeat resume, cached reads) | 12 s | 13 s |
| `/jobs/sample` cold first hit (curl) | 13.4 s | n/a |

## Findings

| # | Journey | Finding | Severity |
|---|---|---|---|
| J1 | All | **Two navs and six items.** The landing and the app had different menus. Saved and Tracker were two pages over the same rows. Connect took a main slot for a feature few visitors use. | High |
| J2 | All | **Five names for one feature:** Deep check, Full fit report, Fit report, JD Fit report, Check a JD. The guest allowance was named three ways. | High |
| J3 | Guest | **Prepare for the interview** showed to guests on the pane, the job page and the tracker cards, and led to a 401 page. | Medium |
| J4 | Resume | **No way to replace a resume** once a profile exists: "Upload resume" leaves the nav (`base.html:51`) and no page links `/start`. A guest upload silently replaces the account's resume on sign-in (`joblens/auth/store.py:232`). | High |
| J5 | First visit, phone | **The first job card starts about 790 px down at 390 px.** The score explainer (open by default) and the fit-check box fill the first screen. | High |
| J6 | First visit | **The first verdict is mostly "weak".** For the data analyst resume the checked top 10 was 0 strong, 1 good, 9 weak, 2 capped, and a Data Engineer role was in the top 10. The verdict reads as "you are not qualified", not "here is where you fit". | High |
| J7 | First visit | **The checked group isn't sorted until "Show checked jobs first" is pressed** (40, 46, 47, 33 in estimate order). The header still says "best estimate first". | Medium |
| J8 | First visit | Cold first hit 9.3 s on `/`, 13.4 s on `/jobs/sample`. Warm, both are under 0.6 s. | High |
| J9 | Return | **No return loop:** no alerts (email went with SES on 2026-12-04) and no "new since your last visit". | High |
| J10 | Apply | **Applications has no dates and no next step.** Tracker notes can't be edited on the board. Any stage can move to any other with no record. | Medium |
| J11 | Add jobs | Connect leads with a "Coming soon" Gmail card. The extension needs developer mode. | Low |
| J12 | Copy | Explanations repeat: the score explainer, the fit-check box and the cap note on the same screen. Timing copy did not match measured times (RESEARCH-3 F2). | Medium |

## Desk scan: what free users get elsewhere (accessed 2026-12-09)

**Pattern:** none of the 12 products verified shows matched jobs before sign-up, and none says its fit check cites resume lines. What every free user expects:
- a matched feed;
- tunable alerts (daily or weekly, no empty emails);
- a tracker that takes jobs from any board;
- autofill.

What gets charged for: tailoring, cover letters and interview prep.

| Capability | Free at | JobLens today |
|---|---|---|
| Matched feed without an account | none verified | Yes (the differentiator) |
| Fit check that cites resume lines | none found | Yes (the differentiator) |
| Job alerts, user-tuned | LinkedIn, Indeed, Cutshort, Wellfound, Welcome to the Jungle, Naukri, Jobright | **No** (J9) |
| Tracker for jobs from any board | Teal (unlimited), Welcome to the Jungle, Simplify, Huntr (100), Careerflow (10) | Partly: paste a link, alert import, extension; no dates or next steps (J10) |
| Autofill | Simplify, Huntr; Careerflow limited | No (non-goal: JobLens never applies for the user) |
| Tailoring and cover letters | Mostly paid; Huntr 2 free | Fit report suggests lines |
| Interview prep | Paid at Careerflow and Naukri | Free for 10 jobs when signed in |

Sources: Huntr pricing (huntr.co/pricing); Careerflow plans (careerflow.ai/pricing-page); Simplify+ help (help.simplify.jobs/articles/5623502); Jobright app listing and compare page (apps.apple.com/us/app/jobright-ai-job-search/id6738236788, jobright.ai/compare/simplify); Teal job tracker (tealhq.com/tools/job-tracker, snippet); LinkedIn job alerts help (linkedin.com/help/linkedin/answer/a511279); LinkedIn Premium Career (premium.linkedin.com/careers/career); Welcome to the Jungle help on alerts and tracking (help.welcometothejungle.com); Wellfound for job seekers (wellfound.com/candidates/overview); Cutshort FAQ (cutshort.io/faq); Indeed job alerts help (support.indeed.com, snippet); Naukri app listing (apps.apple.com/app/id482877505). All accessed 2026-12-09. Teal, Naukri, Instahyre and Indeed pages refused automated fetches; their rows rest on search snippets and are marked so in the session notes.

## What the revamp changes, by finding

| Finding | Change | DR |
|---|---|---|
| J1, J2, J3 | One nav, Applications, one glossary, guest prep opens sign-in | DR-043 |
| All, look | New visual direction from three prototypes (`docs/design/prototype-3/`) | DR-042 (owner pick) |
| J5, J7, J8, J12 | First visit: jobs in the first screen on phones, checked group sorted, CDN-cached landing and sample, shorter copy, the first fit check free | DR-044 |
| J4 | Replace resume keeps preferences; a choice on sign-in instead of a silent overwrite | DR-045 |
| J10 | Applications with dates, next steps and editable notes | DR-046 |
| J9 | "New since your last visit" and an opt-in email digest through Resend (off until the key and DNS exist) | DR-047 |
| J6 | Open: show the share of requirements backed with the score, and revisit calibration with `deep_check_first_result` data | later |
| J11 | Add jobs page shows only what works today | PR G |
