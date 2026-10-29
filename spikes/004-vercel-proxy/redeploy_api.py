"""Redeploy the Vercel rewrite via the REST API (no CLI) when the tunnel URL changes.

Usage: .venv/bin/python redeploy_api.py https://<new>.trycloudflare.com [--prod]
Token: VERCEL_TOKEN env, else ~/.local/share/com.vercel.cli/auth.json (never printed).
Prints deployment id, state transitions, and timings: API accepted, READY, and first
request through getjoblens.vercel.app that reaches the new tunnel.
"""
import json
import os
import sys
import time
from pathlib import Path

import httpx

PROJECT = json.loads((Path(__file__).parent / "vercel-site/.vercel/project.json").read_text())
TEAM, PROJ = PROJECT["orgId"], PROJECT["projectId"]


def token() -> str:
    if os.environ.get("VERCEL_TOKEN"):
        return os.environ["VERCEL_TOKEN"]
    return json.loads(Path("~/.local/share/com.vercel.cli/auth.json").expanduser().read_text())["token"]


def main():
    tunnel = sys.argv[1].rstrip("/")
    prod = "--prod" in sys.argv
    vercel_json = {"rewrites": [{"source": "/(.*)", "destination": f"{tunnel}/$1"}]}
    body = {
        "name": PROJECT["projectName"],
        "project": PROJ,
        "files": [{"file": "vercel.json", "data": json.dumps(vercel_json)}],
        "projectSettings": {"framework": None},
    }
    if prod:
        body["target"] = "production"
    h = {"Authorization": f"Bearer {token()}"}
    t0 = time.time()
    with httpx.Client(base_url="https://api.vercel.com", headers=h, timeout=60) as c:
        r = c.post("/v13/deployments", params={"teamId": TEAM, "skipAutoDetectionConfirmation": "1"}, json=body)
        if r.status_code >= 300:
            print("create failed", r.status_code, r.text[:300])
            sys.exit(1)
        d = r.json()
        print(f"created {d['id']} state={d.get('readyState')} in {time.time()-t0:.1f}s")
        while d.get("readyState") not in ("READY", "ERROR", "CANCELED"):
            time.sleep(1)
            d = c.get(f"/v13/deployments/{d['id']}", params={"teamId": TEAM}).json()
        print(f"state={d['readyState']} after {time.time()-t0:.1f}s url=https://{d.get('url')}")
    if prod:
        host = tunnel.split("//", 1)[1]
        for _ in range(60):
            try:
                e = httpx.get("https://getjoblens.vercel.app/echo", timeout=10).json()
                if e.get("host") == host:
                    print(f"production serving new tunnel after {time.time()-t0:.1f}s")
                    return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1)
        print("production did not switch within 60s")


if __name__ == "__main__":
    main()
