# Alert-parser hold-out P9 (scorecard row S11)

FICTIONAL: every company, person, job id and tracking token in these fixtures is invented. Platform hosts are used
only in the platform's own job-URL shapes; every other domain is `example.com` / `example.net` / `.invalid`.
Every message carries the header `X-Fixture: fictional`.

## Protocol

1. The labelling conventions below were written down **before** any hold-out email was written.
2. Ten hold-out emails `tests/fixtures/alerts/holdout_p9_*.eml` were written (generator:
   `evals/alerts/make_p9_fixtures.py --holdout`), then each `.json` expectation was typed **by hand from the email
   content**, before the parser ran on any of them.
3. The parser ran once on the hold-out set; that first-try score is recorded below and never re-measured away.
4. A separate DEV set `tests/fixtures/alerts/dev_p9_*.eml` (other new variations, also hand-labelled) was written.
   Parser changes were driven **only by DEV failures** and had to be generic (no sender-, company- or id-specific
   rules taken from a hold-out file).
5. The hold-out was measured again after the DEV-only fixes. Hold-out `.json` files are never edited after the
   first run; a labelling mistake found later is documented here instead.

## Labelling conventions (fixed before writing the hold-out)

Scored fields (scripts/scorecard_measure.py `score_alert`): `platform` per email, plus per expected job
`external_id, title, company, location, url, salary, posted_text, posted_at`. Jobs are matched by `external_id`;
missing and extra jobs count as wrong. The values follow the output contract in docs/user-sync.md:

| Field | Label rule |
|---|---|
| platform | the platform whose alert this is, also when a user forwarded it; `null` (and no jobs) for a non-alert email |
| external_id | `<platform>:<job id>` with the id taken from the job URL as in the docs/user-sync.md sender table |
| url | the canonical job URL from that table (tracking wrappers unwrapped, tracking parameters dropped) |
| title | the job title as shown, without a company or experience suffix/prefix the sender adds |
| company | the company name as shown, without rating, "at"/"Company:" labels |
| location | the location text as shown on the card, minus a "Location:" label or icon and minus employment-type pieces (Full-time, Contract); `null` when the card shows none |
| salary | the salary text as shown (one line, verbatim); `null` when absent or "Not disclosed / Not specified" |
| posted_text | the posted text as shown, minus a leading "Posted" / "Posted:" / "Posted on"; `null` when absent |
| posted_at | posted_text resolved against the email's `Date` header (UTC, `%Y-%m-%dT%H:%M:%SZ`, days = 24 h, "today"/"just now" = the Date itself); `null` when posted_text is absent |

Forwarded emails in the hold-out carry no posted text, so `posted_at` never depends on which Date (outer forward vs
quoted original) is meant.

## Hold-out set (10 emails, 18 jobs, 154 scored fields)

| File | Sender | Variation |
|---|---|---|
| holdout_p9_naukri_plaintext_qp | Naukri | text/plain only, quoted-printable, numbered cards, `5-9 Yrs \| salary \| places` meta row, `click.naukri.com/clk?url=` links, `Posted:` label, +0530 Date |
| holdout_p9_linkedin_newtemplate_b64 | LinkedIn | newer div template (`jobs-listings@`), multipart/alternative, base64, non-ASCII companies/places (Kühn & Söhne, Æblegård, München), EUR `/yr` salary |
| holdout_p9_indeed_outlook_fwd | Indeed | forwarded from Outlook by another person (`FW:`, From/Sent/To/Subject block), every link wrapped in Outlook SafeLinks, monthly INR salary, snippets |
| holdout_p9_glassdoor_single_qp | Glassdoor (.com) | digest with ONE job, `partner/jobListing.htm?jobListingId=`, `Company 4.2 ★` above the title, USD est. salary, `2d` |
| holdout_p9_wellfound_tagline_qp | Wellfound | company link + tagline row above the job link, `Place • Full-time • 3 years of exp`, non-ASCII companies (Ñandú, Coöperatief), EUR, `hi.wellfound.com` sender |
| holdout_p9_instahyre_labels_8bit | Instahyre | `Company:` / `Location:` / `Experience:` labelled rows, 8bit transfer encoding, en dash in a title |
| holdout_p9_foundit_tracked_qp | foundit | links behind foundit's own click tracker (`redirect_to=`), icon rows, `Posted N days ago`, `Not Specified`, multipart |
| holdout_p9_hirist_multipart_qp | hirist | `Company - Title - Sub (5-9 yrs)` title with a dash inside the title, multipart |
| holdout_p9_cutshort_at_company_b64 | Cutshort | `at Company` line, skill-chips row, base64 HTML only |
| holdout_p9_naukri_nonalert_profileviews | Naukri | NOT an alert (profile views; links to profile, search and recommended-jobs pages only): expect `null`, 0 jobs |

Label hashes at first run: `evals/alerts/holdout_p9_labels.sha256` (`sha256sum -c` must stay OK).

## First-try result (parser at the start of this run, before any change)

`.venv/bin/python evals/alerts/holdout_report.py --diff` (full output saved in `holdout_p9_first_run.json`):

| File | Correct / fields | Wrong fields |
|---|---:|---|
| cutshort_at_company_b64 | 15/17 | company kept the `at ` prefix (2 jobs) |
| foundit_tracked_qp | 0/17 | `redirect_to=` is not an unwrapped tracking parameter, so no job link was found: platform `None`, both jobs missing |
| glassdoor_single_qp | 8/9 | company = the email heading: with one job the whole email is the card, and the heading line came first |
| hirist_multipart_qp | 17/17 | |
| indeed_outlook_fwd | 17/17 | |
| instahyre_labels_8bit | 17/17 | |
| linkedin_newtemplate_b64 | 25/25 | |
| naukri_nonalert_profileviews | 1/1 | |
| naukri_plaintext_qp | 13/17 | titles kept the `1. ` / `2. ` numbering; the `5-9 Yrs \| 20-32 Lacs P.A. \| Bengaluru, Hyderabad` row was taken whole as the salary, so the location was lost |
| wellfound_tagline_qp | 17/17 | |
| **Total** | **130/154 = 84.4%** | 5 of 10 files perfect |

