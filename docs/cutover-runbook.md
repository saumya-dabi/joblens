# Cutover runbook: Oracle VM -> AWS EC2 (Plan B, Task B11)

The steps of Task B11 in `docs/superpowers/plans/2026-10-31-plan-b-aws-production.md`, written as commands, in order.
Run by the operator only. **Nothing here has been run yet.** Target: done by 4 Nov 2026 08:00Z.

The run below is from the Oracle VM (`opc`), in `/home/opc/projects/joblens` (the live checkout) unless a step says
`ssh joblens-prod` (the EC2 host, `~/.ssh/config`). Public URL: https://getjoblens.vercel.app.

Supabase stays OFF at cutover: `joblens-supa` is not enabled or started on EC2 (ruling RB9). It is turned on later,
after its own review, followed by `joblens supa backfill` and `joblens supa verify` (see "After the cutover").

Everything this runbook runs is in the repo: `deploy/aws/ops/backup.sh`, `deploy/aws/ops/copy_to_ec2.sh` and
`deploy/aws/ops/copy_back_users.py` (rollback). No scratch or other-worktree path is needed.

Ruling B11-R1: the first API start after the ~8.7 GB copy is cold (measured 71 s plus ranking time). The DB is read
once into the page cache before `joblens-api` starts, and every health/page check below is retried (up to 10 x 15 s)
instead of one curl. The first deploy after a migration backup may likewise need one retry: a single slow or 5xx
answer there is expected, not a reason to roll back.

## Before T-30 (prerequisites, all must hold)

```bash
cd /home/opc/projects/joblens
git fetch origin && git status -sb                  # live checkout on main, contains the b11prep merge (joblens ops)
.venv/bin/python -m joblens.cli ops point-vercel --dry-run --cloudfront   # {"event":"would_deploy",...,"origin":"https://<dist>.cloudfront.net/_o/***"}
.venv/bin/python -m joblens.cli ops point-vercel --dry-run --oracle       # would_deploy to the current trycloudflare URL
grep -c '^JOBLENS_HOSTING_REGION=aws-mumbai$' ~/.hermes/.env   # 1 (envpush takes it to EC2; Oracle keeps oracle-india)
.venv/bin/python -m joblens.ops.envpush --dry-run    # key names include JOBLENS_HOSTING_REGION
make deploy REF=<main sha>                            # EC2 runs the same commit (B5 gate green)
curl -s -o /dev/null -w '%{http_code}\n' "https://$(. deploy/aws/resources.conf; echo $CF_DOMAIN)/healthz"   # 403 (gate)
```

## T-30 min: heads-up and baseline

```bash
python3 ~/.hermes/scripts/tg_send.py "JobLens cutover to AWS starts in 30 min (~$(date -u -d '+30 min' +%H:%M)Z). Site stays browsable; uploads, saves and sign-in pause for ~15-30 min."
make scorecard                                        # baseline on Oracle; keep evals/SCORECARD.md for the comparison
```

## T-0: Oracle read-only

```bash
sudo systemctl stop  joblens-proxy-sync.timer        # FIRST: it would re-point Vercel at the tunnel
sudo systemctl disable joblens-proxy-sync.timer
sudo systemctl stop  'joblens-ingest@*.timer' joblens-embed.timer
systemctl list-units 'joblens-ingest@*.service' 'joblens-embed.service' --state=active   # wait until empty
grep -q '^JOBLENS_READ_ONLY=' .env && sed -i 's/^JOBLENS_READ_ONLY=.*/JOBLENS_READ_ONLY=1/' .env || echo 'JOBLENS_READ_ONLY=1' >> .env
sudo systemctl restart joblens-api
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://getjoblens.vercel.app/start   # 503 (read-only)
curl -s -o /dev/null -w '%{http_code}\n' https://getjoblens.vercel.app/jobs/sample     # 200 (browsing works)
date -u +%Y-%m-%dT%H:%M:%SZ > logs/cutover-at; cat logs/cutover-at   # Oracle read-only from here (copy-back --cutover-at)
```

