# JobLens redesign: research

Research for INBOX item B (part 1). Sources were read on 30 Oct 2026 with web search and page extraction; no logins,
so in-product details come from vendor help centres, public pages and hands-on reviews (named per line). Where a
source is a competitor of the product it reviews, that is noted.

Method: for each product, what it does on the surfaces JobLens has (feed, fit score, resume matching, job detail,
saved/tracker, onboarding, empty and limit states), what JobLens should steal, and what it should avoid. Then a
synthesis of 10 principles, each tied to its evidence.

---

## 1. Product by product

### Teal (tealhq.com)
**What it does**
- Job Matcher lives inside the resume builder: pick a job from your tracker, search Teal's board, or paste a JD.
  Keywords from the JD are listed on the right, green if they appear in the resume, red if missing. Hovering a
  keyword scrolls to it in the resume, ignores it, or generates a bullet with AI.
  ([Teal help: Using the Job Matcher](https://help.tealhq.com/en/articles/12060992-using-the-job-matcher))
- The public tool page promises a 0 to 100% match score from "keywords, skills and experience requirements" and
  "gaps, wins, and what to fix". The landing copy leans on "land 6X more interviews".
  ([Teal: Resume Job Description Match](https://www.tealhq.com/tool/resume-job-description-match))
- Free users see a limited number of surfaced keywords; Teal+ sees all (same help page).
- Tracker: one-click bookmark from 40+ boards via a Chrome extension, "rate your excitement", notes, stages.
  ([Teal: Job Tracker](https://www.tealhq.com/tools/job-tracker))

**Steal**
- Hover-to-locate: pointing at a requirement scrolls to and highlights the resume text. This is the same gesture as
  the JD Fit wire map, and Teal proves users understand it.
- The JD is the unit of work: you can paste one anywhere (our "Check any JD").

**Avoid**
- Keyword presence as the definition of a match. A keyword in a skills list is not evidence of having done the work.
- Paywalling the explanation (hiding keywords behind Teal+). The explanation is our product; never meter it.
- Unverifiable outcome claims ("6X more interviews").

### Jobright (jobright.ai)
**What it does**
- Feed of cards, each with a percentage and a band label (Strong, Good, Fair Match), a freshness stamp and an
  applicant count. Opening a job splits the score into experience level, skills and industry experience (one review
  saw "88% STRONG MATCH" with "Experience Level 100%").
  ([RoboApply review, Oct 2026](https://roboapply.jobs/blog/jobright-review),
  [Jobity review, Sep 2026, competitor](https://jobity.io/blog/jobright-review))
- Reviewers consistently rate the matching as the best part ("match scores that show their working", "the job
  detail pages are the richest I have seen").
  ([FavTutor review, Aug 2026](https://favtutor.com/jobright-ai-review/), Jobity)
- Landing (at its PH launch): social proof in the hero, short pain headline, autoplay 33 s video demoing the three
  features, a live job counter and a fast scrolling job ticker, two scrolls of testimonials, and the one interactive
  piece (a job search box) at the very bottom. Searching opens an unauthenticated feed with the match score hidden.
  ([Growth Grove case study](https://growthgrove.beehiiv.com/p/jobright-case-study-growth-learning))
- Trust failures reviewers found: the "8,000,000+ total jobs / 400,000+ today" counters are hardcoded; the free tier
  is used up in about 10 minutes (3 customisations); resume tailoring "fabricates experience you don't have"; one
  tailored resume added a language (Go) the source never mentioned; one freshness timestamp "did not survive a
  check". ([Hirecarta, competitor](https://hirecarta.com/blog/jobright-review), Jobity)

**Steal**
- Band word plus number on every card, and freshness plus competition on the card face, not buried in detail.
- A sub-score split on the detail page.
- An unauthenticated feed as the first experience.

**Avoid**
- Hiding the product's best moment (try it) at the bottom of the landing page; JobLens puts the action in the first
  viewport.
- Fake-live counters. JobLens's counts are live from the index and must stay that way, with the sync time shown.
- Tailoring that invents skills or numbers. Our fabrication guard should be visible UI, not a backend detail.
- A free tier that ends before the visitor has seen value, and a limit that arrives as a wall.
- Fast auto-scrolling tickers (the case study calls it dizzying; it also fails WCAG 2.2.2 without a pause).

### Simplify (simplify.jobs)
**What it does**
- Two numbers that are easy to confuse: Resume Score (out of 100, keywords plus content and formatting checks) and
  Keyword Match ("6 of 10" extracted terms found). The help page has to warn that they differ for the same resume and
  job and that neither predicts an interview.
  ([Simplify help: Resume Score and keyword matching](https://help.simplify.jobs/articles/2175778-understand-resume-score-and-keyword-matching))
- Copilot extension autofills applications and tracks them automatically; resume tailoring shows matched and
  missing keywords. ([Simplify Copilot](https://simplify.jobs/copilot),
  [Simplify help: tailor with Copilot](https://help.simplify.jobs/articles/0515607-tailor-your-resume-with-copilot))
- Job cards carry practical filters as labels (for example H1B "Sponsors" / "Does not sponsor").
  ([FavTutor](https://favtutor.com/jobright-ai-review/))

**Steal**
- Fractions read better than percentages for evidence: "6 of 10" is concrete. JobLens can say "5 of 7 requirements
  backed by your resume".
- Plain disclaimers next to the number: what it measures and what it does not.

**Avoid**
- Two scores with overlapping names on one screen. JobLens has a first-pass match score and a deep-check fit score;
  the redesign must name them differently and show which one a card is using (see principle 3).

### Huntr (huntr.co)
**What it does**
- Job Match Score now LLM-weighted: qualifications are a third to a half of the score, must-haves weigh most,
  keywords under 20% "to prevent keyword stuffing". Shown as five bands (Poor, Weak, Fair, Good, Great) rather than
  only 0 to 100. Items are marked Covered or Not Covered with a + to add details or draft a bullet with AI.
  ([Huntr help: Job Match Score](https://help.huntr.co/en/articles/12241684-job-match-score))
- Tracker is a kanban board with drag and drop, activity timeline, contacts, documents, map view and metrics.
  ([Huntr: Job Tracker](https://huntr.co/product/job-tracker))

**Steal**
- Bands as the primary read, number second. A band is easier to act on and harder to over-read.
- Must-have versus nice-to-have weighting stated in plain words (JobLens goes further: a missing must-have caps the
  score).
- Kanban columns by stage, with dates on the card ("Applied 3 days ago").

**Avoid**
- Drag-only stage changes. JobLens's tracker is keyboard-operable today and must stay so (a stage select on every
  card, drag as an enhancement only).
- "Add it with AI" next to a Not Covered item without a guard; it invites writing claims that are not true.

### Jobscan (jobscan.co)
**What it does**
- Match Rate: percentage overlap between a resume and one pasted JD, from hard skills, job title, soft skills,
  education and other keywords; recommends 75%. Needs an account and a JD before showing anything; a few free scans
  a month. Its own page calls the rate "a visualization tool", not something employers see.
  ([ATS Score Checker explainer, competitor](https://atsscorechecker.io/ats-checkers/jobscan),
  [Jobscan resume scanner](https://www.jobscan.co/resume-scanner))

**Steal**
- The paste-a-JD, get-a-report loop as a standalone entry point (our Check any JD page).
- Being explicit that the number is guidance, not an employer's verdict.

**Avoid**
- An account wall before the first result.
- A target number to chase ("get to 75%"), which pushes keyword stuffing. JobLens's target is evidence, not a
  number: "add a line that shows you did this", never "add this word".

### Welcome to the Jungle (formerly Otta)
**What it does**
- Preferences instead of a search box (role, level, salary, remote, company size, values), then a curated feed shown
  one role at a time with a short "why this matches you". Salary shown where provided, with a push on companies to
  provide it. Reviewers call it the best-designed product in the category and praise that it "respects your time.
  One role at a time, a reason for each, no infinite scroll of noise".
  ([The Anti Job Board review, Oct 2026, competitor](https://www.theantijobboard.com/reviews/welcome-to-the-jungle))
- Limits named in the same review: curated coverage only (companies pay to be listed), and "a good match is shared
  with everyone else who fits", so curation does not cut competition. The brand stayed "the same yellow" after the
  acquisition. ([WTTJ: Otta is now Welcome to the Jungle](https://solutions.welcometothejungle.com/en/otta-is-now-welcome-to-the-jungle))

**Steal**
- A one-line reason on every card, in words, before any number.
- A single committed brand colour used with total consistency (Otta's yellow is recognisable at thumbnail size).
- Calm density: fewer, better cards above the fold; the rest on demand.

**Avoid**
- Pretending curation solves competition. JobLens shows competition explicitly (applicant signals, posting age).

### Wellfound (formerly AngelList Talent)
**What it does**
- Salary, equity and remote policy "upfront" on every listing; jobs without compensation are not shown fully.
  Remote is broken into remote-only, timezone overlap and "remote-first or remote-friendly" culture signals.
  ([Wellfound: remote startup jobs](https://wellfound.com/candidates/remote),
  [Wellfound help: salary required](https://help.wellfound.com/article/743-compensation-salary-expectations-job-promote))
- Hero headline is a six-word contrast ("Skip the commute. Not the startup."), then three honest counters.

**Steal**
- Pay and workplace on the card face. When pay is missing, say "Pay not stated" rather than leaving a gap, so the
  absence is information.
- Precise remote vocabulary (Remote, Hybrid, On-site, plus country restriction when known).

**Avoid**
- Pushing a profile and "AI interview" before any value; that is a recruiter-side product's onboarding, not ours.

### LinkedIn Jobs
**What it does**
- Job match insights summarise how the profile and resume meet required and preferred qualifications. Premium adds
  a match level against other applicants and a "Top Applicant" rating; hirers do not see it.
  ([LinkedIn help: how you match up](https://www.linkedin.com/help/linkedin/answer/a7120158/find-how-you-match-up-with-jobs-on-linkedin))
- Third-party reading: Top Applicant appears when you rank in the top half for postings with 10+ applicants.
  ([The Interview Guys](https://blog.theinterviewguys.com/linkedins-new-ai-job-match-tool/))
- Job pages state posting age and an applicant band ("1 week ago · Be among the first 25 applicants",
  "4 days ago · Over 200 applicants").
  ([example posting](https://www.linkedin.com/jobs/view/staff-designer-product-creative-at-reddit-inc-4226522611),
  [example posting](https://uk.linkedin.com/jobs/view/founding-designer-design-engineer-at-well-funded-agentic-ai-startup-at-jack-jill-4432954443))
- Seekers react strongly to the applicant number ("A job went live 40 minutes ago and shows 100+ applicants. Would
  you still go for it?").
  ([LinkedIn post](https://www.linkedin.com/posts/lucienkrogel_a-job-went-live-40-minutes-ago-and-shows-activity-7366385217248370688-xU8z))

**Steal**
- Age plus competition as one phrase, the way seekers already read it ("19 h ago, early").
- Required versus preferred as the two groups of a match explanation (our must-have / nice-to-have).

**Avoid**
- Selling the competitive read as a paid upgrade. JobLens shows it free.
- Applicant counts presented as exact when they are bands; JobLens must label its competition signal as an estimate
  and say where it comes from.

### Freshness evidence (category-wide)
- Several 2026 explainers converge on the first 24 to 48 hours as the decisive window for applications
  ([ResumeAlign](https://resumealign.ai/blog/apply-first-24-hours-job-posting/),
  [JobsTrack](https://jobstrack.io/blog/first-mover-advantage-applying-early-tech-jobs)). These are vendor blogs, so
  treat them as directional. The stronger evidence is JobLens's own: the owner's applications to weeks-old postings
  converted 0 of 67 (docs/PRD.md section 1).

### Product Hunt launches and first-visit conversion
- A clear demo in the very first frame of the listing was the most decisive launch-day choice in one 2026 write-up:
  "People watched the product actually work before they read a single word." Short, specific taglines that name the
  one differentiator beat clever ones; transparent pricing above the fold builds trust.
  ([CyberSygn launch lessons](https://cybersygn.io/blog/what-launching-on-product-hunt-taught-me/))
- PH visitors "skim fast" and compare you to alternatives; common failures are a mismatch between the PH tagline and
  the hero, a slow first 10 seconds, competing CTAs, and generic social proof.
  ([Launch List](https://www.launch-list.org/blog/startup-landing-page-conversion-after-product-hunt))
- Jobright's own PH-week landing put the interactive piece last; the reviewer would have tried it first.
  ([Growth Grove](https://growthgrove.beehiiv.com/p/jobright-case-study-growth-learning))
- Product-led onboarding guidance: an instant value moment within about 60 seconds, then a guided activation path.
  ([Arcade](https://www.arcade.software/post/product-led-onboarding))

### Empty and limit states
- Empty states should say what the system is doing (is it loading, filtered out, or genuinely empty?), teach the
  feature, and offer a direct path to the key task.
  ([NN/g: Designing empty states](https://www.nngroup.com/articles/empty-state-interface-design/))
- Quota UX: show consumption before the limit, warn early, make the at-limit moment a fair path rather than a wall,
  and never phrase a system limit as the user's fault.
  ([SaaS UI: usage and quota patterns](https://www.saasui.design/blog/saas-usage-quota-limits-ux-patterns),
  [UX Handbook: rate limit messaging](https://ux.tfmstyle.com/guide/design-rate-limit-and-quota-messaging))

---

## 2. What the category does, in one table

| Surface | Category default | JobLens move |
|---|---|---|
| Fit score | A percentage or band; keywords green/red | A band and a number, the number traceable to cited resume lines, with a visible cap |
| Card | Title, company, %, age, applicants | Same, plus one quoted evidence line and the must-have status |
| Detail | Sub-score bars | Requirement-to-line wire map, cap gauge, gap talking points |
| Tailoring | AI rewrites; known to invent skills | Rewrites that show the source line and flag any new number or skill |
| Limits | Hidden until hit, then a paywall | A meter from the first check, and a free path (sign-in) that unlocks unlimited |
| Landing | Social proof, video, interactive last | The working action and a real result in the first viewport |

---

## 3. Design principles for JobLens (synthesis)

1. **Show the working, not the number.** Every score appears beside the evidence that produced it: on cards, one
   quoted resume line; in detail, every line. *Evidence:* reviewers praise Jobright for scores "that show their
   working" (FavTutor) and Teal/Huntr for covered vs not-covered lists; Simplify needs a help article to explain what
   its number measures. Our differentiator is the cited line, so it must be visible at the card level.

2. **Band first, number second, cap always.** Lead with the band word (High, Medium, Low fit), then the number, and
   when a must-have is missing, show the cap on the same mark ("capped at 69: 1 must-have missing"). *Evidence:*
   Huntr moved from 0 to 100 to five bands; Jobright pairs % with Strong/Good/Fair; JobLens's cap rule exists to stop
   a flattering number hiding a dealbreaker (PRD, BRIEF).

3. **One name per number.** The first-pass ranking number is "match"; the deep check's number is "fit". They never
   share a label, colour or position. *Evidence:* Simplify's Resume Score vs Keyword Match confusion
   (Simplify help).

4. **Value before account, inside the first viewport.** The landing's first screen holds the working action (upload
   or try the sample) and a real, fictional-labelled result. *Evidence:* PH visitors decide in seconds and favour a
   demo in the first frame (CyberSygn, Launch List); Jobright buried its interactive piece (Growth Grove); Jobscan's
   account wall is its main complaint (ATS Score Checker).

5. **Freshness and competition are fit.** Age and an applicant/competition estimate sit next to the band on every
   card, as one phrase seekers already read ("19 h ago, early"). *Evidence:* LinkedIn's "1 week ago · Over 200
   applicants" convention and the reactions it causes; the owner's 0 of 67 data point; the 24 to 48 h window
   (vendor blogs, directional).

6. **Never invent, and show that you didn't.** Tailored bullets display their source line and a guard result
   ("no new numbers or skills"); live counts show their sync time. *Evidence:* Jobright's tailoring added skills the
   user never had (Jobity, Hirecarta) and its counters were hardcoded (Hirecarta). Trust lost on one detail spreads
   to the whole product.

7. **Limits are a meter, not a wall.** Show "2 of 3 free deep checks left today" from the first check, warn at the
   last one, and at the limit keep everything else working while offering the free unlock (sign-in) and the reset
   time. *Evidence:* quota UX guidance (SaaS UI, UX Handbook); Jobright's free tier "evaporates" in 10 minutes
   (Hirecarta).

8. **One reason per card, in words.** A short, specific line of why ("Your SQL revenue model matches their
   'own the weekly forecast'") beats a skills chip cloud. *Evidence:* Otta's "why this matches you" and its praise for
   respecting time (Anti Job Board).

9. **Upfront facts over hidden ones.** Pay, workplace and location on the card face; when unknown, say so ("Pay not
   stated"). *Evidence:* Wellfound's salary-upfront rule and remote vocabulary.

10. **Every state is designed, and none blames the user.** Empty feed after filters says which filter emptied it and
    offers to relax it; an AI fallback says why it fell back; a 404 offers the way back. *Evidence:* NN/g empty
    states; JobLens's own per-card fallback reasons already do this for the deep check.

11. **Keyboard and small screens are first-class.** Tracker stage changes by select, not only drag; the wire map
    collapses to a stacked list with the cited line under each requirement at 375 px. *Evidence:* Huntr's drag-first
    kanban; JobLens's Lighthouse A11y >= 95 budget and mobile-first PH revisits.

12. **One committed colour system that carries meaning.** Colour means something everywhere it appears (strong,
    partial, gap, fresh), so a thumbnail is readable at a glance; decoration does not borrow those colours.
    *Evidence:* Otta/WTTJ's single yellow kept through an acquisition; the current JobLens uses orange for action,
    freshness and links at once, which blurs meaning.
