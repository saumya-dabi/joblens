# AWS EC2 production: catalog backup to S3

Production runs on one EC2 host (`joblens-prod`, Ubuntu, ap-south-1), app root `/srv/joblens`
(`current -> releases/<sha>`, `shared/{data,logs,.env,backups}`). How a release gets there: [deploy.md](deploy.md) and
`scripts/deploy.sh` / `deploy/aws/remote-deploy.sh`. The cutover itself: [cutover-runbook.md](cutover-runbook.md).

Data split (owner, INBOX 2026-11-03): signed-in user data is durable in Supabase (`joblens-supa`); the job catalog
(`shared/data/joblens.db`, ~8.7 GB SQLite in WAL mode written by the ingest timers, plus `shared/data/vectors/`
~540 MB and `shared/data/seeds/dead/`) lives only on the EC2 disk and is backed up to S3 every night.

## Nightly backup: `joblens-s3backup.timer`

| | |
|---|---|
| Timer | `deploy/aws/systemd/joblens-s3backup.timer`: `OnCalendar=*-*-* 21:30:00 UTC` (03:00 IST), `RandomizedDelaySec=600`, `Persistent=true`. Ends long before the Workday ingest (00:30Z), which keeps Workday's weekly maintenance window clear |
| Service | `joblens-s3backup.service`: oneshot as `joblens` through `joblens.ops.envexec`, `Nice=15`, `CPUWeight=10`, idle I/O, `MemoryMax=600M`, `TimeoutStartSec=3h` |
| Command | `joblens ops s3-backup [--dry-run] [--bucket B] [--prefix catalog/]` (`joblens/ops/s3backup.py`) |
| Bucket | `joblens-backups-788575282739` (private, SSE-S3, lifecycle: objects under `catalog/` expire after 7 days) |
| Credentials | the instance role `joblens-ec2-role` through IMDSv2 (botocore's default chain). No keys in `.env`; nothing is printed |

One run:

1. Clears temp files a killed run left (`shared/backups/s3backup-*`; the deploy's `pre-<sha>.db` are not touched) and
   refuses with **exit 2** unless `shared/backups` has at least db + wal + 1 GB free.
2. Snapshot with sqlite3's online backup API in one step, the live DB opened `mode=ro` (the ingest timers keep
   writing), into a temp file in `shared/backups` (same filesystem). The snapshot is switched to `journal_mode=DELETE`.
3. `PRAGMA quick_check` on the snapshot (never on the live DB). Anything but `ok`: nothing is uploaded, **exit 1**.
4. Streams the snapshot through gzip into a multipart upload (64 MB parts):
   `s3://joblens-backups-788575282739/catalog/YYYY-MM-DD/joblens.db.gz` (UTC date). The temp snapshot is deleted.
5. Streams a tar.gz of `vectors/` and `seeds/dead/` (no `*.tmp`) to `catalog/YYYY-MM-DD/vectors.tar.gz`.
6. Writes `catalog/YYYY-MM-DD/manifest.json` last: sizes, sha256 of the uncompressed snapshot (and of each .gz),
   `user_version`, schema version, jobs count, the release sha (`readlink /srv/joblens/current`). **A dated prefix
   without `manifest.json` is an incomplete backup.**
7. On any failure the temp snapshot is deleted and an unfinished multipart upload is aborted (also on SIGTERM).

It prints one JSON line (journald) and appends it to `logs/s3backup.jsonl`. Exit 0 ok, 1 failed, 2 refused.
Re-running on the same UTC day overwrites that day's objects.

### Enabling the timer (one time)

`remote-deploy.sh` installs every unit file of `deploy/aws/systemd` (sha256 manifest from `scripts/deploy.sh`) but
never enables or starts a timer. The cutover runbook's "Start EC2 units" step enables `joblens-s3backup.timer` with
the others. On a host that was already cut over before this unit existed, after the deploy that ships it:

```bash
ssh joblens-prod 'sudo systemctl enable --now joblens-s3backup.timer && systemctl list-timers joblens-s3backup.timer --no-pager'
```

Check a run without waiting for the night (snapshot + quick_check + compression, no upload):

```bash
ssh joblens-prod 'cd /srv/joblens/current && sudo -u joblens .venv/bin/python -m joblens.ops.envexec /srv/joblens/shared/.env -- .venv/bin/joblens ops s3-backup --dry-run'
ssh joblens-prod 'sudo systemctl start joblens-s3backup; journalctl -u joblens-s3backup -n 5 --no-pager'   # a real run
```

### Restore

On the EC2 host, with the API and the ingest/embed timers stopped (no AWS CLI there; botocore is in the venv):

```bash
D=2026-11-03   # the newest day that has a manifest.json
cd /srv/joblens/current && sudo -u joblens .venv/bin/python - "$D" <<'PY'
import sys, botocore.session
s3 = botocore.session.get_session().create_client("s3", region_name="ap-south-1")
for name in ("manifest.json", "joblens.db.gz", "vectors.tar.gz"):
    body = s3.get_object(Bucket="joblens-backups-788575282739", Key=f"catalog/{sys.argv[1]}/{name}")["Body"]
    with open(f"/srv/joblens/shared/backups/restore-{name}", "wb") as fh:
        for chunk in iter(lambda: body.read(8 << 20), b""):
            fh.write(chunk)
PY
cd /srv/joblens/shared/backups
gunzip -c restore-joblens.db.gz > restore-joblens.db && sha256sum restore-joblens.db   # = manifest db.sha256
sqlite3 restore-joblens.db 'PRAGMA quick_check'
# then move it over shared/data/joblens.db (remove the old -wal/-shm) and untar vectors.tar.gz into shared/data/
```
