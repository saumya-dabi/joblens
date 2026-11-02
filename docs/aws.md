# JobLens on AWS (Plan B)

Production moves from the Oracle VM + Cloudflare quick tunnel to one EC2 instance in Mumbai behind CloudFront. The
brand URL stays https://getjoblens.vercel.app: Vercel only rewrites every path to the CloudFront origin. Design:
`docs/superpowers/specs/2026-10-31-joblens-aws-supabase-redesign-design.md`.

## Topology

```
browser -> getjoblens.vercel.app (Vercel rewrite, adds X-Vercel-Forwarded-For)
        -> https://<CF_DOMAIN>/_o/<path secret>/...   (CloudFront function joblens-gate: strips the prefix, 403 otherwise)
        -> VPC origin (private) -> EC2 :8710 (uvicorn, origin-key lock: X-JobLens-Origin-Key, loopback exempt)
```

- Ids: `deploy/aws/resources.conf` (instance, volume, EIP, security group, DLM policy, SNS topic, VPC origin,
  CloudFront distribution). Region ap-south-1, instance t4g.large (2 vCPU Graviton, 8 GB), gp3 root volume.
- The app port is reachable only from the `CloudFront-VPCOrigins-Service-SG` group; `http://<EIP>:8710` from the
  internet does not answer.
- Secrets: `JOBLENS_ORIGIN_KEY` and `JOBLENS_VERCEL_PATH_SECRET` live in the operator's secrets file and the EC2 `.env`
  (pushed by the env sync, B6). They are never printed; scripts read them into unexported variables or curl config on
  stdin.
- Backups and alarms (B10): DLM policy `joblens-daily` (21:30Z, keep 7); CloudWatch alarms `joblens-system-check`
  (auto-recover), `joblens-instance-check`, `joblens-cpu-surplus`; SNS topic `joblens-alerts` (email confirmed).

## Deploy

`make deploy REF=<sha>` (scripts/deploy.sh): the sha must be on origin and the tree clean. It runs `make check` at that
sha, rsyncs an archive to `/srv/joblens/releases/<sha>`, reuses or builds the venv, backs up the DB when migrations are
pending, migrates, flips `/srv/joblens/current`, restarts the units, then runs the loopback health gate
(`deploy/aws/healthcheck.sh`: /healthz within 60 s, then /, /jobs/sample, /check each 200 within 60 s) and a CloudFront
`/healthz` check from the operator host. Any failure flips back to the previous release and re-checks it.

Known behaviour: the pre-migration backup copies the whole DB (8.7 GB, ~130 s) and evicts the page cache, so the
first start after it loads the job metadata cold (~70 s) and `/jobs/sample`'s first ranking can exceed the 60 s gate.
The deploy then rolls back cleanly; running the same `make deploy` again passes (cache warm). Seen on 2 Nov
(a8d1bfa: attempt 1 rolled back, attempt 2 deployed in 39 s).

## Rehearsal results (B9, 2 Nov 2026)

Data: SQLite online backup of the Oracle DB (8.7 GB, `PRAGMA quick_check` ok, 959,341 jobs) plus `data/vectors`,
`models` and the dead-board lists, copied Mumbai to Mumbai (`ops/copy_to_ec2.sh` in the plan-b SDD workspace; rsync
`-rlt`, because `-a` fails on group-owned files under `set -e`). Release 6db7b21, later a8d1bfa.

| Check | Target | Result |
| --- | --- | --- |
| Health through CloudFront | 200; wrong prefix 403 | /healthz, /, /jobs/sample, /check, /privacy, /connect, /terms 200; /demo 303; wrong prefix 403 |
| S5 first feed after start | < 10 s | 5.23 s idle; 3.01 s during an ingest run |
| S5 feed p95 | < 1 s | 0.026 s idle; 0.095 s during ingest (median 0.025 s), 0 errors |
| S7 walkthrough | desktop + mobile, 0 console errors | 1440x900 and 375x812: all 6 steps, 0 console errors (through a local Vercel-rewrite emulator, `ops/vercel_emu_proxy.py`, because root-relative assets cannot carry the secret prefix when hitting CloudFront directly) |
| Memory | fits 8 GB | API 1.44 GB idle, 1.47 GB after 20 feeds; 1.58-1.71 GB during ingest (peak 1.91 GB); ~5.8 GB free |
| Ingest under load | no OOM | `joblens-ingest@feeds` 10:35-10:51Z success (43.8 s CPU, 360 MB peak); `journalctl -k` OOM lines: 0 |
| Guest trial counters | separate per `X-Vercel-Forwarded-For` | two fictional IPs (203.0.113.41/.42) both started at 3 left; after one deep check from .41: .41 = 2, .42 = 3 |
| Real deep check on EC2 | finishes, cited | `/check` with the fictional sample resume: report finished in ~6 s, score 92, cited lines present, 0 invented numbers; provider gemini-flash-lite-latest after one rotation (gemini-3-flash-preview daily quota 429), ~1.7-2.0 s per call |

Verdict: green for cutover. Scripts: `ops/b9_measure.py` (health, S5, S7, memory) and `ops/b9_trial_deepcheck.py`
(trial counters + deep check), both in the plan-b SDD workspace; neither prints the path secret.

## Cutover (B11) runbook notes

- Telegram heads-up to the owner 30 min before.
- On Oracle: `systemctl disable --now` the ingest/embed/purge/proxy-sync timers (disable, so a reboot cannot restart
  them against the standby DB); set `JOBLENS_READ_ONLY=1` and restart the Oracle API (writes 503, reads OK).
- Final online backup, copy to EC2, `PRAGMA quick_check` on EC2 after the copy (skip it during the read-only window on
  Oracle; it takes ~24 min), then `cat joblens.db > /dev/null` on EC2 to warm the page cache before starting the API.
- Point Vercel at CloudFront with `joblens ops point-vercel <origin>` (never prints the origin).
- Supabase sync stays OFF at cutover (`joblens-supa` disabled, `JOBLENS_SUPA_RESTORE` unset) until the operator
  sequence in the Supabase audit's section 6 has run on EC2.
- Rollback within 7 days: start the Oracle API + tunnel + proxy-sync; copy user tables back from EC2; proxy-sync
  re-points Vercel at the tunnel.
