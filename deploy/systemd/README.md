# systemd units

Install (P2 ingestion timers). The P7 units (API, tunnel, proxy-sync, uptime, purge) and how to operate them:
see docs/deploy.md.

```bash
sudo cp deploy/systemd/joblens-ingest@.service deploy/systemd/joblens-ingest@*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now joblens-ingest@feeds.timer joblens-ingest@ats.timer joblens-ingest@workday.timer
systemctl list-timers 'joblens-*'
journalctl -u 'joblens-ingest@*' -n 50
```

Every unit has MemoryMax (workers 2G), runs niced with idle I/O, and wraps code under /home in
`/bin/bash -c 'exec ...'` because SELinux is enforcing.

Units that need secrets load the project `.env` through `python -m joblens.ops.envexec .env -- <cmd>`, not
`EnvironmentFile=`: SELinux does not let PID 1 read files under /home.

## Env push to EC2 (Plan B)

`joblens-envpush.timer` (every 2 min) runs `python -m joblens.ops.envpush` as opc. It renders the EC2 env from
`~/.hermes/.env` (allow-list in `joblens/ops/envpush.py`; `JOBLENS_SECRET_KEY` falls back to the project `.env`) and,
when its sha256 differs from the remote file, writes `/srv/joblens/shared/.env` (joblens:joblens, 0600) over ssh
(`ubuntu@<EIP>`, `~/.ssh/joblens_ec2`) as the joblens user (`sudo -u joblens`: root never acts on a path under
`/srv/joblens`, which joblens owns) and try-restarts `joblens-api` and `joblens-supa` (a unit not installed yet is
skipped). It logs key names only (journald, `logs/envpush.jsonl`). Not enabled by default; after review:

```bash
.venv/bin/python -m joblens.ops.envpush --dry-run    # key names that would be pushed; no ssh
sudo cp deploy/systemd/joblens-envpush.service deploy/systemd/joblens-envpush.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now joblens-envpush.timer
journalctl -u joblens-envpush -n 20
ssh -i ~/.ssh/joblens_ec2 ubuntu@<EIP> "sudo -u joblens cut -d= -f1 /srv/joblens/shared/.env"   # names only
```
