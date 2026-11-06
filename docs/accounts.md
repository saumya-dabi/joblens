# Accounts: sign-in, guest upgrade, Gmail alert sync, token storage, deletion

Code: `joblens/auth/` (api, providers, store, tokens, crypto, gmail, http). Tests: `tests/test_auth.py`,
`tests/test_gmail_sync.py` (fake providers over `httpx.MockTransport`, tmp DBs; no real keys needed).

Guest mode always works. Sign-in is optional and adds three things: data that outlives the 24 h guest window, the
same feed on any device, and a personal forwarding address for job-alert emails.

**Gmail connect is off (DR-029).** `JOBLENS_GMAIL_CONNECT` defaults to off (blank = off). While it is off, nothing
asks Google for `gmail.readonly`:
- `/api/auth/providers` reports `gmail: false`.
- `/auth/login/google?gmail=1` shows the "coming soon" page and never reaches Google.
- Plain Google sign-in (`openid email profile`) is unchanged.

A grant stored before the switch keeps its Sync and Disconnect buttons, and Delete my data still revokes it.
Instead, job alerts arrive at a **forwarding address** (DR-030): a signed-in user turns on a private
`<local_part>@alerts.joblens.club` address on /connect and forwards their alerts to it with one Gmail filter. See
[user-sync.md section 4](user-sync.md#4-forwarding-address).

The "Gmail alert sync" and "Token storage" sections below describe the old flow. It comes back only when
`JOBLENS_GMAIL_CONNECT=1` (the rollback path) and is still tested with the flag on.

## What the operator has to set up

Every absolute URL comes from `PUBLIC_BASE_URL` (DR-003), production `https://joblens.club`. Put each value in the
server environment (the operator's secrets file, copied into the project `.env` by `scripts/sync_env.py`; never paste
keys in chat). On the deployed VM the proxy-sync timer notices a new or changed key within ~2 minutes, copies it
into `.env` and restarts the API ([deploy.md](deploy.md)). A provider switches on once both its id and secret
are set and the API is restarted; until then it shows "coming soon" (`GET /auth/login/{provider}` returns 404).

| Env name | What it is |
|---|---|
| `JOBLENS_SECRET_KEY` | 32+ random characters, e.g. `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`. Signs the OAuth state cookie and encrypts stored Google tokens. Required for Gmail sync. Changing it makes stored Gmail grants unreadable (users reconnect). |
| `JOBLENS_GOOGLE_CLIENT_ID`, `JOBLENS_GOOGLE_CLIENT_SECRET` | Google Cloud OAuth client |
| `JOBLENS_GITHUB_CLIENT_ID`, `JOBLENS_GITHUB_CLIENT_SECRET` | GitHub OAuth app |
| `JOBLENS_LINKEDIN_CLIENT_ID`, `JOBLENS_LINKEDIN_CLIENT_SECRET` | LinkedIn app |

The API reads these from its process environment (or a `.env` file in the working directory), not from
`~/.hermes/.env`: the P7 systemd unit has to pass them in (e.g. `EnvironmentFile=`).

### Google (sign-in + Gmail)
While `JOBLENS_GMAIL_CONNECT` is off (the default, DR-029), sign-in needs only steps 1-4 without the Gmail API and the
`gmail.readonly` scope. The Gmail parts below apply only when the flag is on.

1. console.cloud.google.com, new project "JobLens". APIs & Services, Library: enable **Gmail API**.
2. OAuth consent screen: External, app name JobLens, support email, authorized domain `joblens.club` (DR-025).
   Scopes: `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile`, `.../auth/gmail.readonly`.
   Publishing status **Testing**; add each tester's Google address under Test users (gmail.readonly is a
   restricted scope; testing mode allows up to 100 test users without Google's security review; refresh tokens
   issued in testing mode expire after 7 days, after which the user clicks "Connect Gmail" again).
3. Credentials, Create credentials, OAuth client ID, type **Web application**.
   Authorized redirect URI: `https://joblens.club/auth/callback/google`.
4. Save the client id and secret as `JOBLENS_GOOGLE_CLIENT_ID` / `JOBLENS_GOOGLE_CLIENT_SECRET`.

