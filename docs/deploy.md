# Deploy (P7): systemd + Cloudflare quick tunnel + Vercel rewrite

The app runs on this VM (Oracle free tier, arm64) and is public at **https://joblens.club** for $0 (DR-002).

```
browser ──HTTPS──> Vercel edge (project `joblens`, domain joblens.club; www, joblens.club, joblens-azure 308 to it)
                    │  vercel.json: {"rewrites":[{"source":"/(.*)","destination":"https://<tunnel>/$1"}],
                    │                "headers":[X-Robots-Tag rules, see below]}   (joblens.ops.vercel.vercel_json)
                    ▼
               Cloudflare quick tunnel  https://<random>.trycloudflare.com   (joblens-tunnel.service)
                    │
                    ▼
               uvicorn joblens.main:create_app  127.0.0.1:8710, 1 worker      (joblens-api.service)
                    │
                    ▼
               SQLite data/joblens.db (WAL) + data/vectors   <── ingest/embed timers (P2/P3)
```

- The Vercel production deployment contains **only `vercel.json`**. A static file at any path (e.g. the old
  placeholder `deploy/vercel/index.html`) would shadow the rewrite. Preview deployments sit behind Vercel
  Authentication, so every deploy targets production.
- The repo-root `vercel.json` only sets `"git": {"deploymentEnabled": false}`. The project is linked to the GitHub
  repo, and before this file every push to `main` created a production deployment of the repo tree (no rewrite), which
  took the alias and served Vercel `NOT_FOUND` on every path until proxy-sync's `public_unhealthy` redeploy about
  2 minutes later (seen 31 Oct 16:37Z). The API rewrite deploys upload their own inline `vercel.json` and ignore it.
- The origin sees `Host: <tunnel>.trycloudflare.com`; the app builds every absolute URL from `PUBLIC_BASE_URL`,
  sets `redirect_slashes=False`, sends `Cache-Control: no-store`, and takes the client IP from
  `X-Vercel-Forwarded-For` (DR-002/DR-003, spike S4).
- A quick tunnel gets a new random URL on every cloudflared start. `joblens-proxy-sync.timer` notices the new URL in
  `logs/tunnel.log` and redeploys the Vercel project through the REST API (`POST /v13/deployments`, inline
  `vercel.json`, `target: production`). Only a changed URL, a changed generated `vercel.json` (sha256 compared
  with `config_sha` in the state file) or a broken public URL (see below) triggers a deploy. So a change to
  `joblens/ops/vercel.py:vercel_json()` goes live through the timer (or `sudo systemctl start
  joblens-proxy-sync`) without a manual deploy.
- **X-Robots-Tag**: the quick tunnel adds `x-robots-tag: none` (twice) to every response, and Vercel's external
  rewrite passes it through, so nothing was indexable (Lighthouse `is-crawlable`, SEO 66). The generated
  `vercel.json` has `headers` rules, which *replace* the upstream header (measured 30 Oct 2026 on a throwaway
  Vercel project, then live): `X-Robots-Tag: all` on the public pages (`PUBLIC_PATHS` in `joblens/ops/vercel.py`:
  `/`, `/start`, `/connect`, `/privacy`, `/terms`, `/robots.txt`, `/sitemap.xml`; a test keeps it a superset of
  the sitemap) and `noindex` on every other path (feeds, `/p/`, `/saved`, `/tracker`, `/api/`, `/demo`, ...). The
  private pages also keep their `<meta name="robots" content="noindex">` and the robots.txt disallows. Check:
  `curl -s -D - -o /dev/null https://joblens.club/ | grep -i robots` -> one `x-robots-tag: all`. The raw
  `*.trycloudflare.com` URL still sends `none`, which is what we want for the bypass host.

## Units and timers

Unit files live in `deploy/systemd/`; installed copies in `/etc/systemd/system/`. All run as `opc`, wrap code
under /home in `/bin/bash -c 'exec ...'` (SELinux enforcing), and have a MemoryMax.

