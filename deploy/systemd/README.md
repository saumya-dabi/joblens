# systemd units

Install (P2 ingestion timers; API and tunnel units arrive in P7):

```bash
sudo cp deploy/systemd/joblens-ingest@.service deploy/systemd/joblens-ingest@*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now joblens-ingest@feeds.timer joblens-ingest@ats.timer joblens-ingest@workday.timer
systemctl list-timers 'joblens-*'
journalctl -u 'joblens-ingest@*' -n 50
```

Every unit has MemoryMax (workers 2G), runs niced with idle I/O, and wraps code under /home in
`/bin/bash -c 'exec ...'` because SELinux is enforcing.