### GitHub
1. github.com/settings/developers, OAuth Apps, New OAuth App.
2. Homepage URL `https://joblens.club`; Authorization callback URL
   `https://joblens.club/auth/callback/github`.
3. Generate a client secret; save `JOBLENS_GITHUB_CLIENT_ID` / `JOBLENS_GITHUB_CLIENT_SECRET`.
   Scopes requested: `read:user user:email`.

### LinkedIn
1. linkedin.com/developers/apps, Create app (needs a LinkedIn company page; any page you admin works).
2. Products: add **Sign In with LinkedIn using OpenID Connect** (self-serve).
3. Auth tab: Authorized redirect URL `https://joblens.club/auth/callback/linkedin`.
4. Save `JOBLENS_LINKEDIN_CLIENT_ID` / `JOBLENS_LINKEDIN_CLIENT_SECRET`. Scopes requested: `openid profile email`.
   Identity only: LinkedIn offers no API for job recommendations (DR-001).

Check after a restart: `curl -s localhost:8710/api/auth/providers` shows `"enabled": true` for each configured
provider and `"gmail": true` for Google when `JOBLENS_SECRET_KEY` is set.

## Endpoints

| Route | Does |
|---|---|
| `GET /api/auth/providers` | `{providers: [{id, name, enabled, gmail}], user: null or {id, display_name, email, google_gmail, providers}}` |
| `GET /auth/login/{provider}?next=/path` | 302 to the provider; 404 "coming soon" (HTML, or JSON with `Accept: application/json`) when its keys are absent. `?gmail=1` (Google only) also asks for `gmail.readonly` with `access_type=offline`, `prompt=consent`, `include_granted_scopes=true`; default `next` is then `/connect`. `?link=1` starts link mode to attach another sign-in method to the current signed-in user (`link_uid` in state cookie; redirects to `/connect` if guest). |
| `GET /auth/callback/{provider}` | Checks state, exchanges the code, signs in, upgrades the guest session, 303 to `next` (or to the user's feed, or `/`, when `next` is a profile or fit report page the user can't open; step 4 below). In link mode (`?link=1`), links the identity to the signed-in user without minting a new session. Failures: a friendly 400 page (JSON `{error, detail}` for API clients). |
| `POST /auth/unlink/{provider}` | Removes all identities for that provider from the signed-in user (`store.unlink_identity`). Refuses with 409 if it is the user's only sign-in method (`LastIdentity`). Records a tombstone in `identity_unlinks`. Revokes and deletes Google Gmail grant if unlinking Google. Returns 303 to `/account` or JSON `{unlinked, google_revoked, providers}`. |
| `POST /auth/logout?next=/` | Ends a signed-in session (303, or `{signed_out}` JSON). A guest session is left alone. |
| `POST /api/gmail/sync` | 202 `{run_id, poll}`; 401 `{error: "sign_in"}`; 403 `{error: "connect_google"}` without a Gmail grant. |
| `GET /api/gmail/sync/{run_id}` | `{run_id, status: running/ok/error, items_seen, items_new, error, started_at, finished_at}` |
| `POST /api/gmail/disconnect` | Revokes the Google grant (best effort) and deletes it. |
| `DELETE /api/me` | Signed in: deletes the whole account (below). Guest: unchanged guest deletion. |

## How sign-in works

Authorization code flow with PKCE (S256) for all three providers, using httpx with 10 s timeouts
(`joblens/auth/http.py`).

1. `/auth/login/{provider}` makes a random `state` and PKCE verifier and puts them, with the provider, the validated
   `next` and the Gmail flag, in a signed cookie `jl_oauth` (HMAC-SHA256, 10 minutes, HttpOnly, Secure,
   SameSite=Lax, Path=/auth/callback). Without `JOBLENS_SECRET_KEY` the HMAC key is random per process, so sign-in
   still works (a login that spans an API restart has to be retried).
