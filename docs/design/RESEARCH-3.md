# RESEARCH-3: first visit to value (2026-12-08)

**Question.** A first-time guest lands, uploads a resume and reaches the first AI-checked, cited score. What stops them, and what does the evidence say to change?

**Sources:**
- Two live guest walks on joblens.club on 2026-12-08, at 1440 px in Chrome, with new fictional resumes (a data analyst and a senior product manager), plus the public `/jobs/sample`.
- The code at `4177c1d`.
- A desk scan of 11 products and published UX guidance, with sources at the end.

**Not measured:**
- The PostHog funnel. No read key was available, so there are no visitor conversion figures after launch day.
- Phones. Chrome would not go below 1200 CSS px, so phones are covered by the headless layout suite instead.
- Signed-in users.

## Headline

**At the moment JobLens delivers its proof, it tells the user their matches are bad, and then hides the proof.**

| | Senior PM resume (profile 210, warm) | Data analyst resume (profile 209, cold) |
|---|---|---|
| Estimates of the top 10 before the check | 77.4 to 81.7 (mean 79.1) | 79 to 84 (top 6 read off the page) |
| Checked scores of the same 10 | 25 to 68 (mean 42.0) | 0 strong (80+), 1 good (60-79), 9 weak (<60) |
| Drop from estimate to checked | mean **37.1** points (min 10.4, max 56) | not computable per job (no API read for this session) |

The public sample feed has the same pattern. Its top cards are estimates of 88 to 90, and its 9 checked jobs come to 1 strong, 2 good and 6 weak.

### Why it happens

- **Two scales, one ruler.** The estimate (stage 2: title 0.30, skills 0.25 and so on) and the checked score (requirements judged against cited lines, capped at 69 or 49 when must-haves are missing) are both shown as 0 to 100. Nothing calibrates one to the other, so the estimate runs about 37 points high on this resume.
  - DR-022 chose "one score per job with a state word". The state word does not stop a 79 from reading as better than a 48.
- **The sort mixes the two scales.** `view.order_by_shown_score` (`joblens/web/view.py:350`) sorts page 1 by whatever number each card shows. After the check, the ten jobs that now carry evidence fall **below** unchecked estimates.
  - On reload, the senior PM feed opened on two unchecked "77 estimate" cards. The cited jobs had moved down.
  - The live-updated view before the reload had the opposite order (48, 49, 25 above a 79 estimate), so the same feed showed two orders within a minute.
- **"best fit first" is then false either way.** Either a checked 25 sits above an estimate of 79, or the estimates the product itself calls less reliable come first.

**Consequence:** the cited evidence is JobLens's one feature no competitor documents (see the scan below). Right now it reads as a downgrade, and then it leaves the top of the screen.

## Timings measured (2026-12-08, 1440 px, one run each)

| Step | Cold (profile 209) | Warm (profile 210) | What the copy says |
|---|---|---|---|
| Click "Upload" to feed visible | **13.9 s** (POST and redirect 3.95 s, feed body 9.5 s) | **3.9 s** | "usually takes under 2 seconds" (`app.js:211`) |
| First checked card | about 29 s | 17 s or less (4 of 10 already done) | "takes a few minutes" (`deep_check.html:42`) |
| All 10 checked | about 42 s | 46 s | "takes a few minutes" |

**What the timings show:** the copy oversells the upload and undersells the deep check. Only the cold first feed is past NN/g's 10 s limit for keeping attention [23]. The landing hero never calls `/api/warm` (`app.js:100` runs only on `/start`), and the landing upload is a full-page POST with no progress bar.

## Other findings

