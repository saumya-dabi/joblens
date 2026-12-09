"""Throwaway: screenshots of the main pages on a live local server with the test fixtures (fictional data only).
Run from the repo root: pytest -q -s path/to/shots_loupe.py  (OUT dir from SHOTS_OUT)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from tests.test_redesign_feed_cards import chrome  # noqa: F401 - pytest fixture
from tests.test_v3_feed import _live
from tests.test_web_pages import env  # noqa: F401 - pytest fixture

OUT = Path(os.environ.get("SHOTS_OUT", "/tmp/shots"))
OVER = """(() => {const W=document.documentElement.clientWidth;const b=[];
for(const e of document.querySelectorAll('body *')){const r=e.getBoundingClientRect();
if(r.width&&r.right>W+1&&!e.closest('.fbar-pills,.fbar,.chips,.board,.tracker-cols,.cbar,.pop,dialog,.menu-sheet'))b.push(e.tagName+'.'+e.className)}
return b.slice(0,6)})()"""


def test_shots(env, chrome):  # noqa: F811
    client, pid = env
    feed = client.get(f"/p/{pid}/feed").text
    job_id = int(re.search(r'href="/jobs/(\d+)\?p=', feed).group(1))
    client.post(f"/saved/{job_id}", data={"next": "/applications"})
    client.patch(f"/tracker/{job_id}", data={"status": "applied"})
    server, th, base = _live(client.app)
    OUT.mkdir(parents=True, exist_ok=True)
    report = {}
    pages = [
        ("landing", "/"),
        ("feed", f"/p/{pid}/feed"),
        ("job", f"/jobs/{job_id}?p={pid}"),
        ("apps", "/applications"),
        ("apps-list", "/applications?view=list"),
        ("check", "/check"),
        ("prep", "/prep"),
        ("start", "/start"),
        ("profile", f"/p/{pid}"),
        ("delete", "/delete"),
    ]
    try:
        chrome.call("Network.setCookie", name="jl_sid", value=client.cookies.get("jl_sid"), url=base + "/")
        for w, h, mobile in ((1440, 900, False), (390, 844, True)):
            chrome.viewport(w, h, mobile)
            for name, path in pages:
                chrome.events.clear()
                chrome.nav(base + path)
                chrome.pump(1.2)
                chrome.shot(OUT / f"{name}-{w}.png")
                chrome.eval("window.scrollTo(0, 700)")
                chrome.pump(0.3)
                chrome.shot(OUT / f"{name}-{w}-b.png")
                report[f"{name}@{w}"] = {"over": chrome.eval(OVER), "errors": [e["text"][:120] for e in chrome.errors()]}
    finally:
        server.should_exit = True
        th.join(10)
    (OUT / "report.json").write_text(json.dumps(report, indent=1))
    print("REPORT", json.dumps(report))