2. The callback rejects a missing, expired, tampered or other-provider cookie, and a `state` that doesn't match
   (constant-time compare), before any provider call. It then exchanges the code with the verifier and reads the
   identity from the userinfo endpoint (Google OIDC userinfo, GitHub `/user` + `/user/emails`, LinkedIn OIDC
   userinfo); no JWT verification is needed because the token came straight from the provider over TLS.
3. User lookup: `identities(provider, subject)` first. If found, logs into that user. If not found, checks
   `identity_unlinks(provider, subject)`: if a tombstone exists and no active identity matches, sign-in is
   refused with HTTP 409 (`store.UnlinkedIdentity`, "This {provider} account was removed"). This prevents an
   unlinked provider from silently re-linking via email (RA4-I1, DR-021). Otherwise a **verified** email from
   Google or LinkedIn links to the existing user with that email (`EMAIL_LINKING`). GitHub never links by
   email (it creates its own user; its verified primary email is kept only if no other user has it). Otherwise a
   new `users` row.
4. `next` must be a same-site relative path (`/...`; not `//host`, `/\host`, a scheme, control characters, or over
   512 chars); anything else becomes `/`. After sign-in, a `next` that is a profile or fit report page the user
   can't open (`/p/{id}...`, `/fit/{id}`; e.g. the guest's /demo profile or a report made from it, which stay
   behind at sign-in) becomes the user's feed, or `/` when the user has no profile (`auth.api._landing`).

## Account linking and unlinking (DR-021)

A user can connect multiple identity providers (Google, GitHub, LinkedIn) to a single JobLens account.

### Link mode (`GET /auth/login/{provider}?link=1`)
Only an authenticated user can link a provider (a guest request is redirected to `/connect`).
1. `/auth/login/{provider}?link=1` records the signed-in user's ID (`link_uid`) inside the signed state cookie `jl_oauth`. Link mode never requests the `gmail.readonly` scope (RA4-X): Gmail sync is configured independently.
2. On callback, `_finish_link` calls `store.link_identity(conn, uid, ident)`.
   - If the identity belongs to a different user, the link is refused with HTTP 409 (`store.IdentityTaken`).
   - If already linked to the current user, it returns `"already"` (idempotent no-op).
   - If the provider identity had a tombstone in `identity_unlinks`, linking deletes the tombstone.
   - The current session is preserved: no new session ID is generated, no session cookie is changed, and no guest data migration is triggered.

### Unlink mode (`POST /auth/unlink/{provider}`)
A signed-in user can remove a provider from their account:
1. `store.unlink_identity(conn, uid, provider)` removes all identity rows for that provider associated with the user.
2. **Last identity protection**: A user cannot remove their only remaining sign-in method. If the user has only one provider identity left, the operation is refused with HTTP 409 (`store.LastIdentity`).
3. **Google revocation**: If the unlinked provider is Google, any stored offline grant (`oauth_grants`) is removed and its refresh token is revoked at `oauth2.googleapis.com/revoke` (best effort).
4. **Tombstoning (`identity_unlinks`, migration 0014)**: Because Google and LinkedIn support automatic account association via verified email (`EMAIL_LINKING`), merely deleting an identity would allow a user who signs in later with that unlinked provider to silently re-link to the same account. `store.unlink_identity` writes a tombstone `(provider, subject, user_id, unlinked_at)` to `identity_unlinks`.
   - Direct sign-in attempts using that `(provider, subject)` are refused with HTTP 409 (`store.UnlinkedIdentity`).
   - The tombstone is cleared only when the user explicitly re-links the provider via `?link=1` while signed in.
   - Account deletion (`DELETE /api/me`) cascades to remove all associated tombstones.

## Sessions and the guest upgrade

A sign-in always mints a new session (no session fixation): `sessions.user_id` set, 30-day expiry, the same
`jl_sid` cookie (HttpOnly, Secure, SameSite=Lax) with a 30-day Max-Age. If the browser had a live guest session, its
data moves to the user in the same transaction, then the guest session is deleted:

