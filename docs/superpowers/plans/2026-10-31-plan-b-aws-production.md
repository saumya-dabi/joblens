# Plan B: JobLens production on AWS (EC2 t4g.large + CloudFront, Mumbai)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (code tasks B5, B6, B7)
> or superpowers:executing-plans. Infra tasks (B1-B4, B8-B12) are run by the operator with the `joblens` AWS profile.
> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** serve https://getjoblens.vercel.app from a dedicated EC2 instance behind CloudFront, deployed from tested
commits, backed up daily, with a rehearsed cutover by 4 Nov 2026 08:00Z and a 2-minute rollback to Oracle.

**Architecture:** Vercel rewrite (brand URL, X-Robots-Tag rules) -> CloudFront (TLS, static caching, origin header)
-> EC2 t4g.large Ubuntu 24.04 arm64 in the default VPC of ap-south-1 (Elastic IP for outbound, no public inbound
except SSH from the Oracle VM) running the same systemd services as today plus `joblens-supa`. Releases live in
`/srv/joblens/releases/<sha>` with shared state in `/srv/joblens/shared`.

**Tech stack:** AWS CLI v2 (profile `joblens`), EC2, EBS gp3, DLM, CloudFront (VPC origin preferred), Budgets,
systemd, rsync/ssh, Python 3.12.

**Spec:** `docs/superpowers/specs/2026-10-31-joblens-aws-supabase-redesign-design.md` (sections 2, 5, 12).

## Global constraints

- Region `ap-south-1`; every resource tagged `Project=joblens`; AWS profile `joblens` (never the root `portfolio`).
- Facts: account 788575282739; default VPC `vpc-0e3b5687856f205c7` (172.31.0.0/16); subnets 1a
  `subnet-05ef8dd0f210bfbe3`, 1b `subnet-086861e20a795f5cc`, 1c `subnet-0165d6564b8cd636f`; CloudFront origin-facing
  prefix list `pl-9aa247f3`; Oracle VM public IP `80.225.247.159`; instance profile `joblens-ec2-profile` (SSM);
  Ubuntu 24.04 arm64 AMI from SSM parameter
  `/aws/service/canonical/ubuntu/server/24.04/stable/current/arm64/hvm/ebs-gp3/ami-id`.
- Budget `joblens-monthly` ($45) exists. Do not create NAT gateways, load balancers, RDS or anything not in this plan.
- The app port is 8710. Public URL stays `https://getjoblens.vercel.app`; `PUBLIC_BASE_URL` unchanged.
- Secrets: the EC2 `.env` gets only what the app needs. `SUPABASE_DB_PASSWORD` (admin) never leaves the Oracle VM;
  EC2 gets `SUPABASE_DB_URL` + `SUPABASE_SYNC_PASSWORD`. `JOBLENS_SECRET_KEY` must be the existing value; EC2 env
  sync must fail rather than generate one.
- Never print secrets. Never `pkill -f` patterns from your own command line. Ingest timers on Oracle keep running
  until the cutover (single writer at all times).
- The JobLens LinkedIn connector keeps 1 request / 4 s and 400/day on EC2 too.

## Review focus

1. CloudFront 504s on slow requests (upload + parse, first feed): origin read timeout >= 60 s and the app's longest
   request measured in rehearsal (B9).
2. Cookies and redirects through two proxies: `Set-Cookie` (Secure, HttpOnly, SameSite=Lax), 303 `Location`, OAuth
   callbacks and the CSRF origin check all behave through Vercel -> CloudFront (B9 walkthrough).
3. Client IP for rate limits and guest trials: the app must still use `X-Vercel-Forwarded-For`, not CloudFront's IP
   (B9 check: two different test IPs get separate trial counters).
