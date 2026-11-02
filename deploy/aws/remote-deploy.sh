# shellcheck shell=bash
# JobLens remote deploy steps (Plan B, B5). Runs ON the EC2 host as the ssh user (ubuntu, in group joblens), piped
# by scripts/deploy.sh after deploy/aws/healthcheck.sh (which defines health_gate):
#
#   ssh joblens-prod 'JOBLENS_ROOT=/srv/joblens bash -s -- install <sha> <unit manifest>'
#   ... rollback <failed sha> <previous sha|none>      flip back, restart, re-run the local health gate
#   ... prune <new sha> <previous sha|none>             retention after a successful deploy
#
# install (the release dir was rsynced by deploy.sh, owned by ubuntu, group joblens via the setgid dirs, no group
# write: the app user cannot change its own code):
#   1. units-verify: copy each unit of <release>/deploy/aws/systemd into a private temp dir and check its sha256
#      against the manifest computed from `git archive` on the Oracle VM. Root installs only those verified copies,
#      so it never reads a path in the app user's tree and never installs a unit the app user could have edited.
#   2. venv: /srv/joblens/venvs/<sha256(requirements.txt)[:12]>, built once (python3 -m venv + pip install -r
#      requirements.txt) and marked .complete; reused while requirements.txt is unchanged. The project itself is not
#      pip-installed into a venv several releases share: a joblens-current.pth puts /srv/joblens/current on sys.path
#      and bin/joblens is a small wrapper (the units' `.venv/bin/joblens`); `python -m` from a release's cwd imports
#      that release first. <release>/.venv links to it.
#   3. links: data, models, logs, .cache, .env -> /srv/joblens/shared/<name>. The release's tracked data/ (shipped
#      as .tracked-data) is synced into shared/data as joblens first; seeds/dead/ (appended by ingest at runtime) is
#      only seeded where missing. The env file itself is never created, copied or touched (B6 owns it).
#   4. migrations: `joblens migrate --dry-run` (as joblens, through envexec and the shared env). If any are
#      pending, the DB is backed up with sqlite3's online backup API from the release venv to
#      shared/backups/pre-<sha>.db (newest 2 kept). The app applies migrations itself at startup.
#   5. units: install (root, 0644) the verified copies that differ from /etc/systemd/system, daemon-reload when any
#      did, enable joblens-api if needed. Timers and joblens-supa are never enabled or started here.
#   6. flip current atomically (ln -sfn + mv -T), restart joblens-api, try-restart joblens-supa (exit 5 = not
#      installed: skipped), run the local health gate. On failure: back to the previous release, restart, gate
#      again; first deploy: stop joblens-api. Exit 3.
# Exit codes: 0 ok; 1 failed before the flip (nothing changed); 3 health gate failed (rolled back or stopped).
# Root (sudo -n) runs only `install` into the unit dir and systemctl. Machine-readable lines: PREVIOUS=,
# FAILED_CHECK= (healthcheck.sh), ROLLBACK=. Overridable for tests: JOBLENS_ROOT, JOBLENS_UNIT_DIR, JOBLENS_PYTHON.
set -euo pipefail
umask 027

ROOT=${JOBLENS_ROOT:-/srv/joblens}
UNIT_DIR=${JOBLENS_UNIT_DIR:-/etc/systemd/system}
PYTHON=${JOBLENS_PYTHON:-python3}
APP_USER=joblens
API=joblens-api
SUPA=joblens-supa
KEEP_RELEASES=5
KEEP_BACKUPS=2
NOT_INSTALLED_RC=5
SHARED_LINKS=(data models logs .cache .env)
STAGED_UNITS=""

say() { printf '%s\n' "$*"; }
die() {
  printf 'remote: %s\n' "$*" >&2
  exit 1
}
as_app() { sudo -n -u "$APP_USER" "$@"; }
as_root() { sudo -n "$@"; }
cleanup() { if [ -n "$STAGED_UNITS" ]; then rm -rf -- "$STAGED_UNITS"; fi; }
trap cleanup EXIT

step() {
  local name=$1 t0=$SECONDS
  shift
  "$@"
  say "step $name ok ($((SECONDS - t0))s)"
}

valid_sha() { [[ $1 =~ ^[0-9a-f]{40}$ ]] || die "not a commit sha: $1"; }

current_target() {
  local t
  t=$(readlink "$ROOT/current" 2>/dev/null) || return 0
  basename "$t"
}

flip() {
  local target=$ROOT/releases/$1
  ln -sfn "$target" "$ROOT/current.tmp" && mv -T "$ROOT/current.tmp" "$ROOT/current"
}

