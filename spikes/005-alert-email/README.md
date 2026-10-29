# S5 — Synthetic job-alert parsing spike

**Verdict:** A small deterministic parser can extract source, title, company, location and apply URL from four plainly labelled synthetic plain-text alert shapes. This supports DR-001 option B as a low-risk fallback, but does not validate actual sender templates, HTML/multipart variations, or real-world field accuracy; those require broader fixtures before production. No inboxes or real messages were accessed.

**Run:** `python3 -m unittest -v` from this directory.

| Fixture | Source | Extracted fields | Result |
|---|---|---|---|
| linkedin.eml | LinkedIn | title, company, location, URL | pass |
| naukri.eml | Naukri | title, company, location, URL | pass |
| indeed.eml | Indeed | title, company, location, URL | pass |
| glassdoor.eml | Glassdoor | title, company, location, URL | pass |

All fixtures are fictional and synthetic. This spike does not contact the source platforms.