| Unit | Kind / schedule | What it does | Limits |
|---|---|---|---|
| `joblens-api.service` | simple, enabled | uvicorn factory on 127.0.0.1:8710, `--workers 1`, proxy headers trusted only from 127.0.0.1 | `Restart=always`, `RestartSec=3`, `MemoryHigh=2560M`, `MemoryMax=3G`, `MemorySwapMax=256M`, `CPUWeight=1000`, Nice 0. Idle RSS is ~1.15G and a cold rank adds 150-400M: the old 1300M MemoryHigh throttled the whole process (QA-05) |
| `joblens-tunnel.service` | simple, enabled | `cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8710`, output appended to `logs/tunnel.log` | `Restart=always`, `RestartSec=5`, `MemoryMax=300M` |
| `joblens-proxy-sync.service` / `.timer` | oneshot, every 2 min (`OnUnitActiveSec=2min`) | `python -m joblens.ops.proxy_sync`: env key check (above) -> newest tunnel URL -> wait for `Registered tunnel connection` -> direct `/healthz` -> redeploy Vercel if the URL or the generated `vercel.json` changed -> poll public `/healthz`; also rotates the logs below | `MemoryMax=200M` |
| `joblens-uptime.service` / `.timer` | oneshot, every 5 min | `python -m joblens.ops.uptime`: public + local `/healthz`; 3 public failures in a row while local is ok -> restart `joblens-tunnel`; 3 local failures in a row -> restart `joblens-api` (15 min cooldown per unit) | `MemoryMax=200M` |
| `joblens-purge.service` / `.timer` | oneshot, hourly | `joblens purge`: guest sessions, profiles, saved jobs and their LLM/rerank caches older than 24 h (DR-008). The API also purges opportunistically on upload. | `MemoryMax=300M`, Nice 10, `CPUWeight=20`, idle I/O |
| `joblens-ingest@{feeds,ats,workday}`, `joblens-embed` | P2/P3 timers | ingestion and embeddings (`deploy/systemd/README.md`) | `MemoryMax=2G`, Nice 10, `CPUWeight=20` (vs the API's 1000; Nice alone does not cross cgroups), idle I/O |

Supporting pieces:
- **Env**: `.env` in the project root (0600, gitignored), written by `scripts/sync_env.py`: `PUBLIC_BASE_URL`, a
  generated `JOBLENS_SECRET_KEY` (created once, never rotated: rotating it makes stored Gmail grants unreadable),
  and, when present in `~/.hermes/.env`, the OAuth client ids/secrets, source API keys, LLM keys and an optional
  `VERCEL_TOKEN`. It prints key names only. The same sync (`joblens/ops/envsync.py`) runs in every proxy-sync
  pass in check mode: when a managed key in `~/.hermes/.env` is new or changed (compared by sha256, never logged),
  it rewrites `.env`, restarts `joblens-api` and logs `{"event":"env_synced","keys":[names],"restart":{...}}`.
  So a key added to `~/.hermes/.env` reaches the service within ~2 minutes without a manual step; a failed restart
  is retried on the next runs (5 attempts). A key deleted from `~/.hermes/.env` stays in `.env` until removed by
  hand. `python -m joblens.ops.proxy_sync --dry-run` prints `would_sync_env` with the key names instead.
- **No `EnvironmentFile=`**: under enforcing SELinux, PID 1 may not read `user_home_t` files ("Failed to load
  environment files: Permission denied"). The units start `python -m joblens.ops.envexec .env -- <command>`, which
  parses (never executes) the file into the environment and execs the command; the unit's `Environment=` wins.
- **Log rotation**: logrotate runs as `logrotate_t`, which may not write under /home, so proxy-sync rotates
  `logs/tunnel.log`, `logs/proxy-sync.jsonl` and `logs/uptime.jsonl` itself every run (copytruncate at 10 MB, 3
  generations: `.1`..`.3`). The URL reader also looks in `tunnel.log.1`. Everything else goes to journald.
- **Restarts from the uptime check and the env sync**: `/etc/polkit-1/rules.d/50-joblens.rules` (from
  `deploy/polkit/`) lets `opc` start/restart only `joblens-api.service` and `joblens-tunnel.service`; nothing else
  (`systemctl restart joblens-api` as opc without sudo returned 0 on 30 Oct 2026).
- **Vercel token**: `VERCEL_TOKEN` from `.env` if set, else the CLI login in `~/.local/share/com.vercel.cli/auth.json`.
  The CLI access token lives 8 h; `joblens.ops.vercel` refreshes it with the stored refresh token (Vercel's OAuth
  token endpoint, the CLI's public client id) and writes the rotated tokens back atomically (0600), so the CLI keeps
  working too.
- **State**: `.cache/ops/proxy-sync.json` (deployed URL, deployment id, time, `config_sha` of the deployed
  `vercel.json`), `.cache/ops/env-sync.json` (last
  synced key names, pending restart) and `.cache/ops/uptime.json` (failure streaks, last restarts). All gitignored
  and tiny; none holds a key value.

## Install / reinstall

```bash
cd ~/projects/joblens
python3 scripts/sync_env.py                                   # .env (0600); names only on stdout
touch logs/tunnel.log
sudo cp deploy/systemd/joblens-{api,tunnel,proxy-sync,uptime,purge}.service \
        deploy/systemd/joblens-{proxy-sync,uptime,purge}.timer /etc/systemd/system/
sudo cp deploy/polkit/50-joblens.rules /etc/polkit-1/rules.d/
sudo restorecon /etc/systemd/system/joblens-* /etc/polkit-1/rules.d/50-joblens.rules
sudo systemctl daemon-reload
sudo systemctl enable --now joblens-api joblens-tunnel
sudo systemctl enable --now joblens-proxy-sync.timer joblens-uptime.timer joblens-purge.timer
```

## Operate

```bash
systemctl status joblens-api joblens-tunnel --no-pager
systemctl list-timers 'joblens-*' --no-pager
curl -s https://joblens.club/healthz          # {"status":"ok","schema":8,...}
curl -s localhost:8710/healthz

journalctl -u joblens-api -f                           # JSON request logs
journalctl -u joblens-proxy-sync -u joblens-uptime -n 50 -o cat
tail -n 20 logs/proxy-sync.jsonl logs/uptime.jsonl     # same JSON lines, survive journal vacuum
grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' logs/tunnel.log | tail -1   # current tunnel
cat .cache/ops/proxy-sync.json                         # last deployed tunnel + deployment id

sudo systemctl restart joblens-api                     # code change; public URL back in ~2 s
sudo systemctl restart joblens-tunnel                  # new URL; public back within one proxy-sync run (<= ~2.5 min)
sudo systemctl start joblens-proxy-sync                # sync now instead of waiting for the timer
.venv/bin/python -m joblens.ops.proxy_sync --dry-run   # what would it do?
.venv/bin/python -m joblens.ops.proxy_sync --force     # redeploy the rewrite by hand (same tunnel)
```

Redeploy without the helper (last resort; prefer `--force` above): put the output of
`.venv/bin/python -c 'import json; from joblens.ops.vercel import vercel_json; print(json.dumps(vercel_json("https://<tunnel>")))'`
as `vercel.json` in an empty directory with a copy of `deploy/vercel/.vercel/` and run
`VERCEL_CLI_USE_NATIVE_BINARY=0 npx -y vercel@latest deploy --yes --prod --scope saumyadabi-projects`.
`spikes/004-vercel-proxy/redeploy_api.py` deploys the bare rewrite without the X-Robots-Tag rules (site
non-indexable again, and proxy-sync will not notice because its `config_sha` is unchanged; follow it with `--force`).
**Do not deploy `deploy/vercel/` itself**: it still holds the pre-launch placeholder `index.html`, which would take
the site offline (proxy-sync repairs that drift within ~10 minutes, see below).

### Funnel report

A read-only report over the API's own request and app log lines; it collects nothing new.

```bash
journalctl -u joblens-api -o cat --since 2026-11-01 \
  | .venv/bin/python -m joblens.ops.funnel --since 2026-11-01 --exclude-ip <your IP>   # add --json for JSON
```

One row per UTC day: distinct client IPs per step (landing, /check, sample feed, demo, upload page, resume
uploaded, feed viewed, JD check submitted, sign-in started/completed, save), then counts from app lines (deep checks
auto-started, deep checks that used AI, fit reports finished). One line per ISO week: "Activated (approx.)" =
profiles with an AI deep check + fit reports finished. Local IPs (`127.*`), static files and probes are never
counted. IPs are approximate people: a shared office IP counts once, a phone that changes networks counts twice.
journald keeps only what its vacuum settings allow, so older days may be missing.

## Failure modes and recovery

| What happens | Effect | Recovery |
|---|---|---|
| API crashes / OOM-killed at 1.5G | 502 from the tunnel | `Restart=always` after 3 s; a hang (3 failed local checks) is restarted by the uptime check |
| cloudflared exits | public 530/502 | `Restart=always` after 5 s with a **new URL**; proxy-sync deploys it on its next run (measured 31 s and 125 s; worst case ~2.5 min) |
| Tunnel up but dropped by Cloudflare's edge | public fails, local ok | uptime check restarts the tunnel after 3 consecutive failures (10-15 min), then the row above |
| Production deployment drifted (manual deploy, placeholder) | public fails while the tunnel answers | proxy-sync redeploys when the public check fails and the last deploy is > 10 min old |
| Vercel API or token failure | `deploy_failed` JSON line, unit fails | retried every 2 min; if the CLI refresh token is revoked, run `npx vercel login` once or set `VERCEL_TOKEN` in `~/.hermes/.env` (the next proxy-sync run copies it into `.env`) |
| cloudflared logs a request error (`ERR ... dest=https://<tunnel>/path`) | before 30 Oct 2026 the URL reader took that line as the newest start and waited for a registration that never came (`waiting_registration` forever, no drift repair) | the reader only matches the start banner `\|  https://<host>.trycloudflare.com  \|` |
| Fresh tunnel host not resolvable yet (S4 #25) | direct check would fail | proxy-sync waits for `Registered tunnel connection`, then falls back to DNS-over-HTTPS (curl `--doh-url` 1.1.1.1) |
| VM reboot | all down until boot | units are enabled; the tunnel comes up with a new URL and proxy-sync (`OnBootSec=1min`) repoints Vercel |

The P7 bar is "the URL re-syncs within 10 minutes"; the proxy-sync cadence gives ~2.5 minutes worst case after a
tunnel restart, and the drift and uptime paths cover the rarer cases within 10-15 minutes.

## Limits

- **Quick-tunnel URL churn**: every cloudflared restart changes the origin URL, with a few seconds to ~2 min of
  530s on the public URL until the redeploy lands. Quick tunnels have no SLA and Cloudflare may rate-limit or drop
  them. A named tunnel would remove the churn but needs a domain we own (DR-002 option C, not $0).
- **120 s**: Vercel's external rewrite returns `502 ROUTER_EXTERNAL_TARGET_ERROR` at 120 s. Every request stays
  well under it; long work runs in the background and the browser polls.
- **No streaming**: the quick tunnel buffers ~64 KB, so no SSE (poll instead).
- **Raw tunnel URL is public**: anyone who learns it can bypass Vercel; the app does not depend on Vercel headers
  for security.
- **Single VM, single worker**: no redundancy; a VM outage takes the site down. Uploads are capped in-app (5 MB).
- **Vercel deploy count**: one production deployment per tunnel change (a handful per day at most); old
  deployments are not pruned automatically.