| # | Finding | Evidence |
|---|---|---|
| F3 | **Deep checks are spent without the user deciding.** Every upload auto-spends 1 of 3 free checks. The count is the higher of session and IP. A second upload from a different browser on the same network already showed "1 left today". | Walk 2; `trial.py:41-63`; DR-026 |
| F4 | **The hero form is 71 words.** The 45-word consent paragraph comes before the button. The button is still above the fold at 1440 x 900. | Walk 1; `landing.html:16-24` |
| F5 | **No way past an unreadable file.** A scanned PDF, an image or a .doc gets an error with no route forward. DESIGN.md specifies a paste-text fallback that was never built. | `profile/extract.py:63-100`; DESIGN.md about lines 675-678 |
| F6 | **The bar's count changes after the fact.** It said "Checked 9 jobs" and later, after reload, "Checked 10 jobs" for the same check. | Walk 2 |
| F7 | **On the desktop feed, the empty "Select a job" pane takes about half the width until a job is clicked.** | Walk 1 screenshot |
| F8 | **The value moment is not measured.** PostHog is set in production (the `JOBLENS_POSTHOG_TOKEN` name is present on Vercel), but there is no time-to-first-checked-score event, no read access for this audit, and the layout tests are off in CI (`check.yml`). | Vercel env names; `check.yml` |

## What the market does (desk scan, accessed 2026-12-08)

**Account and match explanations:**
- No product checked documents a no-account path from resume to explained score.
  - Welcome to the Jungle requires an account and a resume first [13]. Careerflow and LinkedIn gate at sign-up [19][14].
- Match explanations are keyword lists (Simplify, Teal) or qualification summaries (LinkedIn, Huntr) [6][9][14][12]. None quotes resume lines as evidence.
- Products that give a 0 to 100 score say what a good number is: Huntr 79-90, Teal 80+, Simplify about 70% [12][9][6].

**Published guidance:**
- **Account timing:** delay the account until after the first task [26].
- **Waiting:** past 10 s, show percent done [23]. A moving indicator makes people willing to wait about 3 times longer [24].
- **Layout shift:** never move content under the reader; reserve the space for content that arrives late [32].
- **Explanations:** they raise acceptance whether or not the AI is right [30]. So state the limits, and let the user dispute a citation [29][31].

## Implications, ranked by effect on the first checked score

1. **Make the checked score trustworthy and visible.** Never let the estimate and the checked score compete on one scale or one sort. (F1)
2. **Stop moving the list.** Update cards in place; sort only when the user asks. (F1, [32])
3. **Be honest about time, and pre-warm.** Give the upload real progress, and state real timings for the deep check, which is about 45 s, not "a few minutes". (Timings, [23][24])
4. **Show the quota before it is spent, and count it per session.** (F3)
5. **Hero:** keep the button first and cut the consent paragraph to one line plus details. (F4)
6. **Add the paste-text fallback.** (F5)
7. **Measure** the time to the first checked score and the funnel. (F8)

## Sources (accessed 2026-12-08)

The numbers come from the desk scan's full list of 33 sources. Only the sources cited here are listed.

- [6] Understanding the Keywords Score, Simplify Help. https://help.simplify.jobs/articles/2175778-understanding-the-keywords-score
- [9] Jobscan vs Teal, Jobscan (competitor-authored). https://jobscan.co/blog/jobscan-vs-teal/
- [12] Job Match Score, Huntr Help. https://help.huntr.co/en/articles/10552323-job-match-score
- [13] How to get started on Welcome to the Jungle as a candidate, WTTJ Help. https://help.welcometothejungle.com/en/how-to-get-started-on-welcome-to-the-jungle-as-a-candidate
- [14] Find how you match up with jobs on LinkedIn, LinkedIn Help. https://www.linkedin.com/help/linkedin/answer/a7120158
- [19] Choose your Plan, Careerflow. https://www.careerflow.ai/pricing-page
- [23] Response Times: The 3 Important Limits, Nielsen Norman Group. https://www.nngroup.com/articles/response-times-3-important-limits/
- [24] Progress Indicators Make a Slow System Less Insufferable, Nielsen Norman Group. https://www.nngroup.com/articles/progress-indicators/
- [26] Login Walls Stop Users in Their Tracks, Nielsen Norman Group. https://www.nngroup.com/articles/login-walls/
- [29] Evaluating the effectiveness of explanations for recommender systems, UMUAI 2012. https://research-portal.uu.nl/en/publications/evaluating-the-effectiveness-of-explanations-for-recommender-syst/
- [30] Does the Whole Exceed its Parts?, CHI 2021, arXiv. https://arxiv.org/abs/2006.14779
- [31] Explainability + Trust, Google PAIR People + AI Guidebook. https://pair.withgoogle.com/chapter/explainability-trust/
- [32] Cumulative Layout Shift (CLS), web.dev. https://web.dev/articles/cls
