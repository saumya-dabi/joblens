#!/usr/bin/env bash
# B11 cutover data copy: Oracle backup -> EC2 /srv/joblens/shared (Mumbai -> Mumbai). Moved into the repo from the
# plan-b scratch ops/ (review M1).
# - EC2 joblens-api is stopped during the swap; the new DB lands as joblens.db.incoming and is renamed in place;
#   stale -wal/-shm of the old DB are removed first (a leftover WAL would be replayed into the new file).
# - No root file operation under /srv/joblens (ubuntu is in group joblens; dirs are setgid 2775); sudo only for
#   systemctl.
# - --no-start: leave joblens-api stopped (the cutover runs quick_check on EC2 first, then warms the page cache and
#   starts it: runbook, ruling B11-R1). Without it: warm the cache, start, and retry /healthz up to 10 x 15 s.
# Usage: copy_to_ec2.sh [--no-start] [BACKUP_DB]
set -euo pipefail
START=1
if [ "${1:-}" = "--no-start" ]; then START=0; shift; fi
SRC_DB=${1:-$HOME/.hermes/cache/scratch/jl/joblens-backup.db}
SH=/srv/joblens/shared
J=${JOBLENS_DIR:-/home/opc/projects/joblens}
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 joblens-prod)
[ -s "$SRC_DB" ] || { echo "no backup at $SRC_DB" >&2; exit 1; }
t0=$(date +%s)
echo "[copy] stop EC2 joblens-api"
"${SSH[@]}" 'sudo systemctl stop joblens-api; systemctl is-active joblens-api || true'
echo "[copy] rsync DB ($(du -h "$SRC_DB" | cut -f1))"
rsync -W --partial --chmod=F664 --info=stats1 -e "ssh -o BatchMode=yes -o ServerAliveInterval=15" \
  "$SRC_DB" "joblens-prod:$SH/data/joblens.db.incoming"
echo "[copy] swap DB on EC2"
"${SSH[@]}" "set -e; cd $SH/data; rm -f joblens.db-wal joblens.db-shm; mv -f joblens.db.incoming joblens.db; ls -la joblens.db*"
echo "[copy] rsync vectors + dead lists"
rsync -rlt --delete --chmod=D2775,F664 --info=stats1 -e "ssh -o BatchMode=yes" "$J/data/vectors/" "joblens-prod:$SH/data/vectors/"
rsync -rlt --chmod=D2775,F664 -e "ssh -o BatchMode=yes" "$J/data/seeds/dead/" "joblens-prod:$SH/data/seeds/dead/"
if [ "$START" = 1 ]; then
  echo "[copy] warm page cache, start EC2 joblens-api (B11-R1)"
  "${SSH[@]}" "cat $SH/data/joblens.db > /dev/null; cat $SH/data/vectors/* > /dev/null 2>&1 || true
sudo systemctl start joblens-api
for i in \$(seq 1 10); do
  c=\$(curl -s -m 60 -o /dev/null -w '%{http_code}' http://127.0.0.1:8710/healthz || true)
  echo \"local /healthz try \$i: \$c\"; [ \"\$c\" = 200 ] && exit 0; sleep 15
done; exit 1"
fi
echo "[copy] done in $(( $(date +%s) - t0 )) s"
