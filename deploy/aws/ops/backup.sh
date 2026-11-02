#!/usr/bin/env bash
# B11 cutover (Plan B): consistent online backup of the live JobLens DB on the Oracle VM. One-step SQLite backup = one
# snapshot; WAL lets the (read-only) API keep reading. Never VACUUM here. Moved into the repo from the plan-b scratch
# ops/ so the runbook does not depend on an untracked worktree (review M1).
#   QUICK_CHECK=0  skip PRAGMA quick_check (the cutover runs it on EC2 after the copy: shorter read-only window)
#   JOBLENS_DIR    live checkout (default /home/opc/projects/joblens); PY: its python (default $JOBLENS_DIR/.venv/bin/python)
# Usage: backup.sh [OUT_DB]   (default ~/.hermes/cache/scratch/jl/joblens-backup.db)
set -euo pipefail
JOBLENS_DIR=${JOBLENS_DIR:-/home/opc/projects/joblens}
PY=${PY:-$JOBLENS_DIR/.venv/bin/python}
QUICK_CHECK=${QUICK_CHECK:-1}
OUT=${1:-$HOME/.hermes/cache/scratch/jl/joblens-backup.db}
mkdir -p "$(dirname "$OUT")"
cd "$JOBLENS_DIR"
rm -f "${OUT:?}.tmp"
start=$(date +%s)
"$PY" - "$OUT.tmp" <<'PYEOF'
import sqlite3, sys
src = sqlite3.connect("file:data/joblens.db?mode=ro", uri=True, timeout=60)
dst = sqlite3.connect(sys.argv[1])
src.backup(dst)  # pages=-1: one step, one consistent snapshot
dst.execute("PRAGMA journal_mode=DELETE")
dst.close(); src.close()
PYEOF
"$PY" - "$OUT.tmp" "$QUICK_CHECK" <<'PYEOF'
import sqlite3, sys
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
if sys.argv[2] != "0":
    print("quick_check:", c.execute("PRAGMA quick_check").fetchone()[0])
else:
    print("quick_check skipped (run it on EC2)")
print("schema:", c.execute("select max(version) from schema_migrations").fetchone()[0])
print("jobs:", c.execute("select count(*) from jobs").fetchone()[0])
PYEOF
mv "$OUT.tmp" "$OUT"
ls -la "$OUT"
echo "backup done in $(( $(date +%s) - start )) s"