From this point on Oracle never accepts a user write again unless a rollback has finished its copy-back: read-only
stays on for the whole 7-day rollback window (and after it), and only the last steps of the Rollback block clear it.

## Final backup on Oracle (deploy/aws/ops/backup.sh WITHOUT its quick_check)

The quick_check of the ~8.7 GB copy runs on EC2 instead (below), so the read-only window is shorter.

```bash
QUICK_CHECK=0 bash deploy/aws/ops/backup.sh      # -> ~/.hermes/cache/scratch/jl/joblens-backup.db; prints schema, jobs, "backup done in N s"
```

## Copy to EC2 (rsync, whole file)

`deploy/aws/ops/copy_to_ec2.sh --no-start`: stops the EC2 API, rsyncs the DB as `.incoming`, swaps it in (stale
-wal/-shm removed first), rsyncs vectors and dead lists, and leaves the API stopped: the start waits for the quick_check.

```bash
SH=/srv/joblens/shared
bash deploy/aws/ops/copy_to_ec2.sh --no-start      # "[copy] done in N s"
```

## PRAGMA quick_check on EC2

```bash
ssh joblens-prod "/srv/joblens/current/.venv/bin/python -c \"import sqlite3; c = sqlite3.connect('file:$SH/data/joblens.db?mode=ro', uri=True); print('quick_check:', c.execute('PRAGMA quick_check').fetchone()[0]); print('user_version:', c.execute('PRAGMA user_version').fetchone()[0]); print('jobs:', c.execute('select count(*) from jobs').fetchone()[0])\""
# quick_check: ok, and jobs equal to the backup's count. Anything else: STOP, go to Rollback.
```

## Start EC2 units (everything except joblens-supa)

Ruling B11-R1: warm the page cache with the copied DB (and the vectors) BEFORE the API starts, then retry /healthz and
a ranked page up to 10 x 15 s. A first slow answer is expected; 10 misses: STOP, go to Rollback.

```bash
ssh joblens-prod "cat $SH/data/joblens.db > /dev/null; cat $SH/data/vectors/* > /dev/null 2>&1; free -g | head -2"   # B11-R1 page-cache warm
ssh joblens-prod 'set -e
sudo systemctl enable --now joblens-api
ok=0; for i in $(seq 1 10); do
  h=$(curl -s -m 60 -o /dev/null -w "%{http_code}" http://127.0.0.1:8710/healthz || true)
  p=$(curl -s -m 60 -o /dev/null -w "%{http_code}" http://127.0.0.1:8710/jobs/sample || true)
  echo "try $i: /healthz $h /jobs/sample $p"; [ "$h" = 200 ] && [ "$p" = 200 ] && { ok=1; break; }; sleep 15
done; [ "$ok" = 1 ] || { echo "EC2 API not healthy after 10 tries: Rollback"; exit 1; }
sudo systemctl enable --now joblens-ingest@feeds.timer joblens-ingest@ats.timer joblens-ingest@workday.timer \
  joblens-embed.timer joblens-purge.timer joblens-uptime.timer joblens-s3backup.timer
systemctl is-enabled joblens-supa || true            # must NOT be enabled (Supabase stays off at cutover)
systemctl list-timers "joblens-*" --no-pager'
```

## Point Vercel at CloudFront

```bash
.venv/bin/python -m joblens.cli ops point-vercel --cloudfront      # origin from resources.conf + the secrets file, printed as /_o/***
# {"event":"deployed","target":"cloudfront","origin":"https://<dist>.cloudfront.net/_o/***","deployment":{"state":"READY",...}}
```

## Verify (public, https://getjoblens.vercel.app)

