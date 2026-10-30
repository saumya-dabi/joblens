"""Keep https://getjoblens.vercel.app pointed at the current Cloudflare quick tunnel (P7, DR-002).

Run every 2 minutes by joblens-proxy-sync.timer:
1. Read the newest trycloudflare URL from logs/tunnel.log (then tunnel.log.1 after a rotation).
2. Wait until cloudflared logged "Registered tunnel connection" after that URL (probing earlier can make the VM's
   resolver cache NXDOMAIN for the new host, spike S4 #25).
3. The tunnel must answer /healthz directly.
4. Redeploy the Vercel project (REST API, only vercel.json) when the URL differs from the last deployed one, when
   the generated vercel.json changed (its sha256 differs from `config_sha` in the state file, e.g. new header
   rules), or when it is the same but the public /healthz fails (drift, e.g. someone deployed by hand) and the last
   deploy is older than 10 minutes.
5. Afterwards, poll the public /healthz until it answers (<= 90 s) and log how long the switch took.

Before that, every run also checks the env (`sync_env_check`): when a managed key (OAuth client ids/secrets,
Adzuna/Jooble/LLM keys, VERCEL_TOKEN) in ~/.hermes/.env differs from the project .env (sha256 of the values,
which are never logged), it rewrites .env like scripts/sync_env.py and restarts joblens-api, logging
{"event": "env_synced", "keys": [names]}. A failed restart is retried on the next runs (at most 5 attempts).

Usage: python -m joblens.ops.proxy_sync [--force] [--dry-run]
Exit codes: 0 ok / nothing to do, 1 the tunnel is unhealthy or the deploy failed.
"""

from __future__ import annotations

import argparse
import os
import re
import time
from pathlib import Path

from joblens.ops import PROJECT_ROOT, PUBLIC_URL, emit, load_state, now_iso, rotate_logs, save_state
from joblens.ops.health import check

TUNNEL_LOG = Path(os.environ.get("JOBLENS_TUNNEL_LOG", PROJECT_ROOT / "logs" / "tunnel.log"))
# Only cloudflared's start banner "|  https://<host>.trycloudflare.com   |"; request-error lines also contain the URL
# (`dest=https://<host>/path`) and must not count as a new start (they hid the registration line).
URL_RE = re.compile(r"\|\s+(https://[a-z0-9-]+\.trycloudflare\.com)\s+\|")
REGISTERED = "Registered tunnel connection"
TAIL_BYTES = 4 * 1024 * 1024
DRIFT_REDEPLOY_AFTER_S = 600
LOG = "proxy-sync"
ENV_STATE = "env-sync"
API_UNIT = "joblens-api.service"
MAX_RESTART_ATTEMPTS = 5


def sync_env_check(dry_run: bool = False, env: Path | None = None, secrets_file: Path | None = None) -> str:
    """Pick up keys added or rotated in the secrets file: rewrite .env and restart the API when they drift.

    Returns "in_sync", "would_sync", "synced", "restart_failed" or "error". Logs key names only.
    """
    from joblens.ops import envsync
    from joblens.ops.envexec import parse_env
    from joblens.ops.uptime import restart

    env = env or envsync.ENV_PATH
    secrets_file = secrets_file or envsync.SECRETS_PATH
    state = load_state(ENV_STATE)
    attempts = int(state.get("restart_attempts", 0))
    pending = bool(state.get("restart_pending")) and attempts < MAX_RESTART_ATTEMPTS
    try:
        keys = envsync.managed_drift(env, secrets_file)
    except OSError as exc:
        emit(LOG, "env_sync_failed", error=type(exc).__name__)
        return "error"
    if not keys and not pending:
        return "in_sync"
    if dry_run:
        emit(LOG, "would_sync_env", keys=keys, restart_pending=pending)
        return "would_sync"
    if keys:
        try:
            envsync.sync(env, secrets_file)
        except OSError as exc:
            emit(LOG, "env_sync_failed", keys=keys, error=type(exc).__name__)
            return "error"
        new = parse_env(env)
        for key in keys:  # this process (e.g. a rotated VERCEL_TOKEN for a deploy in the same run)
            os.environ[key] = new.get(key, "")
        attempts = 0
    result = restart(API_UNIT)
    attempts = 0 if result["ok"] else attempts + 1
    save_state(
        ENV_STATE,
        {
            "synced_at": now_iso(),
            "keys": keys or state.get("keys", []),
            "restart_pending": not result["ok"],
            "restart_attempts": attempts,
        },
    )
    emit(
        LOG, "env_synced" if keys else "env_restart_retry", keys=keys or state.get("keys", []), restart=result
    )
    return "synced" if result["ok"] else "restart_failed"