4. Memory on 8 GB when the API, an ingest group and the embed backfill overlap: no OOM kill of the API (B9 soak with
   ingest running; units' MemoryMax set so the API wins).
5. A deploy that fails health checks leaves the previous release serving (B6 test of auto-rollback).

---

### Task B1: Instance, network, storage (operator)

- [ ] Create security group `joblens-app` in the default VPC: inbound TCP 22 from `80.225.247.159/32` only; no other
  inbound yet. Outbound all.
- [ ] Create key pair: generate `~/.ssh/joblens_ec2` (ed25519) on the Oracle VM, import as `joblens-ec2`.
- [ ] Launch 1x `t4g.large` in `subnet-05ef8dd0f210bfbe3` (1a) with the Ubuntu 24.04 arm64 AMI, `joblens-app` SG,
  instance profile `joblens-ec2-profile`, IMDSv2 required (`HttpTokens=required`), root gp3 40 GiB encrypted,
  3000 IOPS/125 MB/s, `DeleteOnTermination=false`, termination protection on, tags `Name=joblens-prod`,
  `Project=joblens`, volume tag `Backup=joblens-daily`. Credit specification `standard` is NOT used: leave
  `unlimited` (default for t4g) and watch `CPUSurplusCreditsCharged`.
- [ ] Allocate an Elastic IP (tag `Project=joblens`) and associate it.
- [ ] Verify: `ssh -i ~/.ssh/joblens_ec2 ubuntu@<eip> 'uname -m; nproc; free -g'` -> `aarch64`, 2, 7;
  `aws ssm describe-instance-information` lists the instance as Online.
- [ ] Record ids (instance, volume, EIP allocation, SG) in `deploy/aws/ids.env` (no secrets; committed).

### Task B2: Bootstrap (operator, scripted)

**Files:** Create `deploy/aws/bootstrap.sh` (idempotent; run over ssh with sudo).

- [ ] Packages: `python3.12-venv python3-pip sqlite3 rsync jq chrony unattended-upgrades` (Ubuntu 24.04 ships
  Python 3.12, matching DR-007). User `joblens` (no login shell), dirs `/srv/joblens/{releases,shared/{data,models,
  logs,.cache},venvs}` owned by `joblens`. 4 GiB swapfile, `vm.swappiness=10`. journald `SystemMaxUse=500M`.
  Unattended security upgrades without automatic reboot. Timezone UTC.
- [ ] Verify: re-running prints no changes; `swapon --show` lists 4G; `systemctl is-active chrony` active.

### Task B3: systemd units for EC2 (operator)

**Files:** Create `deploy/aws/systemd/` with `joblens-api.service`, `joblens-supa.service`,
`joblens-ingest@.service` + timers (`feeds` every 2 h, `ats` every 6 h, `workday` daily 00:30Z), `joblens-embed`
service + timer, `joblens-purge` service + timer (hourly), `joblens-uptime` service + timer (5 min, local + public).

- [ ] Units run as `joblens`, `WorkingDirectory=/srv/joblens/current`, environment through
  `python -m joblens.ops.envexec /srv/joblens/shared/.env -- ...` (as on Oracle), `Environment=JOBLENS_DB_PATH=
  /srv/joblens/shared/data/joblens.db` and the other path settings pointing into `shared`.
- [ ] API: uvicorn `--host 0.0.0.0 --port 8710 --workers 1 --no-server-header --timeout-graceful-shutdown 10`, without
  `--proxy-headers` (the app reads the client IP from `X-Vercel-Forwarded-For` itself, DR-003; B8's gate makes that
  header unforgeable). `MemoryHigh=3G`, `MemoryMax=3584M`, `CPUWeight=1000`, `Restart=always`.
- [ ] Background units: `MemoryMax=1536M`, `CPUWeight=20`, `Nice=10`, `IOSchedulingClass=idle`; embed timer
  `After=`/`Conflicts=` so it never overlaps an ingest group.
- [ ] Verify: `systemd-analyze verify deploy/aws/systemd/*` clean on the instance.

### Task B4: Origin lock in the app (code, TDD)

**Files:** Modify `joblens/config.py` (`origin_key: SecretStr | None`, env `JOBLENS_ORIGIN_KEY`),
`joblens/auth/security.py` (`install`): reject with 403 any request whose `X-JobLens-Origin-Key` header does not
match (constant-time) when `origin_key` is set, except requests from 127.0.0.1/::1 (health checks, local tools).
Test: `tests/test_origin_key.py`.

- [ ] Failing tests: `test_no_key_configured_allows_all`, `test_wrong_or_missing_key_403`, `test_right_key_200`,
  `test_loopback_bypasses_key`, `test_key_not_logged` (caplog has no key value).
- [ ] Implement; PASS; `make check`; commit `ops: origin key lock for the AWS origin`.

### Task B5: Deploy script with health gate and auto-rollback (operator + code)

**Files:** Create `scripts/deploy.sh` (runs on Oracle), `deploy/aws/healthcheck.sh` (runs on EC2); modify
`Makefile` (`make deploy REF=<sha>`).

- [ ] `deploy.sh <ref>`: refuse unless `git status` is clean for tracked files, `<ref>` is pushed to origin and
  `make check` passes at `<ref>` (use the scorecard's S1 log if it is for the same sha and < 2 h old). `git archive
  <ref>` -> rsync to `/srv/joblens/releases/<sha>`; venv `/srv/joblens/venvs/<sha256(requirements.txt)[:12]>`
  (create if missing); symlink `data`, `models`, `logs`, `.cache`, `.env` from `shared`; if `joblens migrate
  --dry-run` reports pending migrations, take `sqlite3 .backup` of the DB to `shared/backups/pre-<sha>.db` (keep 2);
  flip `current` atomically (`ln -sfn` + `mv -T`); `systemctl restart joblens-api joblens-supa`; run
  `healthcheck.sh` (local `/healthz` 200 within 60 s, `/`, `/jobs/sample`, `/check` 200 through CloudFront once it
  exists); on failure flip back and restart, exit 1. Keep the last 5 releases.
- [ ] Verify: deploy HEAD (passes); deploy a scratch commit whose `/healthz` raises -> rolled back, previous release
  serving, exit 1 (then delete the scratch commit/branch).

### Task B6: Env push from Oracle with the secret guard (code, TDD)

**Files:** Create `joblens/ops/envpush.py`; modify `joblens/ops/envsync.py` (guard), `deploy/systemd/` on Oracle:
`joblens-envpush.service/.timer` (every 2 min). Test: `tests/test_envpush.py`, extend `tests/test_envsync.py`.

- [ ] Interfaces: `envpush.render_remote_env(secrets: Mapping[str, str], defaults: Mapping[str, str]) -> str`
  (allow-list: the keys envsync already manages + `JOBLENS_SECRET_KEY`, `JOBLENS_ORIGIN_KEY`, `SUPABASE_DB_URL`,
  `SUPABASE_SYNC_PASSWORD`; never `SUPABASE_DB_PASSWORD`, `VERCEL_TOKEN`, `TELEGRAM_*`, `AWS_*`);
  `envpush.push(host: str, key_path: Path, dry_run: bool = False) -> dict` (sha256 compare with the remote file,
  write atomically 0600 over ssh, restart `joblens-api joblens-supa` on change, names-only JSON log).
  `envsync.sync(..., require_secret: bool = False)` raises `MissingSecret` instead of generating a key; EC2 units
  set `JOBLENS_REQUIRE_SECRET=1`.
- [ ] Failing tests: allow-list excludes admin/Vercel/Telegram/AWS keys; `JOBLENS_SECRET_KEY` value carried
  byte-for-byte; `require_secret` raises; no value in logs. Implement; PASS; `make check`; commit
  `ops: env push to EC2 with secret guard`.
- [ ] Operator: generate `JOBLENS_ORIGIN_KEY` (48 url-safe chars) into `~/.hermes/.env`; enable the timer; verify
  the EC2 `.env` has the expected key NAMES.

### Task B7: Read-only maintenance mode for the cutover (code, TDD)

**Files:** Modify `joblens/config.py` (`read_only: bool`, env `JOBLENS_READ_ONLY`), `joblens/auth/security.py`
(middleware), `joblens/web/templates/error.html` copy. Test: `tests/test_read_only.py`.

- [ ] When `read_only`: unsafe methods (`POST/PUT/PATCH/DELETE`) and `/auth/login/*`, `/auth/callback/*` return 503
  with `Retry-After: 600` and the page "JobLens is moving to a new server. Browsing works; uploads, saves and sign-in
  are back in a few minutes."; GETs work. Failing tests first; implement; PASS; `make check`; commit
  `ops: read-only maintenance mode`.

### Task B8: CloudFront (operator)

- [ ] Try the VPC origin first: `aws cloudfront create-vpc-origin` for the instance ARN (HTTP 8710). If AWS rejects an
  instance in a public subnet, record the error in `docs/DECISIONS.md` and use a custom origin `ec2-<eip>.ap-south-1.
  compute.amazonaws.com` HTTP 8710 with SG inbound 8710 from prefix list `pl-9aa247f3` only.
- [ ] SG: inbound 8710 only from the CloudFront VPC-origin security group (VPC origin) or `pl-9aa247f3` (fallback).
- [ ] Distribution: origin custom header `X-JobLens-Origin-Key`; origin read timeout 60 s, keep-alive 5 s; default
  behaviour: all methods, managed policies `CachingDisabled` + `AllViewerExceptHostHeader`, compress on; behaviour
  `/static/*`: `CachingOptimized` (the app sends immutable versioned cache headers); viewer protocol redirect-to-https;
  HTTP/2 and HTTP/3; price class `PriceClass_200` (includes India); no WAF; tag `Project=joblens`.
- [ ] Gate (so the client-IP header cannot be forged by calling CloudFront directly): CloudFront Function
  `joblens-gate` on viewer-request for every behaviour: if the URI starts with `/_o/<JOBLENS_VERCEL_PATH_SECRET>/`
  strip that prefix (keep the rest of the path and the query) and continue; otherwise return 403 with no body.
  The secret (32 url-safe chars) lives in `~/.hermes/.env` and only in the Vercel rewrite destination
  (`https://<dist>.cloudfront.net/_o/<secret>/$1`), never in the repo. `/static/*` cache keys are taken after the
  strip, so caching still works.
- [ ] Verify: `https://<dist>.cloudfront.net/healthz` -> 403; `https://<dist>.cloudfront.net/_o/<secret>/healthz` ->
  200 (once B9 starts the app); `curl -m 5 http://<eip>:8710/` from the Oracle VM times out (not reachable
  directly); with the custom-origin fallback, a request to the origin without the header is 403.

### Task B9: Rehearsal (operator)

- [ ] Copy: on Oracle, `.venv/bin/python -c` SQLite online backup of `data/joblens.db` to
  `~/.hermes/cache/scratch/jl/joblens-backup.db` (no VACUUM while ingest runs); rsync it + `data/vectors` + `models`
  to `/srv/joblens/shared/` (Mumbai to Mumbai). Deploy HEAD with B5. Start `joblens-api` only (ingest/embed/purge/
  supa timers stay disabled on EC2 during rehearsal).
- [ ] Measure through CloudFront: S5 (`scripts/scorecard_measure.measure_s5` pointed at the CloudFront URL: p95 < 1 s,
  first feed < 10 s), the S7 walkthrough (`scripts/scorecard_cdp.py`) desktop + mobile with 0 console errors, memory
  (`systemctl show joblens-api -p MemoryCurrent`) idle and after 20 feeds, and one ingest group run with the API
  under load (no OOM; `journalctl -k | grep -i oom` empty). Two different `X-Vercel-Forwarded-For` values get separate
  trial counters.
- [ ] Record numbers in `docs/aws.md` (new). If p95 >= 1 s, tune (SQLite `cache_size`/`mmap_size`, warm-up) before
  cutover; do not cut over red.

### Task B10: Backups and alarms (operator)

- [ ] DLM policy `joblens-daily`: target tag `Backup=joblens-daily`, daily at 21:30Z, retain 7, copy tags; role
  `AWSDataLifecycleManagerDefaultRole`. Verify `aws dlm get-lifecycle-policies` shows ENABLED.
- [ ] CloudWatch alarm `joblens-system-check` on `StatusCheckFailed_System` (2 of 2 minutes) with action
  `arn:aws:automate:ap-south-1:ec2:recover`; alarm `joblens-cpu-surplus` on `CPUSurplusCreditsCharged > 0` for 6 h
  (notification by the existing budget email is not possible from CloudWatch without SNS: create SNS topic
  `joblens-alerts` with an email subscription to saumyadabi7@gmail.com; he confirms the subscription email once).

### Task B11: Cutover (operator; target by 4 Nov 08:00Z)

- [ ] T-30 min: Telegram note to Saumya. Run the full scorecard on Oracle for a baseline.
- [ ] On Oracle: stop the ingest/embed timers; set `JOBLENS_READ_ONLY=1` and restart the Oracle API (public writes
  503, reads OK). Final online backup -> rsync the delta (whole file) -> EC2.
- [ ] On EC2: enable and start all units including `joblens-supa`; run `joblens supa backfill` and `joblens supa
  verify`.
- [ ] Point Vercel at CloudFront: `joblens.ops.vercel.deploy_rewrite("https://<dist>.cloudfront.net/_o/<secret>")`
  via a new `joblens ops point-vercel <origin>` CLI (thin wrapper; add a test that it calls `deploy_rewrite` with the
  URL and never prints it); disable `joblens-proxy-sync.timer` on Oracle first so it cannot re-point Vercel at the
  tunnel.
- [ ] Verify public: `/healthz` 200 with EC2's schema version, `/`, `/jobs/sample`, `/demo` feed, upload of a
  fictional resume, save, tracker, Google sign-in handshake 302, `x-robots-tag` rules unchanged. Then stop the Oracle
  API, tunnel and uptime units (leave them installed, disabled). Clear `JOBLENS_READ_ONLY` on Oracle.
- [ ] Rollback (if needed within 7 days): start Oracle API + tunnel + proxy-sync; copy back user tables from EC2 (or
  `joblens supa restore --all`); proxy-sync re-points Vercel at the tunnel.

### Task B12: After the move (operator + code)

- [ ] Scorecard: rows that read production state (S4 DB sample, S9 uptime log, S10 ingest journal, S13 identities)
  read them over ssh from EC2 (`scripts/scorecard_measure.py`: a `PROD_HOST` setting; when set, run the read-only
  queries/journal reads via `ssh joblens-prod`). Tests for the command construction. S6/S7 still run from Oracle.
- [ ] Oracle watchdog: `joblens-watchdog.timer` (5 min) checks the public `/healthz`; after 3 consecutive failures
  sends one Telegram message via `~/.hermes/scripts/tg_send.py` (and one recovery message).
- [ ] Docs: rewrite `docs/deploy.md` for the new topology (keep the Oracle section as "standby"), `docs/aws.md`
  (ids, costs, runbook, rollback), RUNBOOK, and the `joblens-build` skill.
- [ ] After 7 stable days: scrub user tables from the Oracle copy (privacy), keep the job index for dev.
