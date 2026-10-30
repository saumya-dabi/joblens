# Deploy (P7): systemd + Cloudflare quick tunnel + Vercel rewrite

The app runs on this VM (Oracle free tier, arm64) and is public at **https://getjoblens.vercel.app** for $0 (DR-002).

```
browser ──HTTPS──> Vercel edge (project `joblens`, prod domains getjoblens.vercel.app, joblens-azure.vercel.app)
                    │  vercel.json: {"rewrites":[{"source":"/(.*)","destination":"https://<tunnel>/$1"}]}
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
- The origin sees `Host: <tunnel>.trycloudflare.com`; the app builds every absolute URL from `PUBLIC_BASE_URL`,
  sets `redirect_slashes=False`, sends `Cache-Control: no-store`, and takes the client IP from
  `X-Vercel-Forwarded-For` (DR-002/DR-003, spike S4).
- A quick tunnel gets a new random URL on every cloudflared start. `joblens-proxy-sync.timer` notices the new URL in
  `logs/tunnel.log` and redeploys the Vercel project through the REST API (`POST /v13/deployments`, inline
  `vercel.json`, `target: production`). Only a changed URL (or a broken public URL, see below) triggers a deploy.

## Units and timers

Unit files live in `deploy/systemd/`; installed copies in `/etc/systemd/system/`. All run as `opc`, wrap code
under /home in `/bin/bash -c 'exec ...'` (SELinux enforcing), and have a MemoryMax.

| Unit | Kind / schedule | What it does | Limits |
|---|---|---|---|
| `joblens-api.service` | simple, enabled | uvicorn factory on 127.0.0.1:8710, `--workers 1`, proxy headers trusted only from 127.0.0.1 | `Restart=always`, `RestartSec=3`, `MemoryHigh=1300M`, `MemoryMax=1.5G`, `MemorySwapMax=256M`, Nice 0 |
| `joblens-tunnel.service` | simple, enabled | `cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8710`, output appended to `logs/tunnel.log` | `Restart=always`, `RestartSec=5`, `MemoryMax=300M` |
| `joblens-proxy-sync.service` / `.timer` | oneshot, every 2 min (`OnUnitActiveSec=2min`) | `python -m joblens.ops.proxy_sync`: newest tunnel URL -> wait for `Registered tunnel connection` -> direct `/healthz` -> redeploy Vercel if the URL changed -> poll public `/healthz`; also rotates the logs below | `MemoryMax=200M` |
| `joblens-uptime.service` / `.timer` | oneshot, every 5 min | `python -m joblens.ops.uptime`: public + local `/healthz`; 3 public failures in a row while local is ok -> restart `joblens-tunnel`; 3 local failures in a row -> restart `joblens-api` (15 min cooldown per unit) | `MemoryMax=200M` |
| `joblens-purge.service` / `.timer` | oneshot, hourly | `joblens purge`: guest sessions, profiles, saved jobs and their LLM/rerank caches older than 24 h (DR-008). The API also purges opportunistically on upload. | `MemoryMax=300M`, Nice 10, idle I/O |
| `joblens-ingest@{feeds,ats,workday}`, `joblens-embed` | P2/P3 timers | ingestion and embeddings (`deploy/systemd/README.md`) | `MemoryMax=2G` |

Supporting pieces:
- **Env**: `.env` in the project root (0600, gitignored), written by `scripts/sync_env.py`: `PUBLIC_BASE_URL`, a
  generated `JOBLENS_SECRET_KEY` (created once, never rotated: rotating it makes stored Gmail grants unreadable),
  and, when present in `~/.hermes/.env`, the OAuth client ids/secrets, Adzuna/Jooble keys, LLM keys and an optional
  `VERCEL_TOKEN`. It prints key names only. Re-run it and restart the API after adding a key.
- **No `EnvironmentFile=`**: under enforcing SELinux, PID 1 may not read `user_home_t` files ("Failed to load
  environment files: Permission denied"). The units start `python -m joblens.ops.envexec .env -- <command>`, which
  parses (never executes) the file into the environment and execs the command; the unit's `Environment=` wins.
- **Log rotation**: logrotate runs as `logrotate_t`, which may not write under /home, so proxy-sync rotates
  `logs/tunnel.log`, `logs/proxy-sync.jsonl` and `logs/uptime.jsonl` itself every run (copytruncate at 10 MB, 3
  generations: `.1`..`.3`). The URL reader also looks in `tunnel.log.1`. Everything else goes to journald.
- **Restarts from the uptime check**: `/etc/polkit-1/rules.d/50-joblens.rules` (from `deploy/polkit/`) lets `opc`
  start/restart only `joblens-api.service` and `joblens-tunnel.service`; nothing else.
- **Vercel token**: `VERCEL_TOKEN` from `.env` if set, else the CLI login in `~/.local/share/com.vercel.cli/auth.json`.
  The CLI access token lives 8 h; `joblens.ops.vercel` refreshes it with the stored refresh token (Vercel's OAuth
  token endpoint, the CLI's public client id) and writes the rotated tokens back atomically (0600), so the CLI keeps
  working too.
- **State**: `.cache/ops/proxy-sync.json` (deployed URL, deployment id, time) and `.cache/ops/uptime.json`
  (failure streaks, last restarts). Both gitignored and tiny.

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
curl -s https://getjoblens.vercel.app/healthz          # {"status":"ok","schema":8,...}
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

Redeploy without the helper (equivalent): `spikes/004-vercel-proxy/redeploy_api.py https://<tunnel> --prod`, or put
the `vercel.json` above in an empty directory with a copy of `deploy/vercel/.vercel/` and run
`VERCEL_CLI_USE_NATIVE_BINARY=0 npx -y vercel@latest deploy --yes --prod --scope saumyadabi-projects`.
**Do not deploy `deploy/vercel/` itself**: it still holds the pre-launch placeholder `index.html`, which would take
the site offline (proxy-sync repairs that drift within ~10 minutes, see below).

## Failure modes and recovery

| What happens | Effect | Recovery |
|---|---|---|
| API crashes / OOM-killed at 1.5G | 502 from the tunnel | `Restart=always` after 3 s; a hang (3 failed local checks) is restarted by the uptime check |
| cloudflared exits | public 530/502 | `Restart=always` after 5 s with a **new URL**; proxy-sync deploys it on its next run (measured 31 s and 125 s; worst case ~2.5 min) |
| Tunnel up but dropped by Cloudflare's edge | public fails, local ok | uptime check restarts the tunnel after 3 consecutive failures (10-15 min), then the row above |
| Production deployment drifted (manual deploy, placeholder) | public fails while the tunnel answers | proxy-sync redeploys when the public check fails and the last deploy is > 10 min old |
| Vercel API or token failure | `deploy_failed` JSON line, unit fails | retried every 2 min; if the CLI refresh token is revoked, run `npx vercel login` once or set `VERCEL_TOKEN` in `~/.hermes/.env` and `scripts/sync_env.py` |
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
