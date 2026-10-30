"""GET <base>/healthz and judge it: 200 with {"status": "ok"}. A DoH fallback covers fresh tunnel hostnames.

Spike S4 #25: right after a tunnel starts, the VM's resolver can cache NXDOMAIN for the new trycloudflare host. When
the system resolver fails we retry once with curl resolving through Cloudflare DNS-over-HTTPS (1.1.1.1).
"""

from __future__ import annotations

import json
import subprocess
import time

import httpx


def _judge(status: int, body: str, ms: float, via: str) -> dict:
    out = {"ok": False, "status": status, "ms": round(ms), "via": via}
    try:
        data = json.loads(body)
    except ValueError:
        out["error"] = "not_json"
        return out
    out["schema"] = data.get("schema")
    out["ok"] = status == 200 and data.get("status") == "ok"
    return out


def check(base: str, timeout: float = 15, doh_fallback: bool = False) -> dict:
    url = base.rstrip("/") + "/healthz"
    t0 = time.monotonic()
    try:
        r = httpx.get(url, timeout=timeout, headers={"User-Agent": "joblens-ops/1"})
        return _judge(r.status_code, r.text, (time.monotonic() - t0) * 1000, "dns")
    except httpx.HTTPError as exc:
        err = type(exc).__name__
        if not doh_fallback:
            return {"ok": False, "status": None, "error": err, "ms": round((time.monotonic() - t0) * 1000)}
    t1 = time.monotonic()
    try:
        p = subprocess.run(
            [
                "curl",
                "-sS",
                "--max-time",
                str(int(timeout)),
                "--doh-url",
                "https://1.1.1.1/dns-query",
                "-A",
                "joblens-ops/1",
                "-w",
                "\n%{http_code}",
                url,
            ],
            capture_output=True,
            text=True,
            timeout=timeout + 5,
        )
        body, _, code = p.stdout.rpartition("\n")
        if p.returncode != 0 or not code.isdigit():
            return {"ok": False, "status": None, "error": f"{err}; doh curl rc={p.returncode}", "via": "doh"}
        return _judge(int(code), body, (time.monotonic() - t1) * 1000, "doh")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "status": None, "error": f"{err}; doh {type(exc).__name__}", "via": "doh"}
