#!/usr/bin/env bash
# JobLens deploy to the EC2 host (Plan B, B5). Runs on the Oracle VM from a clean checkout:
#
#   scripts/deploy.sh <ref>        (or: make deploy REF=<ref>)
#
# Exit 0 deployed and healthy; 2 refused by the pre-flight (nothing reached EC2); 1 failed: either before the flip
# (nothing changed) or at a health gate, in which case the previous release is serving again (first deploy:
# joblens-api is stopped). The last line says which check failed.
#
# Pre-flight (exit 2 with the reason): tracked files clean here; <ref> resolves to a commit contained in an origin
# remote-tracking branch (after `git fetch origin`); JOBLENS_VERCEL_PATH_SECRET is set in the secrets file and
# CF_DOMAIN in deploy/aws/resources.conf; `make check` green at that commit, run in a throwaway detached worktree
# under .cache/deploy/ (this checkout's .venv and models linked in), stamped .cache/deploy/checked/<sha>; a stamp
# younger than 2 h skips the re-run. There is no way to skip the check.
#
# Then: `git archive <sha>` -> rsync to /srv/joblens/releases/<sha>/ as the ssh user (tracked data/ travels as
# .tracked-data), and deploy/aws/remote-deploy.sh (after healthcheck.sh) piped over `ssh ... bash -s` does the rest
# on EC2: venv, shared links, migration backup, units, atomic flip, restart, local health gate, rollback. After the
# local gate passes, this script checks https://<CF_DOMAIN>/_o/<path secret>/healthz (200 required, retried for
# JOBLENS_CF_TIMEOUT s, default 60); a failure rolls back like a local one. Finally old releases/venvs are pruned.
#
# The path secret is read from the secrets file into an unexported variable. It is handed to curl through its
# config on stdin (never argv), never printed, never logged and never sent to EC2 (curl's own stderr is dropped).
#
# Every step prints its name and duration; a JSON summary line goes to logs/deploy.jsonl. Overridable (tests):
# JOBLENS_DEPLOY_HOST (ssh host, default joblens-prod), JOBLENS_ROOT (/srv/joblens), JOBLENS_SECRETS_FILE
# (~/.hermes/.env), JOBLENS_CF_TIMEOUT, JOBLENS_CF_INTERVAL; remote-only knobs reach the fake ssh's environment.
set -euo pipefail
umask 022

usage() {
  echo "usage: scripts/deploy.sh <ref>" >&2
  exit 2
}
[ $# -eq 1 ] && [ -n "$1" ] || usage
REF=$1

# The path secret must never reach a child's environment (ssh, rsync, make), even if the calling shell exports it.
unset JOBLENS_VERCEL_PATH_SECRET
PATH_SECRET=""

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && git rev-parse --show-toplevel)
AWS_DIR=$REPO/deploy/aws
HOST=${JOBLENS_DEPLOY_HOST:-joblens-prod}
ROOT=${JOBLENS_ROOT:-/srv/joblens}
SECRETS_FILE=${JOBLENS_SECRETS_FILE:-$HOME/.hermes/.env}
RESOURCES=$AWS_DIR/resources.conf
CF_TIMEOUT=${JOBLENS_CF_TIMEOUT:-60}
CF_INTERVAL=${JOBLENS_CF_INTERVAL:-5}
CACHE=$REPO/.cache/deploy
STAMP_MAX_MINUTES=120
SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15)
SHARED_LINKS=(models logs .cache .env .venv)
SHORT=""
SHA=""
WORKTREE=""
STAGE=""
T_START=$SECONDS

log() { printf '[deploy %s] %s\n' "${SHORT:-preflight}" "$*"; }
refuse() {
  printf 'deploy: refused: %s\n' "$*" >&2
  exit 2
}
summary() { # summary <result> <failed check>
  mkdir -p "$REPO/logs"
  printf '{"ts":"%s","sha":"%s","ref":"%s","result":"%s","failed_check":"%s","seconds":%d}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$SHA" "${REF//\"/}" "$1" "${2//\"/}" "$((SECONDS - T_START))" \
    >>"$REPO/logs/deploy.jsonl"
}
fail() { # fail <result> <message>
  summary "$1" "$2"
  printf 'deploy FAILED (%s): %s\n' "$SHORT" "$2" >&2
  exit 1
}
cleanup() {
  if [ -n "$WORKTREE" ] && [ -d "$WORKTREE" ]; then git -C "$REPO" worktree remove --force "$WORKTREE" >/dev/null 2>&1 || rm -rf -- "$WORKTREE"; fi
  if [ -n "$STAGE" ]; then rm -rf -- "$STAGE"; fi
  git -C "$REPO" worktree prune >/dev/null 2>&1 || true
}
trap cleanup EXIT