def _tail(path: Path) -> str:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - TAIL_BYTES))
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def newest_tunnel(log: Path = TUNNEL_LOG) -> tuple[str | None, bool]:
    """(url, registered) for the most recent cloudflared start in the log (or its first rotation)."""
    for i, path in enumerate((log, log.with_name(log.name + ".1"))):
        text = _tail(path)
        matches = list(URL_RE.finditer(text))
        if matches:
            last = matches[-1]
            # In the rotated file the start lines may be all that is left; the live log then has only
            # connection events, so treat a URL found there as registered.
            return last.group(1), (REGISTERED in text[last.end() :]) or i == 1
    return None, False


def run(force: bool = False, dry_run: bool = False) -> int:
    from joblens.ops import vercel
    from joblens.ops.vercel import config_sha

    rotated = rotate_logs()
    if rotated:
        emit(LOG, "rotated", logs=rotated)
    try:
        env_status = sync_env_check(dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001 - the env check must never block the tunnel sync
        env_status = "error"
        emit(LOG, "env_sync_failed", error=f"{type(exc).__name__}"[:100])
    url, registered = newest_tunnel()
    state = load_state(LOG)
    if not url:
        emit(LOG, "no_tunnel_url", log=str(TUNNEL_LOG))
        return 1
    if not registered:
        emit(LOG, "waiting_registration", tunnel=url)
        return 0
    direct = check(url, timeout=15, doh_fallback=True)
    if not direct["ok"]:
        emit(LOG, "tunnel_unhealthy", tunnel=url, direct=direct)
        return 1

    reason = None
    public = None
    cfg_sha = config_sha(url)
    if force:
        reason = "forced"
    elif url != state.get("deployed_url"):
        reason = "tunnel_changed"
    elif cfg_sha != state.get("config_sha"):
        reason = (
            "config_changed"  # same tunnel, but the generated vercel.json changed (e.g. new header rules)
        )
    else:
        public = check(PUBLIC_URL, timeout=20)
        since = time.time() - float(state.get("deployed_at_epoch", 0))
        if not public["ok"] and since > DRIFT_REDEPLOY_AFTER_S:
            reason = "public_unhealthy"
    if reason is None:
        emit(LOG, "noop", tunnel=url, public=public, env=env_status)
        return 0
    if dry_run:
        emit(LOG, "would_deploy", tunnel=url, reason=reason, previous=state.get("deployed_url"))
        return 0

    t0 = time.monotonic()
    try:
        dep = vercel.deploy_rewrite(url)
    except Exception as exc:  # noqa: BLE001 - VercelError, httpx and file errors alike: log one readable line
        emit(LOG, "deploy_failed", tunnel=url, reason=reason, error=f"{type(exc).__name__}: {exc}"[:300])
        return 1
    state.update(
        deployed_url=url,
        previous_url=state.get("deployed_url"),
        deployed_at=now_iso(),
        deployed_at_epoch=time.time(),
        deployment_id=dep["id"],
        config_sha=cfg_sha,
    )
    save_state(LOG, state)
    emit(
        LOG,
        "deployed",
        tunnel=url,
        reason=reason,
        previous=state.get("previous_url"),
        config_sha=cfg_sha,
        **dep,
    )

    public = {"ok": False}
    while time.monotonic() - t0 < 90:
        public = check(PUBLIC_URL, timeout=15)
        if public["ok"]:
            break
        time.sleep(2)
    emit(LOG, "public_check", ok=public["ok"], public=public, after_s=round(time.monotonic() - t0, 1))
    return 0 if public["ok"] else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Repoint the Vercel rewrite at the current quick tunnel.")
    ap.add_argument("--force", action="store_true", help="redeploy even if the tunnel URL did not change")
    ap.add_argument("--dry-run", action="store_true", help="decide, but do not deploy")
    args = ap.parse_args()
    return run(force=args.force, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