## DEV set and parser changes

The DEV variations were chosen before the first hold-out run (planned alongside the hold-out list) and written
afterwards; they deliberately do not copy the hold-out failure layouts.

| DEV file | Variation | Before | After |
|---|---|---:|---:|
| dev_p9_linkedin_reply_quoted_text | LinkedIn text alert quoted in a reply (`On ... wrote:` + `> ` on every line), 7bit | 11/17 | 17/17 |
| dev_p9_naukri_html_hybrid_b64 | Naukri HTML, doubly-encoded `url=` tracker, `Hybrid - City`, base64, `naukrimail.com` | 17/17 | 17/17 |
| dev_p9_glassdoor_text_only | Glassdoor text/plain: company (with/without `3.8 ★`) above the title | 13/17 | 17/17 |
| dev_p9_wellfound_applemail_urldefense | Apple Mail forward, links rewritten by Proofpoint URL Defense v3 and v2 | 0/17 | 17/17 |
| dev_p9_iimjobs_text_b64 | iimjobs text/plain, base64, `Location:` / `Posted:` labels, `1 week ago` | 17/17 | 17/17 |
| dev_p9_foundit_nonalert_profile | foundit non-alert (profile completion): `null`, 0 jobs | 1/1 | 1/1 |
| dev_p9_instahyre_fwd_attachment | Instahyre alert forwarded as a `message/rfc822` attachment | 17/17 | 17/17 |
| dev_p9_indeed_newtemplate_qp | Indeed `Remote in City`, `From ₹... a month`, `Posted 30+ days ago`, `Active 2 days ago` (employer activity, not a posted date) | 15/17 | 17/17 |
| **Total** | | **91/120 (75.8%)** | **120/120** |

Parser changes (joblens/alerts/parse.py), each driven by a DEV failure above and written generically:
1. Proofpoint URL Defense v3 (`urldefense.com/v3/__<url>__;...`) and v2 (`u=` with `-XX` escapes) are unwrapped
   (wellfound_applemail_urldefense).
2. Text parts: leading `>` quote markers are dropped, and a change of quote depth is a paragraph break
   (linkedin_reply_quoted_text).
3. `Active N days ago` / `Employer active ...` is noise, not a posted date (indeed_newtemplate).
4. A card line ending in a star rating (`Acme 3.8 ★`) is the company line; for Glassdoor, whose cards put the
   company above the title, a text card without a title link takes the first line as company (glassdoor_text_only).

**Disclosure.** Change 4 also fixes the one wrong field of `holdout_p9_glassdoor_single_qp` (company = heading), and
that failure was known when the change was written. The rule was needed for the DEV file (its first card is
`Northbeam Fictive Consulting 3.8 ★` above the title) and is the same signal the parser already used to clean a
rating off a company name, but a stricter reading would count that file at its first-try 8/9. Both numbers are
given below.

No change was made for the other hold-out failures (numbered text titles and a `exp | salary | place` row in which
the salary piece is detected; a `redirect_to=` click tracker; an `at Company` line), because no DEV file failed on
them. Adding DEV files built to mirror known hold-out failures would leak the hold-out into tuning.

## Final result (after the DEV-only fixes)

| File | First try | Final |
|---|---:|---:|
| cutshort_at_company_b64 | 15/17 | 15/17 |
| foundit_tracked_qp | 0/17 | 0/17 |
| glassdoor_single_qp | 8/9 | 9/9 |
| hirist_multipart_qp | 17/17 | 17/17 |
| indeed_outlook_fwd | 17/17 | 17/17 |
| instahyre_labels_8bit | 17/17 | 17/17 |
| linkedin_newtemplate_b64 | 25/25 | 25/25 |
| naukri_nonalert_profileviews | 1/1 | 1/1 |
| naukri_plaintext_qp | 13/17 | 13/17 |
| wellfound_tagline_qp | 17/17 | 17/17 |
| **Total** | **130/154 = 84.4%** | **131/154 = 85.1%** (130/154 if the glassdoor fix is discounted) |

S11 (target >= 90%) does not pass. The misses are concentrated: one unknown tracker parameter costs a whole email
(17 fields), which is the biggest real-world risk: an unrecognised wrapper silently yields zero jobs. No hold-out
label mistakes were found; every `.json` is byte-identical to the first run (`holdout_p9_labels.sha256`).

### Next step that keeps the measurement honest
This hold-out has now been seen. To move S11 legitimately: (1) someone who has not read this file writes a fresh
DEV set with other variations (other click trackers, numbered/indexed cards, `at Company` lines are all plausible
real variants), the parser is tuned on it; (2) a NEW hold-out (`holdout_p10_*` or similar, with the scorecard glob
updated by the owner) is written before that tuning and measured once. Re-tuning against this set would make it a
second DEV set.

## Commands
- `.venv/bin/python evals/alerts/holdout_report.py [--set dev] [--diff]`: per-file score (same scoring as S11)
- `.venv/bin/python -m pytest tests/test_alerts_p9.py -q -s`: DEV asserted, hold-out printed, label hashes checked
- `.venv/bin/python scripts/scorecard.py --rows S11`
- `sha256sum -c evals/alerts/holdout_p9_labels.sha256`
