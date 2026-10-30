"""Capture PH gallery shots (1270x760) over raw CDP with a fresh Chromium profile.

    capture_gallery.py OUTDIR                    gallery 1 (landing) and 2 (demo feed) from the live site
    capture_gallery.py OUTDIR report BASE RID    gallery 3: the evidence map of an existing, completed report

Fit reports belong to the session that made them, so report mode needs that session's cookie: export JL_SID with
the jl_sid value (never pass it on the command line). BASE can be the local API (http://127.0.0.1:8710) when the
public site's guest checks for this IP are spent.
"""

import base64
import contextlib
import itertools
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from websockets.sync.client import connect

CHROME = os.path.expanduser("~/.cache/ms-playwright/chromium-1243/chrome-linux-arm64/chrome")
BASE = "https://getjoblens.vercel.app"
OUT = sys.argv[1]
REPORT = len(sys.argv) == 5 and sys.argv[2] == "report"
if REPORT:
    BASE, RID = sys.argv[3].rstrip("/"), sys.argv[4]
W, H = 1270, 760

s = socket.socket()
s.bind(("127.0.0.1", 0))
port = s.getsockname()[1]
s.close()
prof = tempfile.mkdtemp(prefix="brand-chrome-", dir=os.environ.get("TMPDIR"))
proc = subprocess.Popen(
    [
        CHROME,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--hide-scrollbars",
        f"--remote-debugging-port={port}",
        "--remote-allow-origins=*",
        f"--user-data-dir={prof}",
        "--no-first-run",
        f"--window-size={W},{H}",
        "about:blank",
    ],
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    start_new_session=True,
)
try:
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2)
            break
        except OSError:
            time.sleep(0.3)
    t = next(
        t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json")) if t["type"] == "page"
    )
    ws = connect(t["webSocketDebuggerUrl"], max_size=128 * 2**20)
    ids = itertools.count(1)

    def cmd(method, **params):
        i = next(ids)
        ws.send(json.dumps({"id": i, "method": method, "params": params}))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == i:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result", {})

    def ev(expr):
        return cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)["result"].get(
            "value"
        )

    def nav(url):
        cmd("Page.navigate", url=url)
        time.sleep(1)
        for _ in range(60):
            if ev("document.readyState") == "complete":
                break
            time.sleep(0.5)
        ev("document.fonts.ready.then(()=>true)")
        time.sleep(2.5)  # let the landing focus-in animation (900ms) and htmx swaps settle

    def shot(name):
        cmd("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
        ev("window.scrollTo(0,0)")
        time.sleep(0.4)
        data = cmd(
            "Page.captureScreenshot", format="png", clip={"x": 0, "y": 0, "width": W, "height": H, "scale": 1}
        )["data"]
        p = os.path.join(OUT, name)
        with open(p, "wb") as fh:
            fh.write(base64.b64decode(data))
        print("wrote", p)

    for m in ("Page.enable", "Runtime.enable", "Network.enable"):
        cmd(m)
    cmd("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
    if REPORT:
        # the cookie is Secure, so over plain http it goes in as a header rather than through the cookie jar
        cmd("Network.setExtraHTTPHeaders", headers={"Cookie": "jl_sid=" + os.environ["JL_SID"]})
        nav(f"{BASE}/fit/{RID}")
        print("report:", ev("document.title"), ev("document.querySelector('#fit-report').className"))
        # the map panel at the top of the frame, wires drawn, the first strong requirement traced by the pointer
        y = ev("document.getElementById('fm-h').closest('.panel').getBoundingClientRect().top + scrollY - 24")
        ev(f"window.scrollTo(0, {y})")
        time.sleep(1.2)
        box = ev(
            "(() => { const r = document.querySelector('.reqcard.v-strong').getBoundingClientRect();"
            " return [r.left + r.width / 2, r.top + r.height / 2]; })()"
        )
        cmd("Input.dispatchMouseEvent", type="mouseMoved", x=box[0], y=box[1])
        time.sleep(0.6)
        print("traced:", ev("document.querySelectorAll('.wiremap .on').length"), "elements lit")
        data = cmd("Page.captureScreenshot", format="png")["data"]
        p = os.path.join(OUT, "ph-gallery-3-report.png")
        with open(p, "wb") as fh:
            fh.write(base64.b64decode(data))
        print("wrote", p)
        sys.exit(0)
    nav(BASE + "/")
    print("landing:", ev("location.href"), ev("document.title"))
    shot("ph-gallery-1-landing.png")
    nav(BASE + "/demo")
    print("demo:", ev("location.href"), ev("document.title"))
    cookies = cmd("Network.getCookies", urls=[BASE])["cookies"]
    print("cookies:", [c["name"] for c in cookies])
    print("text:", ev("document.body.innerText.slice(0,1500)"))
    shot("ph-gallery-2-feed.png")
finally:
    with contextlib.suppress(Exception):
        os.killpg(proc.pid, signal.SIGKILL)
    shutil.rmtree(prof, ignore_errors=True)