# --- pre-flight -----------------------------------------------------------------------------------------------------

read_path_secret() {
  [ -r "$SECRETS_FILE" ] || refuse "secrets file $SECRETS_FILE is not readable (JOBLENS_VERCEL_PATH_SECRET)"
  local line value="" key=JOBLENS_VERCEL_PATH_SECRET
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line%$'\r'}
    line=${line#"${line%%[![:space:]]*}"}
    line=${line#export }
    case $line in "$key="*) value=${line#"$key="} ;; esac
  done <"$SECRETS_FILE"
  value=${value%"${value##*[![:space:]]}"}
  if [ ${#value} -ge 2 ] && { [[ $value == \'*\' ]] || [[ $value == \"*\" ]]; }; then value=${value:1:${#value}-2}; fi
  [[ $value =~ ^[A-Za-z0-9._~-]+$ ]] ||
    refuse "JOBLENS_VERCEL_PATH_SECRET is missing from $SECRETS_FILE or not URL-path safe (value not shown)"
  PATH_SECRET=$value
}

read_cf_domain() {
  CF_DOMAIN=$(sed -n 's/^CF_DOMAIN=//p' "$RESOURCES" 2>/dev/null | tail -n 1)
  [[ $CF_DOMAIN =~ ^[a-z0-9.-]+$ ]] || refuse "CF_DOMAIN is missing from $RESOURCES"
}

run_check() {
  local stamp=$CACHE/checked/$SHA logfile=$CACHE/check-$SHA.log t0=$SECONDS l
  if [ -f "$stamp" ] && [ -n "$(find "$stamp" -mmin -"$STAMP_MAX_MINUTES")" ]; then
    log "make check: green stamp younger than 2 h, not re-run"
    return 0
  fi
  WORKTREE=$CACHE/check-$SHA
  git -C "$REPO" worktree remove --force "$WORKTREE" >/dev/null 2>&1 || rm -rf -- "$WORKTREE"
  git -C "$REPO" worktree add --quiet --detach "$WORKTREE" "$SHA"
  for l in .venv models; do
    if [ -e "$REPO/$l" ]; then ln -sfn "$(readlink -f "$REPO/$l")" "$WORKTREE/$l"; fi
  done
  log "make check at $SHORT (log: $logfile)"
  if ! env -u JOBLENS_DB_PATH -u JOBLENS_ORIGIN_KEY -u JOBLENS_READ_ONLY -u JOBLENS_REQUIRE_SECRET -u REF -u MAKEFLAGS -u MFLAGS \
    make -C "$WORKTREE" check >"$logfile" 2>&1 </dev/null; then
    tail -n 15 "$logfile" >&2 || true
    refuse "make check failed at $SHA (log: $logfile)"
  fi
  git -C "$REPO" worktree remove --force "$WORKTREE"
  WORKTREE=""
  mkdir -p "$CACHE/checked"
  : >"$stamp"
  log "make check ok ($((SECONDS - t0))s)"
}

cd "$REPO"
mkdir -p "$CACHE"
exec 9>"$CACHE/lock"
flock -n 9 || refuse "another deploy is running (lock $CACHE/lock)"

[ -z "$(git status --porcelain --untracked-files=no)" ] ||
  refuse "tracked files are modified in $REPO (commit or stash them first)"
git fetch --quiet origin </dev/null || refuse "git fetch origin failed"
SHA=$(git rev-parse --verify --quiet "$REF^{commit}") || refuse "ref $REF does not resolve to a commit"
SHORT=${SHA:0:12}
git branch -r --contains "$SHA" --format='%(refname:short)' | grep -q '^origin/' ||
  refuse "$SHA is not on any origin branch (push it first)"
read_path_secret
read_cf_domain
run_check
log "pre-flight ok: $SHA ($REF)"

# --- release build + remote steps -----------------------------------------------------------------------------------

remote() { # remote <command> <args...>: healthcheck.sh + remote-deploy.sh over ssh, args quoted for the login shell
  local cmd a
  cmd="JOBLENS_ROOT=$(printf %q "$ROOT") bash -s --"
  for a in "$@"; do cmd+=" $(printf %q "$a")"; done
  # shellcheck disable=SC2029 # client-side expansion is the point: $cmd was built and %q-quoted above
  { printf 'JOBLENS_HEALTH_LIB=1\n'; cat "$AWS_DIR/healthcheck.sh" "$AWS_DIR/remote-deploy.sh"; } |
    ssh "${SSH_OPTS[@]}" "$HOST" "$cmd"
}

cf_check() { # sets CF_CODE; the URL (with the path secret) goes to curl as config on stdin
  local deadline=$((SECONDS + CF_TIMEOUT))
  while :; do
    CF_CODE=$(printf 'url = "https://%s/_o/%s/healthz"\n' "$CF_DOMAIN" "$PATH_SECRET" |
      curl -sS -o /dev/null -w '%{http_code}' --max-time 15 -K - 2>/dev/null) || true
    CF_CODE=${CF_CODE:-000}
    [ "$CF_CODE" = 200 ] && return 0
    ((SECONDS >= deadline)) && return 1
    sleep "$CF_INTERVAL"
  done
}

t0=$SECONDS
STAGE=$CACHE/stage-$SHA
rm -rf -- "$STAGE"
mkdir -p "$STAGE"
git archive --format=tar "$SHA" | tar -x -C "$STAGE"
if [ -d "$STAGE/data" ]; then mv "$STAGE/data" "$STAGE/.tracked-data"; fi
for l in "${SHARED_LINKS[@]}"; do
  if [ -e "$STAGE/$l" ] || [ -L "$STAGE/$l" ]; then fail failed "the commit tracks $l, which must come from shared/"; fi
done
MANIFEST=""
for f in "$STAGE"/deploy/aws/systemd/*; do
  h=$(sha256sum <"$f")
  MANIFEST+="${MANIFEST:+,}${f##*/}=${h%% *}"
done
log "archive ok ($((SECONDS - t0))s)"

t0=$SECONDS
rsync -rlt --perms --chmod=Dg+s,g+rX,g-w,o-rwx --delete \
  --exclude=/data --exclude=/models --exclude=/logs --exclude=/.cache --exclude=/.env --exclude=/.venv \
  -e "ssh ${SSH_OPTS[*]}" "$STAGE/" "$HOST:$ROOT/releases/$SHA/" </dev/null ||
  fail failed "rsync to $HOST:$ROOT/releases/$SHA failed; nothing changed"
log "rsync ok ($((SECONDS - t0))s)"
rm -rf -- "$STAGE"
STAGE=""

OUT=$CACHE/remote-$SHA.out
t0=$SECONDS
set +e
remote install "$SHA" "$MANIFEST" 2>&1 | tee "$OUT"
rc=${PIPESTATUS[0]}
set -e
PREV=$(sed -n 's/^PREVIOUS=//p' "$OUT" | tail -n 1)
FAILED_CHECK=$(sed -n 's/^FAILED_CHECK=//p' "$OUT" | head -n 1)
ROLLBACK=$(sed -n 's/^ROLLBACK=//p' "$OUT" | tail -n 1)
case $rc in
  0) log "remote install + local health gate ok ($((SECONDS - t0))s)" ;;
  3)
    case $ROLLBACK in
      ok*) fail rolled_back "local health gate failed (${FAILED_CHECK:-unknown}); rolled back to ${PREV:0:12}, serving again" ;;
      none\ first*) fail stopped "local health gate failed (${FAILED_CHECK:-unknown}); first deploy: joblens-api stopped" ;;
      *) fail rollback_failed "local health gate failed (${FAILED_CHECK:-unknown}); rollback: ${ROLLBACK:-unknown}" ;;
    esac
    ;;
  *)
    if [ -n "$PREV" ]; then # PREVIOUS= is printed at the flip: the connection or the script died after it
      fail unknown "remote install aborted after the flip (exit $rc); current may point at $SHORT: check it (previous: $PREV)"
    fi
    fail failed "remote install failed before the flip (exit $rc); nothing changed"
    ;;
esac

t0=$SECONDS
if cf_check; then
  log "CloudFront /healthz 200 ($((SECONDS - t0))s)"
else
  log "CloudFront /healthz FAILED: $CF_CODE ($((SECONDS - t0))s); rolling back"
  set +e
  remote rollback "$SHA" "${PREV:-none}" 2>&1 | tee "$OUT"
  set -e
  ROLLBACK=$(sed -n 's/^ROLLBACK=//p' "$OUT" | tail -n 1)
  case $ROLLBACK in
    ok*) fail rolled_back "CloudFront check failed ($CF_CODE); rolled back to ${PREV:0:12}, serving again" ;;
    none\ first*) fail stopped "CloudFront check failed ($CF_CODE); first deploy: joblens-api stopped" ;;
    *) fail rollback_failed "CloudFront check failed ($CF_CODE); rollback: ${ROLLBACK:-unknown}" ;;
  esac
fi

t0=$SECONDS
if remote prune "$SHA" "${PREV:-none}"; then
  log "prune ok ($((SECONDS - t0))s)"
else
  log "WARNING: prune failed (deploy itself is fine)"
fi
summary ok ""
log "deployed $SHA in $((SECONDS - T_START))s (previous: ${PREV:-none})"
