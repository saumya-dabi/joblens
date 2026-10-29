"""Spike 004 test harness: hits the app via Vercel (rewrite) and directly via the tunnel.

Usage: .venv/bin/python test_proxy.py [section ...]   (sections: echo cookies redirect post upload
       oauth sse latency slow cors cache)  -> appends results to results.json
"""
import concurrent.futures as cf
import hashlib
import json
import os
import statistics
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).parent
VERCEL = "https://getjoblens.vercel.app"
TUNNEL = (HERE / "tunnel_url.txt").read_text().strip()
LOCAL = "http://127.0.0.1:8711"
RESULTS = HERE / "results.json"
REDACT = {"x-vercel-proxy-signature", "x-vercel-oidc-token", "authorization", "cookie", "cf-ray"}

out: dict = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}


def red(h: dict) -> dict:
    return {k: ("<redacted>" if k.lower() in REDACT else v) for k, v in h.items()}


def save():
    RESULTS.write_text(json.dumps(out, indent=2))


def t_echo():
    r = httpx.get(f"{VERCEL}/echo", params={"q": "a b&c", "x": "1"}, headers={"X-Test": "hi"}, timeout=30)
    d = r.json()
    out["echo"] = {"status": r.status_code, "origin_saw": {k: d[k] for k in ("host", "client_ip", "query", "query_params", "url_seen_by_app")},
                   "origin_headers": red(d["headers"]),
                   "resp_headers": red(dict(r.headers))}


def t_cookies():
    with httpx.Client(timeout=30) as c:
        r = c.get(f"{VERCEL}/set-cookie")
        sc = r.headers.get_list("set-cookie")
        r2 = c.get(f"{VERCEL}/read-cookie")
        r3 = c.get(f"{VERCEL}/set-cookie")  # second call -> new sid? (not cached)
    out["cookies"] = {"set_status": r.status_code, "set_cookie_headers": [s.split("=", 1)[0] + "=<v>;" + s.split(";", 1)[1] for s in sc],
                      "read_back": sorted(r2.json()["cookies"].keys()),
                      "sid_changes_between_calls": sc[0] != r3.headers.get_list("set-cookie")[0],
                      "x_vercel_cache": r.headers.get("x-vercel-cache")}


def t_redirect():
    res = {}
    for path in ("/redirect", "/redirect-abs"):
        r = httpx.get(f"{VERCEL}{path}", timeout=30)
        f = httpx.get(f"{VERCEL}{path}", timeout=30, follow_redirects=True)
        res[path] = {"status": r.status_code, "location": r.headers.get("location"),
                     "followed_final_url": str(f.url), "final_status": f.status_code,
                     "final_query": f.json().get("query")}
    out["redirect"] = res


def t_post():
    r = httpx.post(f"{VERCEL}/echo", data={"a": "1", "b": "x y"}, timeout=30)
    j = httpx.post(f"{VERCEL}/echo", json={"k": [1, 2]}, timeout=30)
    out["post"] = {"form": r.json(), "json": j.json()}


def upload(base: str, nbytes: int):
    data = os.urandom(nbytes)
    t = time.time()
    try:
        r = httpx.post(f"{base}/upload", files={"file": ("f.bin", data, "application/octet-stream")}, timeout=120)
        body = r.text[:200]
        ok = r.status_code == 200 and r.json().get("sha256") == hashlib.sha256(data).hexdigest()
        return {"bytes": nbytes, "status": r.status_code, "sha_ok": ok, "secs": round(time.time() - t, 2),
                "body": None if ok else body, "x_vercel_error": r.headers.get("x-vercel-error")}
    except Exception as e:  # noqa: BLE001
        return {"bytes": nbytes, "error": repr(e)[:200]}


def t_upload():
    MB = 1024 * 1024
    sizes = [1 * MB, int(4.4 * MB), int(4.5 * MB), 5 * MB, 6 * MB, 10 * MB]
    out["upload_vercel"] = [upload(VERCEL, s) for s in sizes]
    out["upload_tunnel_direct"] = [upload(TUNNEL, s) for s in (5 * MB, 6 * MB, 20 * MB)]


def t_upload_bisect():
    """Find the max multipart file size accepted via Vercel (binary search, 64 KiB granularity)."""
    lo, hi = None, None
    for r in out.get("upload_vercel", []):
        if r.get("sha_ok"):
            lo = max(lo or 0, r["bytes"])
        elif hi is None or r["bytes"] < hi:
            hi = r["bytes"]
    if lo is None or hi is None:
        out["upload_bisect"] = "skipped (no boundary)"
        return
    steps = []
    while hi - lo > 64 * 1024:
        mid = (lo + hi) // 2
        r = upload(VERCEL, mid)
        steps.append(r)
        if r.get("sha_ok"):
            lo = mid
        else:
            hi = mid
    out["upload_bisect"] = {"max_ok_file_bytes": lo, "min_fail_file_bytes": hi, "steps": steps}


