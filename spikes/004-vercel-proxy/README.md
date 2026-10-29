# Spike 004 — Vercel external rewrite → Cloudflare quick tunnel → FastAPI (DR-002)

**Question:** can `https://getjoblens.vercel.app` act as the stable public URL for the FastAPI app on the VM
by using a `vercel.json` external rewrite to a Cloudflare quick tunnel (`*.trycloudflare.com`), without
breaking cookies, redirects, uploads and OAuth callbacks?

Run date: 2026-10-29 17:19–17:28 UTC. Every number below comes from requests made in this run
(`results.json`, `curl_run.txt`, `slow.log`, `redeploy_api.out`, `deploy_*.out`).
The VM and the Vercel edge that served us are both in Mumbai (`x-vercel-id: bom1::…`).

## Setup (reproduce)

```bash
cd spikes/004-vercel-proxy
# 1. origin app (port 8711) + quick tunnel
PUBLIC_BASE_URL=https://getjoblens.vercel.app ../../.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8711 &
/usr/local/bin/cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8711 > tunnel.log 2>&1 &
grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' tunnel.log | head -1 > tunnel_url.txt
# 2. vercel-site/vercel.json (only file deployed; NO index.html, static files win over rewrites)
#    {"rewrites":[{"source":"/(.*)","destination":"https://<tunnel>/$1"}]}
#    vercel-site/.vercel/project.json = copy of deploy/vercel/.vercel/project.json (gitignored)
cd vercel-site && VERCEL_CLI_USE_NATIVE_BINARY=0 npx -y vercel@latest deploy --yes --prod --scope saumyadabi-projects
#    ...or without the CLI:  ../../.venv/bin/python redeploy_api.py https://<tunnel> --prod
# 3. tests
cd .. && ../../.venv/bin/python test_proxy.py            # all sections -> results.json
# 4. restore placeholder
cd ../../deploy/vercel && VERCEL_CLI_USE_NATIVE_BINARY=0 npx -y vercel@latest deploy --yes --prod --scope saumyadabi-projects
```

The query string is passed through automatically with `/(.*)` → `https://<tunnel>/$1`; no `?$query` is needed
(verified: `q=a%20b%26c&x=1` arrives byte-identical).

Files: `app.py` (test origin), `test_proxy.py` (httpx harness), `redeploy_api.py` (REST API redeploy),
`vercel-site/vercel.json`, `results.json` (raw results), `curl_run.txt` (curl cookie-jar run).

## Results

