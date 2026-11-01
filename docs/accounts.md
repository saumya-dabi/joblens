# Accounts: sign-in, guest upgrade, Gmail alert sync, token storage, deletion

Code: `joblens/auth/` (api, providers, store, tokens, crypto, gmail, http). Tests: `tests/test_auth.py`,
`tests/test_gmail_sync.py` (fake providers over `httpx.MockTransport`, tmp DBs; no real keys needed).

Guest mode always works. Sign-in is optional and adds three things: data that outlives the 24 h guest window, the
same feed on any device, and Gmail job-alert sync.

## What the operator has to set up

Every absolute URL comes from `PUBLIC_BASE_URL` (DR-003), production `https://getjoblens.vercel.app`. Put each value in the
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
1. console.cloud.google.com, new project "JobLens". APIs & Services, Library: enable **Gmail API**.
2. OAuth consent screen: External, app name JobLens, support email, authorized domain `getjoblens.vercel.app`.
   Scopes: `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile`, `.../auth/gmail.readonly`.
   Publishing status **Testing**; add each tester's Google address under Test users (gmail.readonly is a
   restricted scope; testing mode allows up to 100 test users without Google's security review; refresh tokens
   issued in testing mode expire after 7 days, after which the user clicks "Connect Gmail" again).
3. Credentials, Create credentials, OAuth client ID, type **Web application**.
   Authorized redirect URI: `https://getjoblens.vercel.app/auth/callback/google`.
4. Save the client id and secret as `JOBLENS_GOOGLE_CLIENT_ID` / `JOBLENS_GOOGLE_CLIENT_SECRET`.

### GitHub
1. github.com/settings/developers, OAuth Apps, New OAuth App.
2. Homepage URL `https://getjoblens.vercel.app`; Authorization callback URL
   `https://getjoblens.vercel.app/auth/callback/github`.
3. Generate a client secret; save `JOBLENS_GITHUB_CLIENT_ID` / `JOBLENS_GITHUB_CLIENT_SECRET`.
   Scopes requested: `read:user user:email`.

### LinkedIn
1. linkedin.com/developers/apps, Create app (needs a LinkedIn company page; any page you admin works).
2. Products: add **Sign In with LinkedIn using OpenID Connect** (self-serve).
3. Auth tab: Authorized redirect URL `https://getjoblens.vercel.app/auth/callback/linkedin`.
4. Save `JOBLENS_LINKEDIN_CLIENT_ID` / `JOBLENS_LINKEDIN_CLIENT_SECRET`. Scopes requested: `openid profile email`.
   Identity only: LinkedIn offers no API for job recommendations (DR-001).

Check after a restart: `curl -s localhost:8710/api/auth/providers` shows `"enabled": true` for each configured
provider and `"gmail": true` for Google when `JOBLENS_SECRET_KEY` is set.

## Endpoints

| Route | Does |
|---|---|
| `GET /api/auth/providers` | `{providers: [{id, name, enabled, gmail}], user: null or {id, display_name, email, google_gmail, providers}}` |
| `GET /auth/login/{provider}?next=/path` | 302 to the provider; 404 "coming soon" (HTML, or JSON with `Accept: application/json`) when its keys are absent. `?gmail=1` (Google only) also asks for `gmail.readonly` with `access_type=offline`, `prompt=consent`, `include_granted_scopes=true`; default `next` is then `/connect`. |
| `GET /auth/callback/{provider}` | Checks state, exchanges the code, signs in, upgrades the guest session, 303 to `next` (or to the user's feed, or `/`, when `next` is a profile or fit report page the user can't open; step 4 below). Failures: a friendly 400 page (JSON `{error, detail}` for API clients). |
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
3. User lookup: `identities(provider, subject)` first. Otherwise a **verified** email from Google or LinkedIn links
   to the existing user with that email. GitHub never links by email (it creates its own user; its verified primary
   email is kept only if no other user has it). Otherwise a new `users` row.
4. `next` must be a same-site relative path (`/...`; not `//host`, `/\host`, a scheme, control characters, or over
   512 chars); anything else becomes `/`. After sign-in, a `next` that is a profile or fit report page the user
   can't open (`/p/{id}...`, `/fit/{id}`; e.g. the guest's /demo profile or a report made from it, which stay
   behind at sign-in) becomes the user's feed, or `/` when the user has no profile (`auth.api._landing`).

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

Ownership (DR-020): a guest owns rows by session; a signed-in session owns every profile and fit report of its user,
whichever device made them. `profile.store.owned_where(session_id)` is the predicate (`session_id = <sid>` or
`user_id` = the session's user) used by the profile, feed, rerank, deep-check, fit-report and status routes
(`get_profile_row`, `update_preferences`, `update_profile_fields`, `latest_profile_id`, `report.owns`,
`report.latest_for_job`). So two devices signed in at once both keep the feed, and a re-upload on one device
replaces the user's profile for every device (`insert_profile` deletes all the user's profiles first, through
`drop_owned_profiles`). Another user or a guest gets 404. One profile per user also holds at sign-in: a guest's
upload replaces the user's profile (table above), even when that profile is the demo; a guest's demo never does.

A replaced profile takes its fit reports with it (R12). A report cites lines (`[L4]`) of the resume it was made
with, so when a re-upload on any device, or a guest's upload brought in at sign-in, replaces the profile, the reports
made from it (`resume_source` 'profile', including the /demo profile; `fit_reports.profile_id` is ON DELETE CASCADE)
are deleted, on every device. Reports made with the fictional sample resume (`resume_source` 'sample', no profile)
are tied to no profile and are kept until delete-my-data. Only the job description can be pasted (`/check`); the
resume is the profile or the sample.

Sign-out deletes that session only and detaches its profiles and fit reports (`session_id` NULL); they stay the
user's, so the user's other devices keep them, and the next sign-in on any device reaches them again.

## Gmail alert sync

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

## Dependency

`cryptography>=42` (pyproject.toml and requirements.txt).