verify_units() {
  local rel=$1 manifest=$2 entry name want got n=0 entries
  local src=$rel/deploy/aws/systemd
  STAGED_UNITS=$(mktemp -d)
  IFS=, read -r -a entries <<<"$manifest"
  for entry in "${entries[@]}"; do
    name=${entry%%=*}
    want=${entry#*=}
    [[ $name =~ ^joblens-[A-Za-z0-9@._-]+\.(service|timer)$ ]] || die "bad unit name in manifest: $name"
    [[ $want =~ ^[0-9a-f]{64}$ ]] || die "bad sha256 for $name in manifest"
    [ -f "$src/$name" ] && [ ! -L "$src/$name" ] || die "unit $name missing from the release"
    cp -- "$src/$name" "$STAGED_UNITS/$name"
    got=$(sha256sum <"$STAGED_UNITS/$name")
    got=${got%% *}
    [ "$got" = "$want" ] || die "unit $name differs from the git tree (sha256 mismatch); refusing to install it"
    n=$((n + 1))
  done
  [ "$(find "$src" -mindepth 1 -maxdepth 1 | wc -l)" -eq "$n" ] || die "the release holds unit files not in the manifest"
  say "units verified: $n"
}

venv_site() { "$1/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])'; }

ensure_venv() {
  local rel=$1 hash v site
  hash=$(sha256sum <"$rel/requirements.txt")
  hash=${hash:0:12}
  v=$ROOT/venvs/$hash
  if [ -f "$v/.complete" ]; then
    say "venv $hash reused"
  else
    if [ -e "$v" ]; then rm -rf -- "$v"; fi # an interrupted build
    "$PYTHON" -m venv "$v"
    "$v/bin/python" -m pip install -q -U pip
    "$v/bin/python" -m pip install -q -r "$rel/requirements.txt"
    site=$(venv_site "$v")
    printf '%s\n' "$ROOT/current" >"$site/joblens-current.pth"
    cat >"$v/bin/joblens" <<EOF
#!$v/bin/python
import sys

from joblens.cli import main

sys.exit(main())
EOF
    chmod 750 "$v/bin/joblens"
    : >"$v/.complete"
    say "venv $hash built"
  fi
  ln -sfn "$v" "$rel/.venv"
}

link_shared() {
  local rel=$1 name
  if [ -d "$rel/.tracked-data" ]; then
    as_app rsync -rlt --exclude=/seeds/dead/ "$rel/.tracked-data/" "$ROOT/shared/data/"
    if [ -d "$rel/.tracked-data/seeds/dead" ]; then
      as_app mkdir -p "$ROOT/shared/data/seeds/dead"
      as_app rsync -rlt --ignore-existing "$rel/.tracked-data/seeds/dead/" "$ROOT/shared/data/seeds/dead/"
    fi
  fi
  for name in "${SHARED_LINKS[@]}"; do
    if [ -e "$rel/$name" ] && [ ! -L "$rel/$name" ]; then die "the release carries $name; it must come from shared/"; fi
    ln -sfn "$ROOT/shared/$name" "$rel/$name"
  done
}

backup_db() {
  local py=$1 db=$2 sha=$3 old
  local dest=$ROOT/shared/backups/pre-$sha.db
  as_app "$py" - "$db" "$dest" <<'PY'
import os
import sqlite3
import sys
from urllib.parse import quote

os.umask(0o027)
src, dest = sys.argv[1], sys.argv[2]
tmp = dest + ".tmp"
source = sqlite3.connect(f"file:{quote(src)}?mode=ro", uri=True)
target = sqlite3.connect(tmp)
with target:
    source.backup(target)
target.close()
source.close()
os.replace(tmp, dest)
PY
  say "backup $dest"
  # newest KEEP_BACKUPS pre-*.db stay (names are pre-<sha>.db, so ls output is safe to read)
  # shellcheck disable=SC2012
  while IFS= read -r old; do
    [ -n "$old" ] || continue
    as_app rm -f -- "$ROOT/shared/backups/$old"
    say "backup pruned $old"
  done < <(cd "$ROOT/shared/backups" && ls -1t -- pre-*.db 2>/dev/null | tail -n +$((KEEP_BACKUPS + 1)))
}

check_migrations() {
  local rel=$1 sha=$2 py=$1/.venv/bin/python out parsed db pending
  out=$(cd "$rel" && as_app "$py" -m joblens.ops.envexec "$ROOT/shared/.env" -- "$py" -m joblens.cli migrate --dry-run) ||
    die "joblens migrate --dry-run failed"
  parsed=$(printf '%s\n' "$out" | tail -n 1 | "$py" -c '
import json, sys
d = json.loads(sys.stdin.read())
print(d["db"])
print(",".join(str(int(v)) for v in d["pending"]))
') || die "could not read the migrate --dry-run output"
  db=$(printf '%s\n' "$parsed" | sed -n 1p)
  pending=$(printf '%s\n' "$parsed" | sed -n 2p)
  if [ -z "$pending" ]; then
    say "migrations: none pending"
  elif ! as_app test -f "$db"; then
    say "pending migrations [$pending], no database yet: nothing to back up"
  else
    say "pending migrations [$pending]: backing up the database"
    backup_db "$py" "$db" "$sha"
  fi
}

install_units() {
  local f name changed=0
  for f in "$STAGED_UNITS"/*; do
    name=${f##*/}
    if ! cmp -s -- "$f" "$UNIT_DIR/$name"; then
      as_root install -m 644 "$f" "$UNIT_DIR/$name"
      say "unit $name installed"
      changed=1
    fi
  done
  if [ "$changed" = 1 ]; then as_root systemctl daemon-reload; else say "units unchanged"; fi
  if ! systemctl --quiet is-enabled "$API" 2>/dev/null; then
    as_root systemctl enable "$API"
    say "$API enabled"
  fi
}

restart_units() {
  local rc=0 s=0
  as_root systemctl restart "$API" || {
    say "restart $API FAILED"
    rc=1
  }
  as_root systemctl try-restart "$SUPA" || s=$?
  case $s in
    0) say "$SUPA try-restart ok" ;;
    "$NOT_INSTALLED_RC") say "$SUPA not installed: skipped" ;;
    *) say "WARNING: $SUPA try-restart exit $s" ;;
  esac
  return "$rc"
}