| Data | After sign-in |
|---|---|
| profiles | `user_id` = user, `session_id` = the new session. If the guest uploaded a resume, that upload is the newest, so it replaces the user's existing profile as a re-upload would (`profile.store.drop_owned_profiles`): the old profile goes, with its cache rows and the fit reports made from it. A guest without an upload leaves the user's profile alone. The /demo profile (the fictional sample, `web.demo.is_demo_profile`) is not an upload and never the user's data (R11b): it replaces nothing, isn't moved, and goes with the guest session. A new user whose guest session only held the demo has no profile after sign-in. |
| fit_reports | `user_id` = user, `session_id` = the new session (moved before the guest session is deleted), except the reports made from the /demo profile, which go with it |
| saved_jobs | `user_id` = user, `session_id` NULL (duplicates of the user's own saves are dropped) |
| guest-private jobs | `owner_user_id` = user, `owner_session_id` NULL, fingerprint `...:s<sid>` becomes `...:u<uid>`; a copy of a private job the user already has is merged into it (links and saves repointed) |
| user_jobs, sync_runs, pairing_tokens | `user_id` = user, `session_id` NULL |

Signed-in data is never touched by the 24 h guest purge (it only deletes `user_id IS NULL` rows), nor by the 7-day
fit-report purge (`match.jdfit.report.purge_old` deletes guest reports only). A profile uploaded while signed in
gets `user_id` from its session (`profile.store.insert_profile`); so does a fit report (`report.create(user_id=...)`).

### Multi-device ownership (DR-020)

A guest owns rows by session (`session_id`). A signed-in session owns every profile, fit report, saved job, and user job
of its user (`user_id`), regardless of which device or browser session created them.
- **Ownership predicate**: `profile.store.owned_where(session_id)` is the SQL predicate (`session_id = <sid> OR user_id = <session.user_id>`) used across profile, feed, rerank, deep-check, fit-report, and status routes (`get_profile_row`, `update_preferences`, `update_profile_fields`, `latest_profile_id`, `report.owns`, `report.latest_for_job`).
- **Concurrent devices**: Two or more devices signed in at once share the same user account, profile, saves, and feed.
- **Single active profile**: A user account holds at most one active resume profile. Uploading a resume on any device replaces the user's profile across all devices (`insert_profile` deletes all the user's profiles first, through `drop_owned_profiles`).
- **Cascade on replacement (R12)**: A replaced profile takes its fit reports with it. A report cites lines (`[L4]`) of the resume it was made with, so when a re-upload on any device (or a guest upload brought in at sign-in) replaces the profile, reports made from it (`resume_source = 'profile'`; `fit_reports.profile_id` is `ON DELETE CASCADE`) are deleted on every device. Reports made with the fictional sample resume (`resume_source = 'sample'`) are tied to no profile and are kept until delete-my-data.
- **Sign-out isolation**: `POST /auth/logout` deletes that specific session row only and detaches its profiles and fit reports (`session_id = NULL`); they remain the user's (`user_id` intact), so other devices keep them, and subsequent sign-ins on any device regain full access.

### Sliding 30-day sessions and touch cadence

Signed-in user sessions slide forward with user activity so active users stay logged in without abrupt expiration:
- **Initial TTL**: Signed-in sessions start with a 30-day expiration window (`USER_TTL = timedelta(days=30)`).
- **Sliding renewal**: The ASGI middleware `SessionTouch` (`joblens.main`) inspects incoming authenticated requests. If a signed-in session has less than 15 days remaining (`RENEW_BELOW = timedelta(days=15)`), `store.touch()` resets `sessions.expires_at` to 30 days from now (`now + USER_TTL`), and the response re-sets the `jl_sid` cookie with a fresh 30-day Max-Age.
- **Cache-control safety**: To prevent session cookie leakage through intermediate shared caches (such as CDNs or reverse proxies caching public assets), `SessionTouch` only re-sets the cookie when `Cache-Control` is absent, or contains `no-store` or `private`. Publicly cacheable responses (`/static/*`, favicons, manifest) never renew cookies.
- **In-process throttling**: `TouchThrottle` enforces an in-memory rate limit: a session is touched in SQLite at most once per 60 seconds (`TOUCH_EVERY_S = 60.0`). Bounded to 10,000 active entries with LRU eviction (`TOUCH_THROTTLE_MAX`).
- **Non-blocking connection**: `touch_session()` runs in a worker thread (`run_in_threadpool`) on a dedicated SQLite connection with a short 250 ms busy timeout (`TOUCH_BUSY_TIMEOUT_MS`). Lock or busy contention skips the touch gracefully with a debug log rather than blocking request handling.
- **Visit tracking**: `users.last_seen_at` is updated at most once per hour (`SEEN_EVERY = timedelta(hours=1)`). When the gap since `last_seen_at` exceeds 6 hours (`NEW_VISIT_AFTER = timedelta(hours=6)`), the previous timestamp is rotated into `users.prev_seen_at` to distinguish separate visits (for "new since your last visit").
- **Guest sessions**: Guest sessions retain a fixed 24-hour lifetime (DR-008) and never slide. Expired sessions are deleted by the purge timer and cannot be revived.

