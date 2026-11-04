#!/usr/bin/env bash
# JobLens local health gate (Plan B, B5). Runs ON the EC2 host against the loopback only: the origin-key lock
# exempts loopback peers, so no key is needed and nothing secret is involved.
#
#   bash /srv/joblens/current/deploy/aws/healthcheck.sh      exit 0 healthy, 1 not (the failing check is named)
#
# Gate: GET /healthz until it answers 200 (up to JOBLENS_HEALTH_TIMEOUT s, default 60, polling every
# JOBLENS_HEALTH_INTERVAL s, default 2), then /, /jobs/sample and /check must each answer 200 (each within
# JOBLENS_HEALTH_MAXTIME s, default 180: a fresh release's first /jobs/sample loads the ~770k-row job snapshot and
# compiles its bytecode, 40-65 s while the embed backlog holds the CPU; 60 s rolled back two good deploys). Prints one line per
# check; on failure also `FAILED_CHECK=<path>: <http code>` (000 = no answer), which scripts/deploy.sh reports.
# scripts/deploy.sh also pipes this file ahead of remote-deploy.sh with JOBLENS_HEALTH_LIB=1 set, which only
# defines health_gate. JOBLENS_HEALTH_BASE overrides the base URL (tests).

http_code() {
  local code maxtime=${JOBLENS_HEALTH_MAXTIME:-180}
  code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time "$maxtime" "$1" 2>/dev/null) || true
  printf '%s' "${code:-000}"
}

health_gate() {
  local base=${JOBLENS_HEALTH_BASE:-http://127.0.0.1:8710}
  local timeout=${JOBLENS_HEALTH_TIMEOUT:-60} interval=${JOBLENS_HEALTH_INTERVAL:-2}
  local start=$SECONDS code path
  while :; do
    code=$(http_code "$base/healthz")
    [ "$code" = 200 ] && break
    if ((SECONDS - start >= timeout)); then
      printf 'health FAIL /healthz %s (no 200 within %ss)\n' "$code" "$timeout"
      printf 'FAILED_CHECK=/healthz: %s\n' "$code"
      return 1
    fi
    sleep "$interval"
  done
  printf 'health ok /healthz 200 after %ss\n' "$((SECONDS - start))"
  for path in / /jobs/sample /check; do
    code=$(http_code "$base$path")
    if [ "$code" != 200 ]; then
      printf 'health FAIL %s %s\n' "$path" "$code"
      printf 'FAILED_CHECK=%s: %s\n' "$path" "$code"
      return 1
    fi
    printf 'health ok %s 200\n' "$path"
  done
}

if [ -z "${JOBLENS_HEALTH_LIB:-}" ]; then
  set -uo pipefail
  health_gate
  exit $?
fi
