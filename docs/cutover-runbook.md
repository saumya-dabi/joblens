# Cutover runbook: Oracle VM -> AWS EC2 (Plan B, Task B11)

The steps of Task B11 in `docs/superpowers/plans/2026-10-31-plan-b-aws-production.md`, written as commands, in order.
Run by the operator only. **Nothing here has been run yet.** Target: done by 4 Nov 2026 08:00Z.

The run below is from the Oracle VM (`opc`), in `/home/opc/projects/joblens` (the live checkout) unless a step says
`ssh joblens-prod` (the EC2 host, `~/.ssh/config`). Public URL: https://getjoblens.vercel.app.

Supabase stays OFF at cutover: `joblens-supa` is not enabled or started on EC2 (ruling RB9). It is turned on later,
after its own review, followed by `joblens supa backfill` and `joblens supa verify`.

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
```

## Final backup on Oracle (plan-b ops/backup.sh WITHOUT its quick_check)

The quick_check of the ~8.7 GB copy runs on EC2 instead (below), so the read-only window is shorter.

```bash
OPS=/home/opc/projects/joblens-wt/plan-b/.superpowers/sdd/2026-10-31-plan-b-aws-production/ops
mkdir -p ~/.hermes/cache/scratch/jl
sed '/PRAGMA quick_check/d' "$OPS/backup.sh" > ~/.hermes/cache/scratch/jl/backup_noqc.sh
grep -c quick_check ~/.hermes/cache/scratch/jl/backup_noqc.sh          # 0
bash ~/.hermes/cache/scratch/jl/backup_noqc.sh                          # prints user_version, jobs, "backup done in N s"
```

## Copy to EC2 (rsync, whole file)

The steps of `$OPS/copy_to_ec2.sh` without its final API start: the start waits for the quick_check.

```bash
SH=/srv/joblens/shared
ssh joblens-prod 'sudo systemctl stop joblens-api; systemctl is-active joblens-api || true'
rsync -W --partial --chmod=F664 --info=stats1 -e "ssh -o BatchMode=yes -o ServerAliveInterval=15" \
  ~/.hermes/cache/scratch/jl/joblens-backup.db "joblens-prod:$SH/data/joblens.db.incoming"
ssh joblens-prod "set -e; cd $SH/data; rm -f joblens.db-wal joblens.db-shm; mv -f joblens.db.incoming joblens.db; ls -la joblens.db*"
rsync -rlt --delete --chmod=D2775,F664 --info=stats1 -e "ssh -o BatchMode=yes" data/vectors/ "joblens-prod:$SH/data/vectors/"
rsync -rlt --chmod=D2775,F664 -e "ssh -o BatchMode=yes" data/seeds/dead/ "joblens-prod:$SH/data/seeds/dead/"
```

## PRAGMA quick_check on EC2

```bash
ssh joblens-prod "/srv/joblens/current/.venv/bin/python -c \"import sqlite3; c = sqlite3.connect('file:$SH/data/joblens.db?mode=ro', uri=True); print('quick_check:', c.execute('PRAGMA quick_check').fetchone()[0]); print('user_version:', c.execute('PRAGMA user_version').fetchone()[0]); print('jobs:', c.execute('select count(*) from jobs').fetchone()[0])\""
# quick_check: ok, and jobs equal to the backup's count. Anything else: STOP, go to Rollback.
```

## Start EC2 units (everything except joblens-supa)

```bash
ssh joblens-prod 'set -e
sudo systemctl enable --now joblens-api
sleep 20; curl -s -m 60 -o /dev/null -w "local /healthz %{http_code} %{time_total}s\n" http://127.0.0.1:8710/healthz
sudo systemctl enable --now joblens-ingest@feeds.timer joblens-ingest@ats.timer joblens-ingest@workday.timer \
  joblens-embed.timer joblens-purge.timer joblens-uptime.timer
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
for p in / /jobs/sample /check /privacy /connect /terms /healthz; do
  printf '%-13s %s\n' "$p" "$(curl -s -o /dev/null -w '%{http_code}' "$B$p")"     # each 200
done
printf '%-13s %s\n' /demo "$(curl -s -o /dev/null -w '%{http_code}' "$B/demo")"    # 303 (no -L)
curl -s "$B/healthz"                                                                 # schema = EC2's version
curl -s "$B/privacy" | grep -c 'Amazon Web Services'                                 # 1 (hosting_region=aws-mumbai)
curl -sI "$B/" | grep -i x-robots-tag; curl -sI "$B/demo" | grep -i x-robots-tag     # all / noindex, unchanged
curl -s -o /dev/null -w '%{http_code}\n' "$B/auth/login/google"                      # 302 (sign-in handshake)
```

Then by hand in a browser: `/demo` feed, upload a fictional resume, save a job, move it in the tracker.

All green: stop Oracle's public side (installed, disabled), then clear read-only on Oracle:

```bash
sudo systemctl disable --now joblens-tunnel joblens-uptime.timer joblens-api
sed -i '/^JOBLENS_READ_ONLY=/d' .env
python3 ~/.hermes/scripts/tg_send.py "JobLens is live on AWS (Mumbai). Rollback stays available for 7 days."
```

## Rollback (any red step above, or within 7 days)

One command re-points Vercel at the Oracle tunnel (the tunnel and the Oracle API must be running), then read-only off:

```bash
sudo systemctl start joblens-api joblens-tunnel        # only if they were stopped; wait for the tunnel's URL
.venv/bin/python -m joblens.cli ops point-vercel --oracle             # {"event":"deployed","target":"oracle","origin":"https://<x>.trycloudflare.com"}
sed -i '/^JOBLENS_READ_ONLY=/d' .env && sudo systemctl restart joblens-api   # read-only OFF
sudo systemctl enable --now joblens-proxy-sync.timer joblens-uptime.timer \
  joblens-ingest@feeds.timer joblens-ingest@ats.timer joblens-ingest@workday.timer joblens-embed.timer
for p in / /healthz; do curl -s -o /dev/null -w "$p %{http_code}\n" "https://getjoblens.vercel.app$p"; done   # 200
ssh joblens-prod 'sudo systemctl disable --now joblens-api "joblens-ingest@*.timer" joblens-embed.timer joblens-purge.timer joblens-uptime.timer'
python3 ~/.hermes/scripts/tg_send.py "JobLens cutover rolled back: serving from the Oracle VM again."
```

`point-vercel --oracle` records its deploy in proxy-sync's state, so the re-enabled timer does not deploy again.
After a rollback later than the cutover itself (do this BEFORE the read-only OFF line above), sign-ins, saves and tracker changes made on EC2 exist only there: copy
the user tables back from EC2 before turning read-only off (Supabase was off, so `joblens supa restore` has nothing).