## Gmail alert sync

Off unless `JOBLENS_GMAIL_CONNECT=1` (DR-029). New users get the forwarding address instead (DR-030).

`POST /api/gmail/sync` queues a background run (thread pool of 2, one run per user at a time) and returns 202 at
once; the browser polls the run. The run:
1. gets an access token (`joblens.auth.tokens.get_google_access_token(conn, user_id)`; refreshes it when it
   expires within 60 s; a refresh Google rejects with `invalid_grant` deletes the grant, so the user reconnects),
2. lists up to 100 messages for `newer_than:30d (from:jobalerts-noreply@linkedin.com OR from:jobs-noreply@linkedin.com
   OR from:naukri.com OR from:indeed.com OR from:glassdoor.com OR from:wellfound.com OR from:angel.co OR
   from:instahyre.com OR from:foundit.in OR from:iimjobs.com OR from:hirist.tech OR from:hirist.com OR
   from:cutshort.io)` (`joblens.auth.gmail.QUERY`),
3. skips message ids that already produced jobs for this user (`user_jobs.external_ref`),
4. fetches each other message (`format=raw`), parses it in memory with
   `joblens.alerts.parse.parse_alert_email`, and adds each job with
   `userjobs.add_user_job(via='gmail', platform, external_ref=<message id>)` (it links to an open public job with the
   same canonical URL, or becomes the user's private job),
5. records `sync_runs`: `items_seen` = job cards parsed, `items_new` = jobs newly added to the user's list.
   A run stops fetching after 240 s; the next sync picks up the rest.

Email bodies are never stored or logged; only message ids are kept (in `user_jobs`).

## Token storage

Only a Google grant that includes `gmail.readonly` is stored (plain sign-in tokens are dropped after reading the
userinfo), and only when `JOBLENS_SECRET_KEY` (32+ chars) is set. `oauth_grants.refresh_token_enc` and
`access_token_enc` are Fernet tokens (AES-128-CBC + HMAC-SHA256, `cryptography` package) with a key derived by
HKDF-SHA256 from `JOBLENS_SECRET_KEY`. Nothing secret is logged.

## Delete my data

`DELETE /api/me` with a signed-in session: revokes the Google grant at `oauth2.googleapis.com/revoke` (best effort,
10 s), then deletes the user's fit reports, profiles (with resume text and their LLM/rerank cache rows), saved jobs,
private jobs, user_jobs, paired browsers (pairing tokens), sync_runs, oauth_grants, sessions, identities and the
`users` row. The P6 rows are deleted explicitly by `profile.store.delete_p6_data` (links first, so the counts are
exact) rather than left to the FK cascades. Guests get the same P6 deletion from `profile.store.delete_session_data`.
The response counts `user_jobs` (jobs brought in), `private_jobs`, `paired_browsers` (unrevoked extension tokens;
pending codes are deleted but not counted) and `sync_runs`; `/delete` shows these counts before and after.
Public jobs are untouched. Another account used in the same browser is not affected.

Delete my data also removes the user's `alert_inboxes` rows (DR-030), the live address and any turned-off ones, and the
response counts them as `alert_inboxes`. Mail sent to those addresses afterwards is deleted unread. The /delete
confirm page names the live address without a count, and the result page shows the number of rows removed.

## Dependency

`cryptography>=42` (pyproject.toml and requirements.txt).
