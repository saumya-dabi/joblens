"""Uptime check (P7), run every 5 minutes by joblens-uptime.timer.

GET the public https://getjoblens.vercel.app/healthz and the local http://127.0.0.1:8710/healthz and log both.
- Public fails 3 runs in a row while local is ok: restart joblens-tunnel (cloudflared lost its edge, or the quick
  tunnel was dropped); proxy-sync then deploys the new URL within ~2 minutes.
- Local fails 3 runs in a row: restart joblens-api (systemd already restarts it if it crashes; this covers a hang).
A restart has a 15-minute cooldown per unit so a slow recovery is not interrupted. Restarts go through
`systemctl restart` (allowed for user opc on these two units by deploy/polkit/50-joblens.rules), falling back to
`sudo -n`.

State (.cache/ops/uptime.json): failure streaks and last restart times only.
"""

from __future__ import annotations

import subprocess
import time

from joblens.ops import LOCAL_URL, PUBLIC_URL, emit, load_state, save_state
from joblens.ops.health import check

LOG = "uptime"
STREAK = 3
COOLDOWN_S = 900


def restart(unit: str) -> dict:
    for cmd in (["systemctl", "restart", unit], ["sudo", "-n", "systemctl", "restart", unit]):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        except (OSError, subprocess.TimeoutExpired) as exc:
            last = {"ok": False, "cmd": cmd[0], "error": type(exc).__name__}
            continue
        last = {"ok": p.returncode == 0, "cmd": cmd[0], "rc": p.returncode, "stderr": p.stderr.strip()[:200]}
        if p.returncode == 0:
            return last
    return last


def run() -> int:
    state = load_state(LOG)
    local = check(LOCAL_URL, timeout=10)
    public = check(PUBLIC_URL, timeout=30)
    state["public_fail"] = 0 if public["ok"] else int(state.get("public_fail", 0)) + 1
    state["local_fail"] = 0 if local["ok"] else int(state.get("local_fail", 0)) + 1
    action = None
    now = time.time()
    if state["local_fail"] >= STREAK and now - float(state.get("api_restart_at", 0)) > COOLDOWN_S:
        action = ("joblens-api.service", "api_restart_at")
    elif (
        local["ok"]
        and state["public_fail"] >= STREAK
        and now - float(state.get("tunnel_restart_at", 0)) > COOLDOWN_S
    ):
        action = ("joblens-tunnel.service", "tunnel_restart_at")
    result = None
    if action:
        unit, key = action
        result = restart(unit)
        state[key] = now
        if unit == "joblens-tunnel.service":
            state["public_fail"] = 0
        else:
            state["local_fail"] = 0
    save_state(LOG, state)
    ok = public["ok"] and local["ok"]
    emit(
        LOG,
        "check" if not action else "restart",
        ok=ok,
        public=public,
        local=local,
        public_fail=state["public_fail"],
        local_fail=state["local_fail"],
        **({"unit": action[0], "result": result} if action else {}),
    )
    return 0 if ok else 1


def main() -> int:
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
