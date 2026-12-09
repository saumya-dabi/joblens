# Prototype 3: three visual directions (2026-12-09)

Static HTML, no build step. Each file shows the same four screens with the same fictional content
(Jordan Vale is a fictional person; every company is fictional):

1. Landing (guest)
2. Jobs feed with the reading pane (signed in, after a fit check, with "New since your last visit")
3. Fit report for one job
4. Applications board (stages, dates, next steps)

| File | Direction | Signature |
|---|---|---|
| `a-marked.html` | Marked | The resume words that earned credit carry a highlighter mark; the quote leads the card, the number follows |
| `b-strip.html` | Strip | Every job shows its requirements as a strip of marks (backed, partly backed, missing), read before the number |
| `c-loupe.html` | Loupe | A lens ring holds the score and fills with the share of requirements backed; landing shows the lens over resume lines |

All three follow the IA and glossary proposed in RESEARCH-4: nav Jobs, Check a job, Applications, Prep;
"Estimate" (High, Medium, Low), "Fit check", "Fit report", "Fit checks left".
Fonts load from Google Fonts here only; the build self-hosts the chosen pair (two families at most).
Screenshots: `shots/<file>-<screen>-<width>.png`, taken with Playwright on the office PC.