| # | Test | Result | Evidence |
|---|------|--------|----------|
| 1 | Preview deployment reachable | ❌ protected | preview URL → `302` to Vercel login (`deploymentProtection: vercel_authentication`); tests ran on `--prod` |
| 2 | Query string passthrough | ✅ | origin saw `query=q=a%20b%26c&x=1`, params `{q:"a b&c",x:"1"}` |
| 3 | Host seen by origin | ⚠️ tunnel host | `Host: <random>.trycloudflare.com`; `Forwarded: for=<client>;host=<tunnel>;proto=https` |
| 4 | Public host available | ✅ | `X-Forwarded-Host: getjoblens.vercel.app`, `X-Forwarded-Proto: https` |
| 5 | Client IP | ⚠️ needs config | `X-Forwarded-For: <client>,<vercel-egress 13.232.x>`; uvicorn `request.client.host` = Vercel egress IP. Real client in `X-Vercel-Forwarded-For` / `X-Vercel-Proxied-For` (and first XFF hop); `CF-Connecting-IP` is Vercel's egress. No `X-Real-IP`. Vercel also adds `x-vercel-proxy-signature` (redacted) |
| 6 | Custom request headers | ✅ | `X-Test: hi` reached origin |
| 7 | Two `Set-Cookie` headers | ✅ both kept, attrs intact | `sid=<v>; HttpOnly; Path=/; SameSite=lax; Secure` and `pref=<v>; Max-Age=3600; …` (httpx and curl) |
| 8 | Cookies sent back | ✅ | `/read-cookie` → `sid`, `pref` (+ `session`); cookie domain = `getjoblens.vercel.app` |
| 9 | No CDN caching of dynamic GETs | ✅ | `x-vercel-cache: MISS` twice for same URL; `sid` differs between two `/set-cookie` calls. Vercel adds `cache-control: public, max-age=0, must-revalidate` when origin sends none |
| 10 | Relative 302 | ✅ | `location: /echo?from=redirect` passed unchanged → followed to `https://getjoblens.vercel.app/echo?from=redirect` |
| 11 | Absolute 302 (PUBLIC_BASE_URL) | ✅ | `location: https://getjoblens.vercel.app/echo?from=redirect-abs` → 200 |
| 12 | Framework-generated absolute redirect | ❌ leaks tunnel | `GET /echo/` → `307 location: https://<tunnel>.trycloudflare.com/echo` (Starlette `redirect_slashes` uses `Host`) |
| 13 | POST bodies (form, JSON) | ✅ | form `a=1&b=x+y` (9 B), JSON `{"k":[1,2]}` (11 B) arrived intact |
| 14 | Uploads 1 / 4.4 / 4.5 / 5 / 6 / 10 MB (httpx multipart) | ✅ all, sha256 match | 1.6 s / 2.0 / 1.8 / 2.3 / 2.7 / 3.5 s |
| 15 | Uploads 20 / 50 / 99 / 101 / 120 MB (curl `-F`) | ✅ all, sha256 match | 7.8 / 19.0 / 36.2 / 37.0 / 43.2 s. **No 4.5 MB limit for external rewrites**; stopped probing at 120 MB |
| 16 | Fake OAuth round trip (state cookie) | ✅ | `/auth/start` 302 → `/fake-idp/authorize` 302 → `https://getjoblens.vercel.app/auth/callback/fake?code=abc&state=…` 302 → `/me` 200 `{"logged_in":true}`; state cookie deleted, `session` set (httpx and `curl -L -c -b`, 3 redirects) |
| 17 | Forged state (no cookie) | ✅ rejected | callback → 400 |
| 18 | SSE / streaming (small events, 1 s apart) | ❌ buffered | all 5 events arrive together at ~5 s via Vercel **and directly via the tunnel** (both `quic` and `--protocol http2`); local origin streams correctly. Chunks ≥64 KB flush roughly on time ⇒ ~64 KB buffer in the trycloudflare path, not Vercel |
| 19 | Slow response 20 / 35 / 65 s | ✅ | 200 after 20.8 / 36.1 / 65.8 s |
| 20 | Slow response 125 s | ❌ via Vercel | `502 x-vercel-error: ROUTER_EXTERNAL_TARGET_ERROR` at **120.1 s**; same request direct to tunnel → 200 at 125.7 s |
| 21 | 404 / 405 passthrough | ✅ | `/does-not-exist` 404; PUT/DELETE/PATCH `/echo` → origin's 405 |
| 22 | Direct-to-tunnel upload with CORS (fallback) | ✅ | preflight 200, `ACAO: https://getjoblens.vercel.app`, `ACAC: true`; 6 MB POST 200, sha ok (not needed — see #14/15) |
| 23 | Redeploy via CLI | ✅ | preview 5.8 s, prod 4.6 s, placeholder restore 2.7 s (wall clock incl. `npx` start) |
| 24 | Redeploy via REST API (no CLI) | ✅ | `POST /v13/deployments` with inline `vercel.json`, `target=production`: created 0.7 s, READY 3.7 s, **production serving the new tunnel 5.8 s** after start |
| 25 | New tunnel hostname DNS | ⚠️ | VM resolver cached NXDOMAIN for the 2nd tunnel host when queried right after start (`Could not resolve host`); worked via DoH 1.1.1.1 and via Vercel. Wait for `Registered tunnel connection` before probing |
| 26 | Production restored | ✅ | `https://getjoblens.vercel.app/` → 200, `<title>JobLens: every job board, one lens</title>`; `/echo` → 404 |

### Latency (10 sequential keep-alive GETs of `/read-cookie`, VM in Mumbai, edge `bom1`)

| Path | median | min | max | median, new TLS conn (n=3) |
|------|-------:|----:|----:|---------------------------:|
| local 127.0.0.1:8711 | 1.0 ms | 0.9 | 1.1 | 7.6 ms |
| direct tunnel | 26.4 ms | 16.9 | 58.1 | 41.0 ms |
| via Vercel → tunnel | 46.9 ms | 27.9 | 327.1 | 85.5 ms |

Vercel adds ~20 ms median (one outlier 327 ms). Client is the VM itself, so absolute numbers are best-case for an Indian user.

### Body-size limit
None found up to **120 MB** through the external rewrite (the 4.5 MB limit applies to Vercel Functions, not
to rewrites to external origins). The tunnel itself also took 20 MB directly. Practical limits are
upload time (~2.8 MB/s from the VM) and the **120 s** proxy timeout.

## Verdict on DR-002: **PROCEED WITH CHANGES**

Cookies, both redirect styles, POST bodies, large uploads and the full OAuth state-cookie round trip
work through `getjoblens.vercel.app`. Changes needed: host/IP handling, no reliance on streaming,
<120 s requests, and an automated redeploy on tunnel-URL change.

### Design requirements for P6/P7

1. **Public URL:** never build URLs from `Host` (it's the trycloudflare host). Use a configured
   `PUBLIC_BASE_URL=https://getjoblens.vercel.app` for OAuth `redirect_uri`, emails, absolute links; or a
   middleware that rewrites `scope["server"]/headers["host"]` from `X-Forwarded-Host` **only** when it is
   `getjoblens.vercel.app`. Set `redirect_slashes=False` (or ensure all redirects are relative) — test #12
   shows Starlette leaks the tunnel URL otherwise.
2. **Client IP:** take it from `X-Vercel-Forwarded-For` (not `CF-Connecting-IP`), not `request.client.host`
   (uvicorn's default proxy-headers trust of 127.0.0.1/cloudflared yields Vercel's egress IP).
   Optionally reject requests lacking `x-vercel-id` to keep people off the raw tunnel URL (tunnel URL is
   public; `x-vercel-proxy-signature` exists but is undocumented — don't depend on it).
3. **Cookies:** host-only (no `Domain=`), `Secure; HttpOnly; SameSite=Lax; Path=/`. Lax is sufficient for
   the OAuth return (top-level GET). Short-lived `oauth_state` cookie, deleted on callback. Use relative
   `Location` for in-app redirects; IdP `redirect_uri` = `https://getjoblens.vercel.app/auth/callback/{provider}`.
4. **Caching:** send `Cache-Control: no-store` (or `private`) on all dynamic/authenticated responses —
   Vercel's CDN honours origin `Cache-Control` for external rewrites; today it's MISS only because the
   app sends nothing.
5. **Uploads:** upload through the proxy (same origin, cookies, no CORS) — tested to 120 MB. Still cap
   CV/doc uploads in-app (e.g. 10 MB) and extract text server-side. No need for direct-to-tunnel CORS
   uploads or client-side compression.
6. **Long work / progress:** keep every request < 120 s (Vercel returns 502 `ROUTER_EXTERNAL_TARGET_ERROR`
   at 120 s). Run scraping/LLM jobs as background tasks and **poll** a status endpoint (every 1–2 s).
   Do not use SSE/streaming for live progress over the quick tunnel (buffered ~64 KB); if streaming
   becomes essential, move to a named Cloudflare tunnel and re-test.
7. **Tunnel URL changes (cloudflared restart):** a supervisor reads the new URL from the cloudflared log,
   waits for `Registered tunnel connection`, then calls the Vercel REST API (`redeploy_api.py` pattern:
   `POST /v13/deployments?teamId=…` with inline `vercel.json`, `target: production`) — ~6 s to switch,
   no Node/npx needed. Token: dedicated `VERCEL_TOKEN` scoped to the team in the app's env (the CLI
   token in `~/.local/share/com.vercel.cli/auth.json` works but expires/refreshes). Expect a few seconds
   of 502s during a switch; health-check `/healthz` through Vercel afterwards.
8. **Deploy layout:** the Vercel project contains only `vercel.json` — any static file at a path would
   shadow the rewrite. The placeholder `index.html` must be removed when P6/P7 switches production over.
9. **Preview deployments** are behind Vercel Authentication (302 to login) — test on prod or disable
   protection for previews if ever needed.

## Cleanup done
- uvicorn and both cloudflared processes started by this spike killed; port 8711 free; no `cloudflared` running.
- Production restored from `deploy/vercel` (`dpl_bqiWSjFEwVSwVitqaCdatu2tjr6i`): `/` 200 with placeholder.
- `.vercel/`, `*.log` gitignored; test data deleted. Tunnel URLs in `tunnel*_url.txt` are dead.