```bash
B=https://getjoblens.vercel.app
for p in / /jobs/sample /check /privacy /connect /terms /healthz; do            # each 200; retried (B11-R1)
  for i in $(seq 1 10); do c=$(curl -s -m 60 -o /dev/null -w '%{http_code}' "$B$p"); [ "$c" = 200 ] && break; sleep 15; done
  printf '%-13s %s (try %s)\n' "$p" "$c" "$i"
done
printf '%-13s %s\n' /demo "$(curl -s -o /dev/null -w '%{http_code}' "$B/demo")"    # 303 (no -L)
curl -s "$B/healthz"                                                                 # schema = EC2's version
curl -s "$B/privacy" | grep -c 'Amazon Web Services'                                 # 1 (hosting_region=aws-mumbai)
curl -sI "$B/" | grep -i x-robots-tag; curl -sI "$B/demo" | grep -i x-robots-tag     # all / noindex, unchanged
curl -s -o /dev/null -w '%{http_code}\n' "$B/auth/login/google"                      # 302 (sign-in handshake)
```

Then by hand in a browser: `/demo` feed, upload a fictional resume, save a job, move it in the tracker.

All green: stop Oracle's public side and its writers (installed, disabled, so a reboot of the Oracle VM does not
restart them against the stale DB). Oracle stays read-only, with its API, tunnel and timers disabled, for the whole
7 days of the rollback window: `JOBLENS_READ_ONLY=1` is NOT removed here, so Oracle never accepts a write after the
cutover. Only a rollback clears it, after its copy-back (below).

```bash
sudo systemctl disable --now joblens-tunnel joblens-uptime.timer joblens-api \
  'joblens-ingest@*.timer' joblens-embed.timer joblens-purge.timer
systemctl is-enabled joblens-ingest@feeds.timer joblens-ingest@ats.timer joblens-ingest@workday.timer \
  joblens-embed.timer joblens-purge.timer joblens-proxy-sync.timer || true                  # each "disabled"
grep -c '^JOBLENS_READ_ONLY=1$' .env                                                         # 1: Oracle stays read-only
python3 ~/.hermes/scripts/tg_send.py "JobLens is live on AWS (Mumbai). Rollback stays available for 7 days."
```

## Rollback (any red step above, or within 7 days)

In this order: Oracle read-only re-asserted FIRST (and its API restarted, a public POST proven to get 503), Vercel back
to the Oracle tunnel, EC2 stopped, a consistent EC2 snapshot, signed-in users' tables copied back into Oracle's DB,
and only then read-only off and the Oracle timers re-enabled. Users reach a read-only Oracle in the gap (browsing
works, saves and sign-in get 503), so nothing written there can be deleted or overwritten by the copy-back, whose ids
come from EC2. `copy_back_users.py --apply --cutover-at` refuses (exit 2, nothing changed) if Oracle still holds user
rows written after the cutover. Users who signed in, saved or
moved jobs on EC2 keep that data; guest data is not copied (it expires within 24 h). Supabase was off (RB9), so
`joblens supa restore` has nothing; once joblens-supa runs on EC2, `joblens supa restore --all` replaces the copy step.