def t_oauth():
    with httpx.Client(timeout=30, follow_redirects=True) as c:
        r = c.get(f"{VERCEL}/auth/start")
        chain = [(h.status_code, str(h.url).replace(VERCEL, ""), (h.headers.get("location") or "").replace(VERCEL, "<V>")) for h in r.history]
        out["oauth"] = {"final_url": str(r.url), "final_status": r.status_code, "final_body": r.json(),
                        "chain": [{"status": s, "url": u.split("state=")[0] + ("state=<s>" if "state=" in u else ""),
                                   "location": (loc.split("state=")[0] + ("state=<s>..." if "state=" in loc else ""))} for s, u, loc in chain],
                        "cookies_in_jar": sorted(c.cookies.keys())}
    # negative test: callback without state cookie
    r = httpx.get(f"{VERCEL}/auth/callback/fake", params={"code": "abc", "state": "forged"}, timeout=30)
    out["oauth"]["forged_state_status"] = r.status_code


def sse_timing(base: str):
    t0 = time.time()
    arrivals = []
    with httpx.stream("GET", f"{base}/sse", params={"n": 5, "gap": 1.0}, timeout=60) as r:
        hdr = {k: r.headers.get(k) for k in ("content-type", "x-vercel-cache", "transfer-encoding")}
        for line in r.iter_lines():
            if line.startswith("data:"):
                arrivals.append(round(time.time() - t0, 2))
    return {"arrivals_s": arrivals, "headers": hdr}


def t_sse():
    out["sse"] = {"vercel": sse_timing(VERCEL), "tunnel": sse_timing(TUNNEL)}


def lat(base: str, n=10):
    xs = []
    with httpx.Client(timeout=30) as c:
        c.get(f"{base}/read-cookie")  # warm connection
        for _ in range(n):
            t = time.perf_counter()
            r = c.get(f"{base}/read-cookie")
            xs.append((time.perf_counter() - t) * 1000)
            assert r.status_code == 200
    cold = []
    for _ in range(3):  # new connection each time (TLS handshake incl.)
        t = time.perf_counter()
        httpx.get(f"{base}/read-cookie", timeout=30)
        cold.append((time.perf_counter() - t) * 1000)
    return {"median_ms_keepalive": round(statistics.median(xs), 1), "min_ms": round(min(xs), 1), "max_ms": round(max(xs), 1),
            "median_ms_new_conn": round(statistics.median(cold), 1)}


def t_latency():
    out["latency"] = {"local": lat(LOCAL), "tunnel_direct": lat(TUNNEL), "via_vercel": lat(VERCEL)}


def slow_one(base, s):
    t = time.time()
    try:
        r = httpx.get(f"{base}/slow", params={"s": s}, timeout=200)
        return {"s": s, "status": r.status_code, "elapsed": round(time.time() - t, 1), "x_vercel_error": r.headers.get("x-vercel-error"),
                "body": r.text[:120]}
    except Exception as e:  # noqa: BLE001
        return {"s": s, "error": repr(e)[:150], "elapsed": round(time.time() - t, 1)}


def t_slow():
    jobs = [(VERCEL, 20), (VERCEL, 35), (VERCEL, 65), (VERCEL, 125), (TUNNEL, 125)]
    with cf.ThreadPoolExecutor(len(jobs)) as ex:
        res = list(ex.map(lambda a: slow_one(*a), jobs))
    out["slow"] = [dict(r, via="vercel" if b == VERCEL else "tunnel") for (b, _), r in zip(jobs, res)]


def t_cors():
    pre = httpx.options(f"{TUNNEL}/upload", headers={"Origin": VERCEL, "Access-Control-Request-Method": "POST",
                                                     "Access-Control-Request-Headers": "content-type"}, timeout=30)
    data = os.urandom(6 * 1024 * 1024)
    r = httpx.post(f"{TUNNEL}/upload", headers={"Origin": VERCEL}, files={"file": ("f.bin", data)}, timeout=120)
    out["cors_direct_tunnel"] = {"preflight_status": pre.status_code,
                                 "preflight_acao": pre.headers.get("access-control-allow-origin"),
                                 "preflight_acac": pre.headers.get("access-control-allow-credentials"),
                                 "post_status": r.status_code, "post_acao": r.headers.get("access-control-allow-origin"),
                                 "sha_ok": r.json().get("sha256") == hashlib.sha256(data).hexdigest()}


def t_cache():
    a = httpx.get(f"{VERCEL}/echo", params={"c": "1"}, timeout=30)
    b = httpx.get(f"{VERCEL}/echo", params={"c": "1"}, timeout=30)
    out["cache"] = {"first": a.headers.get("x-vercel-cache"), "second": b.headers.get("x-vercel-cache"),
                    "same_vercel_id_in_body": a.json()["headers"].get("x-vercel-id") == b.json()["headers"].get("x-vercel-id")}


SECTIONS = {k[2:]: v for k, v in globals().items() if k.startswith("t_")}
if __name__ == "__main__":
    for name in sys.argv[1:] or list(SECTIONS):
        t = time.time()
        try:
            SECTIONS[name]()
        except Exception as e:  # noqa: BLE001
            out[name + "_error"] = repr(e)[:300]
        print(f"[{name}] {time.time()-t:.1f}s", flush=True)
        save()
