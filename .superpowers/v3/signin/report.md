# v3 lane A — sign-in popup + /signin page: report

Branch `v3-signin` (base 962aa0e). No merge, no deploy. Attempt 2 (the first attempt saved only the tests, c74ad51).

## Per spec item ("The sign-in popup (spec)", R1, R2)

| Spec item | What I did | Evidence |
|---|---|---|
| Markup: `<dialog id="signin-dialog" class="signin-dialog" aria-labelledby="signin-h">`, guests only | `partials/signin_dialog.html` (close button in `<form method="dialog">`, `.signin-reason` line, `data-copy-save/limit/keep`) wraps `partials/signin_body.html`; base.html includes it once when `guest and not htmx` and not on /signin | `test_topbar_sign_in_opens_the_popup_and_works_without_js`, `test_signed_in_pages_have_no_dialog` |
| Body: brand mark, "Sign in to JobLens", lede, "Continue with X" in PROVIDERS order (R1), Coming soon for unconfigured, 3 reassurance lines, Gmail fine print, Privacy/Terms | `signin_body.html` (h2 in the dialog, h1 on the page) | `test_dialog_lists_every_provider_with_next` |
| Google branding: white, 1 px `#747775` border, four-colour G | `.btn-provider.btn-google` in the v3 signin CSS block | `test_dialog_js_contract` (CSS part), shots |
| next = current path + query via `safe_next`, never /signin | `router._signin_next()`; `render()` sets `signin_next` + `signin_providers` for guests | `test_signin_next_keeps_the_query_...`; open-redirect cases in `test_signin_page_without_js` |
| `data-next` rewrites provider hrefs; `data-signin-reason` shows the context line | app.js v3 signin block | Playwright: synthetic `data-next=/p/9/feed data-signin-reason=limit` link → hrefs `next=/p/9/feed`, reason "You've used today's 3 free deep checks. Sign in for unlimited." |
| Triggers: top bar, footer, notes (keep/save), /saved note, deep-check limit bar (`data-next=/p/{pid}/feed`, reason limit), /check + /jobs/{id}/fit spent block, fit report offer, job meter box, landing close-band fine print (only that line), first-save OOB invite | One `Sign in` link each (`href="/signin?next=…" data-signin`); per-provider buttons removed | `test_no_connect_signin_links_left`, `test_limit_bar_has_one_sign_in_button`, `test_spent_quota_blocks_and_meter_box_open_the_popup`, `test_fit_report_offer_is_one_sign_in_button`, `test_notes_and_saved_note_...`, `test_first_save_note_...` |
| R2: opens only on a click; no HX-Trigger, no timer/load/scroll/HTMX opener; never rendered `open` | One `showModal()` in the whole of app.js, inside the delegated document click handler | `test_first_save_note_button_opens_the_popup_but_nothing_opens_by_itself`, `test_dialog_js_contract`; Playwright `open` false on load |
| No-JS / direct URL: `GET /signin` (noindex, 303 → /account when signed in); `/account` guest → `/signin?next=/account` | `signin_page` route + `signin.html` | `test_signin_page_without_js`, `test_signed_in_pages_have_no_dialog`, `test_account_page.py::test_guest_gets_the_redirect_to_connect` (updated) |
| Esc closes, backdrop click closes, focus returns to the opener, scroll lock | native Esc; `click` with `e.target === dlg`; `close` → `opener.focus()`; `html:has(.signin-dialog[open]) { overflow: hidden }` | Playwright at 1440 and 390: open after click true, focus on Continue with Google, html overflow `hidden`, Esc → closed + focus on the top-bar Sign in, backdrop click → closed |
| Motion 180 ms fade + 8 px rise, none under reduced motion; 440 px, `--r-lg`, `--shadow-pop`, ≤ 600 px bottom sheet with safe-area padding | v3 signin CSS block | shots below |
| /connect card → "Gmail job alerts": guests get one Sign in (opens popup) + "Gmail alert sync needs a Google sign-in"; signed-in users keep the Gmail connect/sync controls | `connect.html` card rewritten; `renderProviders` no longer hides server buttons (none left), adds "Connect Gmail alerts (read-only)" only for a signed-in user; the "never say Coming soon over working buttons" guard now looks in the dialog | `test_connect_card_is_gmail_job_alerts`, `test_redesign_b4.py` (updated) |

## Tests
- `tests/test_v3_signin.py`: 13 tests, all pass. One bug in the test code was fixed: `_block()` included the marker line, which itself names `htmx.onLoad`.
- Old tests updated on purpose (same intent, new hrefs and labels): `test_redesign_v2_shell.py`, `test_web_pages.py` (top bar, connect copy), `test_returning_users.py` (continue bar, invite), `test_redesign_feed_cards.py` (limit bar), `test_redesign_report.py` (fit offer), `test_redesign_b4.py` (provider buttons now checked in the dialog; "Continue with X"), `test_account_page.py` (guest redirect).
- Full suite and ruff results: see the final commit message / the parent summary.

## Shots (`.superpowers/v3/signin/shots/`, all checked with vision)
- `privacy-dialog-1440.png`, `privacy-dialog-390.png`: dialog open from the top bar (desktop modal, phone bottom sheet).
- `privacy-dialog-limit-1440.png`, `privacy-dialog-limit-390.png`: with the limit reason line. The stray "Sign in" link at the top left of the page is the synthetic probe link the script injected, not product UI.
- `signin-nojs-1440.png`, `signin-nojs-390.png`: /signin with JS disabled.
- `connect-gmail-card-1440.png`: the guest Gmail job alerts card.
- Fixed after the vision review: the close button is now borderless and aligned with the content's top/right inset (it was 12 px off the grid and heavy); Privacy · Terms are on their own line; provider gap 10 px; the empty Gmail list no longer adds a gap.

## Not done / concerns
- The deep-check limit bar was not shot live (the scratch server has no ranked index here); its markup is covered by `test_limit_bar_has_one_sign_in_button`, and the reason line was exercised in the browser with a synthetic trigger.
- `partials/deep_check.html` is shared with lane C: I changed only the inner `trial-auth-buttons` content inside `{% if trial.providers %}`. Lane C must keep that block as it is on this branch when merging.
- Provider icons are centred with their labels, so they are not vertically aligned across the three buttons (vision nit; left as is to match the Google branding's centred label).
- On /signin the top bar's own "Sign in" link still points at /signin (no dialog there, so it reloads the page). Harmless.