```bash
cd /home/opc/projects/joblens && { grep -q '^JOBLENS_READ_ONLY=' .env && sed -i 's/^JOBLENS_READ_ONLY=.*/JOBLENS_READ_ONLY=1/' .env || echo 'JOBLENS_READ_ONLY=1' >> .env; }; grep -c '^JOBLENS_READ_ONLY=1$' .env   # FIRST: 1
SH=/srv/joblens/shared; RB=~/.hermes/cache/scratch/jl/rollback; mkdir -p "$RB"; CUT=$(cat logs/cutover-at); echo "$CUT"
sudo systemctl restart joblens-api                     # starts it read-only (also when disabled at all-green)
sudo systemctl start joblens-tunnel                    # wait ~20 s for the quick tunnel's URL
TUN=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' logs/tunnel.log | tail -1); echo "$TUN"
for i in $(seq 1 10); do c=$(curl -s -m 60 -o /dev/null -w '%{http_code}' -X POST "$TUN/start"); [ "$c" = 503 ] && break; sleep 15; done; [ "$c" = 503 ] && echo "public POST $c: read-only" || echo "public POST $c: NOT read-only, STOP (do not point Vercel)"   # 503
.venv/bin/python -m joblens.cli ops point-vercel --oracle             # {"event":"deployed","target":"oracle","origin":"https://<x>.trycloudflare.com"}
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://getjoblens.vercel.app/start   # 503 (users now on a read-only Oracle)
# EC2: stop writers, then a consistent snapshot of its DB (sqlite3 .backup via Python; no sqlite3 CLI needed)
ssh joblens-prod 'sudo systemctl disable --now joblens-api "joblens-ingest@*.timer" joblens-embed.timer joblens-purge.timer joblens-uptime.timer; systemctl is-active joblens-api || true'
ssh joblens-prod "/srv/joblens/current/.venv/bin/python -c \"import sqlite3; s = sqlite3.connect('file:$SH/data/joblens.db?mode=ro', uri=True); d = sqlite3.connect('$SH/data/rollback-ec2.db'); s.backup(d); d.close(); print('ec2 .backup ok')\""
rsync -W --info=stats1 -e "ssh -o BatchMode=yes" "joblens-prod:$SH/data/rollback-ec2.db" "$RB/ec2.db"
QUICK_CHECK=0 bash deploy/aws/ops/backup.sh "$RB/oracle-before-copyback.db"   # undo point for the copy-back
# Copy back users, sessions, identities, identity_unlinks, oauth_grants, pairing_tokens, profiles, saved_jobs,
# user_jobs, fit_reports, sync_runs (user_id > 0) plus the jobs they point at; deletions made on EC2 are applied too.
.venv/bin/python deploy/aws/ops/copy_back_users.py --from "$RB/ec2.db" --to data/joblens.db --cutover-at "$CUT"           # dry run: counts per table; "written after the cutover ...: none"
.venv/bin/python deploy/aws/ops/copy_back_users.py --from "$RB/ec2.db" --to data/joblens.db --cutover-at "$CUT" --apply   # "applied: committed"
# exit 2 = refused, nothing changed: schema differs (EC2 ran a newer migration) or Oracle has user rows written after
# the cutover. Stop and resolve before going on; Oracle stays read-only.
sed -i '/^JOBLENS_READ_ONLY=/d' .env && sudo systemctl restart joblens-api   # read-only OFF (only after the copy-back)
sudo systemctl enable joblens-api joblens-tunnel        # back to starting on boot
sudo systemctl enable --now joblens-proxy-sync.timer joblens-uptime.timer \
  joblens-ingest@feeds.timer joblens-ingest@ats.timer joblens-ingest@workday.timer joblens-embed.timer joblens-purge.timer
for p in / /healthz; do
  for i in $(seq 1 10); do c=$(curl -s -m 60 -o /dev/null -w '%{http_code}' "https://getjoblens.vercel.app$p"); [ "$c" = 200 ] && break; sleep 15; done
  echo "$p $c (try $i)"                                                      # 200
done
python3 ~/.hermes/scripts/tg_send.py "JobLens cutover rolled back: serving from the Oracle VM again."
```

`point-vercel --oracle` records its deploy in proxy-sync's state, so the re-enabled timer does not deploy again.
If the rollback happens before any user wrote on EC2 (a red step during the cutover itself), the copy-back reports
zero changes; run it anyway.

## After the cutover (later, separate review)

The privacy and account copy already follows Supabase by itself: every Supabase sentence (Supabase, Ireland, an
encrypted copy of signed-in users' data) is behind `supa_backup`, which is `/healthz` `supa.enabled` (sync configured
AND a worker success within 30 min; `joblens/web/router.py` `_supa_backup`). No template change or extra flag is
needed. Enable Supabase with `docs/supabase.md` section 6, "Enabling sync" (migrate, `backfill --reset`, `push-once`,
`systemctl enable --now joblens-supa`, verify, restore drill, then `JOBLENS_SUPA_RESTORE=1` via envpush).