# rollback_to <previous sha or empty> <failed sha>: 0 when the restored release passes the health gate.
rollback_to() {
  local prev=$1 failed=$2
  if [ -z "$prev" ]; then
    as_root systemctl stop "$API" || true
    say "ROLLBACK=none first deploy: $API stopped"
    return 1
  fi
  if [ "$prev" = "$failed" ]; then
    say "ROLLBACK=none $failed was already live: nothing to roll back to"
    return 1
  fi
  [ -d "$ROOT/releases/$prev" ] || {
    say "ROLLBACK=none previous release $prev is gone"
    return 1
  }
  flip "$prev"
  say "flip: current -> $prev (rollback)"
  restart_units || true
  if health_gate; then
    say "ROLLBACK=ok $prev"
    return 0
  fi
  say "ROLLBACK=unhealthy $prev"
  return 1
}

cmd_install() {
  local sha=${1:-} manifest=${2:-} rel prev
  valid_sha "$sha"
  rel=$ROOT/releases/$sha
  [ -d "$rel" ] || die "release $rel is missing"
  say "release $sha"
  step units-verify verify_units "$rel" "$manifest"
  step venv ensure_venv "$rel"
  step links link_shared "$rel"
  step migrations check_migrations "$rel" "$sha"
  step units install_units
  prev=$(current_target)
  flip "$sha"
  touch "$rel" # release age for retention
  say "PREVIOUS=${prev:-none}"
  say "flip: current -> $sha (previous: ${prev:-none})"
  local t0=$SECONDS
  restart_units || true
  say "step restart ok ($((SECONDS - t0))s)"
  t0=$SECONDS
  if health_gate; then
    say "step health ok ($((SECONDS - t0))s)"
    return 0
  fi
  say "step health FAILED ($((SECONDS - t0))s)"
  rollback_to "$prev" "$sha" || true
  return 3
}

cmd_rollback() {
  local failed=${1:-} prev=${2:-}
  valid_sha "$failed"
  [ "$prev" = none ] && prev=""
  [ -z "$prev" ] || valid_sha "$prev"
  rollback_to "$prev" "$failed"
}

cmd_prune() {
  local new=${1:-} prev=${2:-} cur d v link n=0
  valid_sha "$new"
  [ "$prev" = none ] && prev=""
  cur=$(current_target)
  local -A keep=() used=()
  while IFS= read -r d; do
    [[ $d =~ ^[0-9a-f]{40}$ ]] || continue
    if ((n < KEEP_RELEASES)); then keep[$d]=1; fi
    n=$((n + 1))
  done < <(cd "$ROOT/releases" && ls -1t)
  for d in "$new" "$prev" "$cur"; do if [ -n "$d" ]; then keep[$d]=1; fi; done
  for d in "$ROOT"/releases/*; do
    [ -d "$d" ] || continue
    if [ -z "${keep[${d##*/}]:-}" ]; then
      rm -rf -- "$d" 2>/dev/null || as_app rm -rf -- "$d"
      say "pruned release ${d##*/}"
    fi
  done
  for d in "${!keep[@]}"; do
    if link=$(readlink "$ROOT/releases/$d/.venv" 2>/dev/null); then used[${link##*/}]=1; fi
  done
  for v in "$ROOT"/venvs/*; do
    [ -d "$v" ] || continue
    if [ -z "${used[${v##*/}]:-}" ]; then
      rm -rf -- "$v" 2>/dev/null || as_app rm -rf -- "$v"
      say "pruned venv ${v##*/}"
    fi
  done
  say "releases kept: $(find "$ROOT/releases" -mindepth 1 -maxdepth 1 -type d | wc -l)"
}

main() {
  exec </dev/null # the script itself arrived on stdin: nothing below may read the rest of it
  local cmd=${1:-}
  shift || true
  case $cmd in
    install) cmd_install "$@" ;;
    rollback) cmd_rollback "$@" ;;
    prune) cmd_prune "$@" ;;
    health) health_gate ;;
    *) die "usage: remote-deploy.sh install <sha> <manifest> | rollback <sha> <prev> | prune <sha> <prev> | health" ;;
  esac
}

main "$@"
